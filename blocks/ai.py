"""The model behind "Ask AI": one streaming interface over four providers.

  claude-cli   the Claude Code CLI in print mode (your Claude login; no tools, no project context)
  codex-cli    `codex exec` (your Codex login; the answer arrives in one piece)
  anthropic    the Messages API over HTTPS, when ANTHROPIC_API_KEY is set
  openai       chat completions over HTTPS, when OPENAI_API_KEY is set

BLOCKS_AI names the provider to use; without it the first usable one in the order above is taken.
BLOCKS_AI_MODEL overrides the provider's default model. Prompts and keys are never logged.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path

import requests

from .db import jdump, jload, one, rows

TIMEOUT_S = 180                       # a CLI run is killed after this long; an HTTP stream may stall this long
MAX_OUTPUT_TOKENS = 16000             # a ceiling, not a target: the tutor is told to be brief
ANTHROPIC_VERSION = "2026-10-21"
ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"
# Models whose safety classifiers may decline a request and that accept a server-side fallback for it.
ANTHROPIC_FALLBACK_MODELS = {"claude-sonnet-5-5", "claude-opus-5-5", "claude-opus-5", "claude-fable-5-1",
                             "claude-fable-5-2"}
OPENAI_URL = "https://api.openai.com/v1/chat/completions"


class AIUnavailable(Exception):
    """The model could not answer. The message is a sentence the UI can show."""


class NoSuchTrace(LookupError):
    """explain_trace was given a trace id that does not exist."""


@dataclass(frozen=True)
class Provider:
    name: str
    model: str                        # the default: a mid-tier model
    missing: Callable[[], str]        # '' when the provider can be used, else what is missing
    run: Callable[..., Iterator[str]]  # (model, system, messages, usage, cancel) -> text deltas


# ───────────────────────── the interface ─────────────────────────

def status() -> dict:
    """The provider and model `stream` would use: {"provider", "model", "available", "why"}."""
    name = os.environ.get("BLOCKS_AI", "").strip()
    if name and name not in PROVIDERS:
        return {"provider": name, "model": "", "available": False,
                "why": f"BLOCKS_AI={name} is not a provider; use one of: {', '.join(PROVIDERS)}."}
    if name:
        provider = PROVIDERS[name]
    else:
        provider = next((p for p in PROVIDERS.values() if not p.missing()), None)
    if provider is None:
        return {"provider": "", "model": "", "available": False,
                "why": "No AI provider found: install the Claude Code or Codex CLI, or set ANTHROPIC_API_KEY or "
                       "OPENAI_API_KEY."}
    why = provider.missing()
    return {"provider": provider.name, "model": os.environ.get("BLOCKS_AI_MODEL", "").strip() or provider.model,
            "available": not why, "why": why}


def stream(system: str, messages: list[dict], *, usage: dict | None = None,
           cancel: threading.Event | None = None) -> Iterator[str]:
    """Text deltas of the model's answer to `messages` ([{"role": "user" | "assistant", "content": str}], oldest
    first, ending with a user message) under the system prompt `system`. `usage`, if given, receives "model" and,
    when the provider reports them, "tokens_in" and "tokens_out". Setting `cancel` stops the stream and kills a CLI
    that is still running. Raises AIUnavailable."""
    st = status()
    if not st["available"]:
        raise AIUnavailable(st["why"])
    usage = {} if usage is None else usage
    usage["model"] = st["model"]
    yield from PROVIDERS[st["provider"]].run(st["model"], system, messages, usage, cancel or threading.Event())


# ───────────────────────── command-line providers ─────────────────────────

def _on_path(command: str) -> Callable[[], str]:
    return lambda: "" if shutil.which(command) else f"The `{command}` command is not on PATH."


def _as_one_prompt(messages: list[dict]) -> str:
    """A conversation as the single prompt a CLI takes: earlier turns as a transcript, then the new message."""
    *earlier, last = messages
    if not earlier:
        return last["content"]
    names = {"user": "Learner", "assistant": "Tutor"}
    turns = "\n\n".join(f"{names[m['role']]}: {m['content']}" for m in earlier)
    return f"The conversation so far:\n\n{turns}\n\nThe learner's new message:\n\n{last['content']}"


def _kill_when_due(proc: subprocess.Popen, cancel: threading.Event, deadline: float) -> None:
    """Runs in its own thread next to a CLI: kills it when `cancel` is set or the deadline passes."""
    while proc.poll() is None:
        if cancel.is_set() or time.monotonic() > deadline:
            proc.kill()
            return
        cancel.wait(0.2)


def _run_cli(name: str, argv: list[str], prompt: str, tmp: Path, cancel: threading.Event) -> Iterator[str]:
    """Run a CLI in an empty directory (so it picks up no project files) with `prompt` on stdin, and yield its
    stdout lines. The process is killed after TIMEOUT_S, when `cancel` is set, or when the caller stops iterating.
    Raises AIUnavailable if it cannot start, times out or exits with an error."""
    cwd = tmp / "cwd"
    cwd.mkdir()
    (tmp / "prompt.txt").write_text(prompt, encoding="utf-8")
    deadline = time.monotonic() + TIMEOUT_S
    with open(tmp / "prompt.txt", "rb") as stdin, open(tmp / "stderr.txt", "w+b") as stderr:
        try:
            proc = subprocess.Popen(argv, cwd=cwd, stdin=stdin, stdout=subprocess.PIPE, stderr=stderr,
                                    encoding="utf-8", errors="replace")
        except OSError as e:
            raise AIUnavailable(f"Could not start {name}: {e}") from e
        threading.Thread(target=_kill_when_due, args=(proc, cancel, deadline), daemon=True).start()
        try:
            yield from proc.stdout
            proc.wait()
        finally:
            if proc.poll() is None:                       # the caller stopped reading
                proc.kill()
                proc.wait()
            proc.stdout.close()
        if cancel.is_set():
            return
        if proc.returncode < 0 and time.monotonic() > deadline:
            raise AIUnavailable(f"{name} did not finish within {TIMEOUT_S} seconds.")
        if proc.returncode != 0:
            stderr.seek(0)
            said = stderr.read().decode("utf-8", "replace").strip()[-300:] or "no error output"
            raise AIUnavailable(f"{name} exited with status {proc.returncode}: {said}")


def _claude_cli(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event) -> Iterator[str]:
    """Claude Code in print mode: our system prompt instead of its own, no tools, no customizations, no MCP
    servers, no saved session, the answer as a stream of JSON events (flags as of Claude Code 2.1)."""
    with tempfile.TemporaryDirectory(prefix="blocks-ai-") as tmp:
        tmp = Path(tmp)
        (tmp / "system.txt").write_text(system, encoding="utf-8")
        argv = ["claude", "--print", "--output-format", "stream-json", "--include-partial-messages", "--verbose",
                "--system-prompt-file", str(tmp / "system.txt"), "--tools", "", "--safe-mode", "--strict-mcp-config",
                "--disable-slash-commands", "--no-session-persistence", "--model", model]
        streamed = False
        for line in _run_cli("Claude Code", argv, _as_one_prompt(messages), tmp, cancel):
            if not line.strip():
                continue
            try:
                event = json.loads(line)
            except ValueError:
                raise AIUnavailable(f"Claude Code printed something that is not a JSON event: {line[:120]}") from None
            kind = event.get("type")
            if kind == "system" and event.get("subtype") == "init":
                usage["model"] = event.get("model") or model
            elif kind == "stream_event":
                inner = event["event"]
                if inner.get("type") == "content_block_delta" and inner["delta"].get("type") == "text_delta":
                    streamed = True
                    yield inner["delta"]["text"]
            elif kind == "result":
                if event.get("is_error"):
                    raise AIUnavailable(f"Claude Code failed: {event.get('result') or event.get('subtype')}")
                counts = event.get("usage") or {}
                usage["tokens_in"] = sum(counts.get(k) or 0 for k in (
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                usage["tokens_out"] = counts.get("output_tokens") or 0
                if not streamed and event.get("result"):  # an answer that came without partial messages
                    yield event["result"]


def _codex_cli(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event) -> Iterator[str]:
    """`codex exec`: read-only sandbox, no saved session, the user's config.toml ignored (their login is still
    used). It has no system-prompt flag, so the system prompt leads the prompt; the answer is read from the file
    codex writes its last message to and yielded once. Token counts are not reported."""
    with tempfile.TemporaryDirectory(prefix="blocks-ai-") as tmp:
        tmp = Path(tmp)
        argv = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--sandbox",
                "read-only", "--color", "never", "--model", model, "--output-last-message", str(tmp / "answer.txt"),
                "-"]
        prompt = f"{system}\n\n---\n\n{_as_one_prompt(messages)}"
        for _progress in _run_cli("Codex", argv, prompt, tmp, cancel):
            pass
        if cancel.is_set():
            return
        answer = (tmp / "answer.txt").read_text(encoding="utf-8").strip() if (tmp / "answer.txt").exists() else ""
        if not answer:
            raise AIUnavailable("Codex finished without an answer.")
        yield answer


# ───────────────────────── HTTP providers ─────────────────────────

def _has_env(variable: str) -> Callable[[], str]:
    return lambda: "" if os.environ.get(variable) else f"{variable} is not set."


def _sse(name: str, url: str, headers: dict, body: dict, cancel: threading.Event) -> Iterator[dict]:
    """POST `body` and yield the JSON payload of each server-sent event, until the stream ends or `cancel` is set.
    Raises AIUnavailable for a refused request or a broken connection."""
    try:
        with requests.post(url, headers=headers, json=body, stream=True, timeout=(10, TIMEOUT_S)) as response:
            if response.status_code != 200:
                raise AIUnavailable(f"The {name} API answered {response.status_code}: {_api_error(response)}")
            for raw in response.iter_lines():
                if cancel.is_set():
                    return
                line = raw.decode("utf-8")
                if line.startswith("data:") and line[5:].strip() != "[DONE]":
                    yield json.loads(line[5:])
    except requests.RequestException as e:
        raise AIUnavailable(f"Could not reach the {name} API: {str(e)[:200]}") from e


def _api_error(response: requests.Response) -> str:
    """The message of an error response; both APIs send {"error": {"message": ...}}."""
    try:
        return str(response.json()["error"]["message"])[:300]
    except (ValueError, KeyError, TypeError):
        return response.text[:300]


def _anthropic(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event) -> Iterator[str]:
    """The Messages API, streamed. The system prompt (tutor rules + packed map) is one cached block: the next
    question on the same focus within five minutes reads it from the cache. The message history is not cached
    because its window slides."""
    base = os.environ.get("ANTHROPIC_BASE_URL", "https://api.anthropic.com").rstrip("/")
    headers = {"x-api-key": os.environ["ANTHROPIC_API_KEY"], "anthropic-version": ANTHROPIC_VERSION,
               "content-type": "application/json"}
    body = {"model": model, "max_tokens": MAX_OUTPUT_TOKENS, "stream": True, "messages": messages,
            "system": [{"type": "text", "text": system, "cache_control": {"type": "ephemeral"}}]}
    if model in ANTHROPIC_FALLBACK_MODELS:                # a declined request is retried on the fallback model
        headers["anthropic-beta"] = ANTHROPIC_FALLBACK_BETA
        body["fallbacks"] = "default"
    for event in _sse("Anthropic", f"{base}/v1/messages", headers, body, cancel):
        kind = event.get("type")
        if kind == "message_start":
            counts = event["message"]["usage"]
            usage["model"] = event["message"].get("model") or model
            usage["tokens_in"] = sum(counts.get(k) or 0 for k in (
                "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
        elif kind == "content_block_delta" and event["delta"].get("type") == "text_delta":
            yield event["delta"]["text"]
        elif kind == "message_delta":
            usage["tokens_out"] = event["usage"]["output_tokens"]
            if event["delta"].get("stop_reason") == "refusal":
                raise AIUnavailable("The model declined to answer this request.")
        elif kind == "error":
            raise AIUnavailable(f"The Anthropic API reported an error: {event['error'].get('message', '')[:300]}")


def _openai(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event) -> Iterator[str]:
    """Chat completions, streamed, with the usage chunk asked for. Written from the API reference; not yet run
    against the live API."""
    headers = {"Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}", "Content-Type": "application/json"}
    body = {"model": model, "stream": True, "stream_options": {"include_usage": True},
            "max_completion_tokens": MAX_OUTPUT_TOKENS, "messages": [{"role": "system", "content": system}, *messages]}
    for chunk in _sse("OpenAI", OPENAI_URL, headers, body, cancel):
        if chunk.get("error"):
            raise AIUnavailable(f"The OpenAI API reported an error: {str(chunk['error'].get('message', ''))[:300]}")
        if chunk.get("usage"):
            usage["tokens_in"] = chunk["usage"]["prompt_tokens"]
            usage["tokens_out"] = chunk["usage"]["completion_tokens"]
        for choice in chunk.get("choices") or []:
            text = (choice.get("delta") or {}).get("content")
            if text:
                yield text


# In order of preference. `claude --model` takes the alias "sonnet" for the latest Sonnet.
PROVIDERS: dict[str, Provider] = {p.name: p for p in (
    Provider("claude-cli", "sonnet", _on_path("claude"), _claude_cli),
    Provider("codex-cli", "gpt-6.2-sol", _on_path("codex"), _codex_cli),
    Provider("anthropic", "claude-sonnet-5-5", _has_env("ANTHROPIC_API_KEY"), _anthropic),
    Provider("openai", "gpt-6.2-sol", _has_env("OPENAI_API_KEY"), _openai),
)}


# ───────────────────────── explaining a trace ─────────────────────────

EXPLAIN_SYSTEM = """\
You locate the gap behind one failed LeetCode attempt. You are given the learner's code, the verdict, the failure \
symptoms, a summary of the failing cases, and candidate blocks (concepts) with their propositions. Choose the one \
candidate that the code most clearly gets wrong or fails to use, and the proposition in it that the code breaks, \
if one fits.
Answer with one JSON object and nothing else, no code fence:
{"block_id": "<a candidate's code>", "prop_id": "<a proposition id of that candidate, or null>", \
"summary": "<2 to 3 sentences: what in the code shows the gap>", "next_step": "<one concrete thing to do next>"}"""


def explain_trace(con: sqlite3.Connection, trace_id: int) -> dict:
    """Ask the model which suspect block, and which of its propositions, a failed attempt came from. Stores
    {"block_id", "prop_id", "summary", "next_step", "model"} in trace.ai, commits and returns it. Raises
    NoSuchTrace, ValueError for a trace without suspects, AIUnavailable when the model fails or its answer cannot
    be read."""
    trace = one(con, """
        SELECT t.origin AS failed_block, t.suspects, a.track, a.slug, a.verdict, a.origin AS via, a.code, a.symptoms,
               a.detail, COALESCE(p.title, a.slug) AS title
        FROM trace t JOIN attempt a ON a.id = t.attempt_id LEFT JOIN problem p ON p.slug = a.slug
        WHERE t.id = ?""", (trace_id,))
    if not trace:
        raise NoSuchTrace(f"No trace {trace_id}.")
    suspects = jload(trace["suspects"], [])[:5]
    if not suspects:
        raise ValueError(f"Trace {trace_id} has no suspects to explain.")
    props = {s["block_id"]: rows(con, "SELECT id, kind, text FROM prop WHERE block_id = ? ORDER BY pos, id",
                                 (s["block_id"],)) for s in suspects}
    usage: dict = {}
    prompt = _explain_prompt(con, trace, suspects, props)
    answer = "".join(stream(EXPLAIN_SYSTEM, [{"role": "user", "content": prompt}], usage=usage))
    found = _read_explanation(answer, trace["track"], [s["block_id"] for s in suspects], props)
    found["model"] = usage["model"]
    con.execute("UPDATE trace SET ai = ? WHERE id = ?", (jdump(found), trace_id))
    con.commit()
    return found


def _clip(text: str, n: int) -> str:
    text = text.strip()
    return text if len(text) <= n else f"{text[:n]}… [{len(text) - n} more characters]"


def _local(track: str, ident: str) -> str:
    """A global id without its track prefix: 'sql:S3.2/p1' -> 'S3.2/p1'."""
    return ident.removeprefix(track + ":")


def _global(track: str, ident: object) -> str | None:
    """A block or proposition id as the model wrote it (with or without the track prefix) as a global id."""
    if not isinstance(ident, str):
        return None
    return ident if ident.startswith(track + ":") else f"{track}:{ident}"


def _explain_prompt(con: sqlite3.Connection, trace: dict, suspects: list[dict], props: dict[str, list[dict]]) -> str:
    """The failed attempt and the candidates, within about 1,500 tokens: code up to 1,600 characters, cases up to
    600, each candidate up to 720. Ids are written without the track prefix."""
    track = trace["track"]
    symptoms = ", ".join(jload(trace["symptoms"], [])) or "none"
    lines = [f"Problem: {trace['slug']} ({trace['title']}), a problem of block {_local(track, trace['failed_block'])}",
             f"Verdict: {trace['verdict']} ({trace['via']}). Symptoms: {symptoms}"]
    cases = _case_summary(jload(trace["detail"], {}))
    if cases:
        lines += ["Failing cases:", cases]
    lines += ["Code:", _clip(trace["code"], 1600) or "(no code was stored)", "Candidates, most suspected first:"]
    for s in suspects:
        b = one(con, "SELECT code, name, definition FROM block WHERE id = ?", (s["block_id"],))
        head = f"{b['code']} {b['name']}" if b else _local(track, s["block_id"])
        body = [f"  {_local(track, p['id'])} {p['kind']}: {' '.join(p['text'].split())[:140]}"
                for p in props[s["block_id"]]]
        if not body and b:                                # a block whose propositions are not written yet
            body = [f"  definition: {' '.join(b['definition'].split())[:300]}"]
        lines.append(_clip("\n".join([head] + body), 720))
    return "\n".join(lines)


def _case_summary(detail: dict) -> str:
    """What failed, from attempt.detail, in at most 600 characters: the judge's message, then for up to two
    failing cases the error or how the output differs from the expected one. A detail of another shape is quoted."""
    lines = [str(detail["message"])] if detail.get("message") else []
    cases = [c for c in detail.get("cases") or [] if isinstance(c, dict) and not c.get("pass")]
    if isinstance(detail.get("failed_case"), dict):
        cases.append(detail["failed_case"])
    lines += [_case_line(c) for c in cases[:2]]
    if not lines and detail:
        lines = [jdump(detail)]
    return _clip("\n".join(lines), 600)


def _case_line(case: dict) -> str:
    got, expected = case.get("got"), case.get("expected")
    if case.get("error"):
        return f"- error: {str(case['error'])[:200]}"
    if isinstance(got, dict) and isinstance(expected, dict):  # SQL: {"headers": [...], "values": [[...]]}
        want, have = expected.get("values") or [], got.get("values") or []
        missing = [r for r in want if r not in have][:3]
        extra = [r for r in have if r not in want][:3]
        return (f"- expected {len(want)} rows {jdump(expected.get('headers'))}, got {len(have)} rows "
                f"{jdump(got.get('headers'))}; rows missing: {jdump(missing)}; rows not expected: {jdump(extra)}")
    return f"- input {jdump(case.get('input'))[:160]}; expected {jdump(expected)[:120]}; got {jdump(got)[:120]}"


def _read_explanation(answer: str, track: str, suspects: list[str], props: dict[str, list[dict]]) -> dict:
    """The model's answer as {"block_id", "prop_id", "summary", "next_step"} with global ids. The answer must be a
    JSON object, bare or in one fenced block. A block that is not a suspect is replaced by the top suspect, and the
    summary says so; a proposition that is not in the chosen block becomes None."""
    fenced = re.search(r"```(?:json)?\s*(\{.*\})\s*```", answer, re.DOTALL)
    try:
        data = json.loads(fenced.group(1) if fenced else answer)
    except ValueError:
        data = None
    if not isinstance(data, dict) or not all(isinstance(data.get(k), str) and data[k].strip()
                                             for k in ("summary", "next_step")):
        raise AIUnavailable("The model did not answer in the form it was asked for. Try again.")
    block_id, prop_id = _global(track, data.get("block_id")), _global(track, data.get("prop_id"))
    summary = data["summary"].strip()
    if block_id not in suspects:
        summary = (f"(The model named {data.get('block_id')!r}, which is not one of the suspects; "
                   f"the top suspect is kept.) {summary}")
        block_id, prop_id = suspects[0], None
    elif prop_id not in {p["id"] for p in props[block_id]}:
        prop_id = None
    return {"block_id": block_id, "prop_id": prop_id, "summary": summary, "next_step": data["next_step"].strip()}
