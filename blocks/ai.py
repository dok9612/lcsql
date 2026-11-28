"""The model behind "Ask AI": one streaming interface over four providers.

  claude-cli   the Claude Code CLI in print mode (your Claude subscription; no tools, no project context)
  codex-cli    `codex exec` (your ChatGPT plan through Codex; the answer arrives in one piece)
  anthropic    the Messages API over HTTPS, when ANTHROPIC_API_KEY is set
  openai       chat completions over HTTPS, when OPENAI_API_KEY is set

The selection (provider, model, reasoning effort) is, in order: the owner's choice from the app's AI menu, stored in
the meta table as ai.provider / ai.model / ai.effort; else BLOCKS_AI (a provider) and BLOCKS_AI_MODEL (a model);
else the first usable provider above with its default model. Every caller (status, stream, complete, explain_trace,
the chat endpoint) resolves it with `selection()`. An empty model means the provider's default, an empty effort the
model's own default (no effort flag is passed). `catalogue()` lists what each provider offers, built at request time
without a network call: Claude's aliases (the latest model of each family), the models Codex itself keeps listed in
its cache, and the custom ids the owner typed. Prompts and keys are never logged.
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
from contextlib import contextmanager
from dataclasses import dataclass, replace
from pathlib import Path

import requests

from . import db
from .db import jdump, jload, one, rows

TIMEOUT_S = 180                       # a CLI run is killed after this long; an HTTP stream may stall this long
CHECK_TIMEOUT_S = 60                  # `check` gives up after this long
MAX_OUTPUT_TOKENS = 16000             # a ceiling, not a target: the tutor is told to be brief
CLAUDE_EFFORTS = ("low", "medium", "high", "xhigh", "max")                # `claude --effort`, Claude Code 2.1
CLAUDE_ALIASES = (("fable", "Fable"), ("opus", "Opus"), ("sonnet", "Sonnet"), ("haiku", "Haiku"))
CODEX_FALLBACK_EFFORTS = ("low", "medium", "high")                  # offered while Codex's model list is unreadable
MODEL_ID = re.compile(r"[A-Za-z0-9._:/\[\]][A-Za-z0-9._:/\[\]-]{0,99}")  # 1 to 100 characters, no leading hyphen
EFFORT = re.compile(r"[a-z]{1,16}")
CUSTOM_KEPT = 5                       # custom model ids remembered per provider
CHOICE = ("ai.provider", "ai.model", "ai.effort")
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
class Listing:
    """What a provider offers. A model is {"id", "name", "note", "efforts": [...], "default_effort"}, where
    default_effort is '' when the provider does not say."""
    models: list[dict]                # best first; never empty once it went through `_listing`
    efforts: list[str]                # what a model id that is not listed may take ([] = no effort setting)
    default: str = ""                 # the default model when it is not Provider.model
    note: str = ""                    # why the list is short or missing; '' when it is fine


@dataclass(frozen=True)
class Provider:
    name: str
    model: str                        # the built-in default: a mid-tier model
    missing: Callable[[], str]        # '' when the provider can be used, else what is missing
    run: Callable[..., Iterator[str]]  # (model, system, messages, usage, cancel, *, effort='') -> text deltas; the
    #                                   effort keyword is passed only when it is not ''
    label: str = ""                   # what the owner calls it: "Claude", "ChatGPT"
    account: str = ""                 # whose usage a request spends, in plain words
    listing: Callable[[], Listing] | None = None   # None: the default model only, no effort setting
    keyed: bool = False               # paid with an API key: offered only while the key is set


@dataclass(frozen=True)
class Selection:
    provider: str                     # '' when no provider can be used
    model: str                        # never '' for a known provider: '' resolves to its default model
    effort: str                       # '' = the model's own default
    source: str                       # "choice" (stored), "env" (BLOCKS_AI / BLOCKS_AI_MODEL) or "default"


# ───────────────────────── the interface ─────────────────────────

def selection(con: sqlite3.Connection | None = None, *, provider: str | None = None, model: str | None = None,
              effort: str | None = None) -> Selection:
    """The provider, model and effort a request uses: the stored choice, else the environment, else the first usable
    provider with its default model. A stored provider that no longer exists is ignored. `provider`, `model` and
    `effort` override it when given (another provider starts from its own defaults). `con` is the database to read
    the choice from (default: a connection of its own); an unreadable database counts as no choice."""
    stored = _stored(con)
    env_name, env_model = os.environ.get("BLOCKS_AI", "").strip(), os.environ.get("BLOCKS_AI_MODEL", "").strip()
    if stored["provider"] in PROVIDERS:
        sel = Selection(stored["provider"], stored["model"], stored["effort"], "choice")
    elif env_name or env_model:
        sel = Selection(env_name or _first_usable(), env_model, "", "env")
    else:
        sel = Selection(_first_usable(), "", "", "default")
    if provider is not None and provider != sel.provider:
        sel = Selection(provider, "", "", sel.source)
    sel = replace(sel, model=sel.model if model is None else model.strip(),
                  effort=sel.effort if effort is None else effort.strip())
    if not sel.model and sel.provider in PROVIDERS:
        sel = replace(sel, model=default_model(PROVIDERS[sel.provider]))
    return sel


def status(con: sqlite3.Connection | None = None) -> dict:
    """The selection `stream` would use and whether it can run: {"provider", "model", "effort", "available", "why"}."""
    return _status_of(selection(con))


def stream(system: str, messages: list[dict], *, usage: dict | None = None, cancel: threading.Event | None = None,
           provider: str | None = None, model: str | None = None, effort: str | None = None) -> Iterator[str]:
    """Text deltas of the model's answer to `messages` ([{"role": "user" | "assistant", "content": str}], oldest
    first, ending with a user message) under the system prompt `system`, from the current selection (`provider`,
    `model` and `effort` override it). `usage`, if given, receives "model" (the id the provider reports it resolved
    to, when it reports one) and, when the provider reports them, "tokens_in" and "tokens_out". A resolved id is
    remembered for the catalogue. Setting `cancel` stops the stream and kills a CLI that is still running. Raises
    AIUnavailable."""
    sel = selection(provider=provider, model=model, effort=effort)
    st = _status_of(sel)
    if not st["available"]:
        raise AIUnavailable(st["why"])
    usage = {} if usage is None else usage
    usage["model"] = sel.model
    extra = {"effort": sel.effort} if sel.effort else {}
    try:
        yield from PROVIDERS[sel.provider].run(sel.model, system, messages, usage, cancel or threading.Event(),
                                               **extra)
    finally:
        _remember_resolved(sel, usage.get("model"))


def complete(system: str, prompt: str, *, provider: str | None = None, model: str | None = None,
             effort: str | None = None, usage: dict | None = None) -> str:
    """The model's whole answer to one user message `prompt`, as one string, from the current selection (`provider`,
    `model` and `effort` override it). `usage` as for `stream`. Raises AIUnavailable, also for an empty answer."""
    answer = "".join(stream(system, [{"role": "user", "content": prompt}], usage=usage, provider=provider,
                            model=model, effort=effort))
    if not answer.strip():
        raise AIUnavailable("The model sent an empty answer.")
    return answer


CHECK_SYSTEM = "You are a connection check. Answer with the single word: ok"


def check(timeout_s: float = CHECK_TIMEOUT_S) -> dict:
    """Send a one-line prompt through the current selection and time it: {"ok", "model" (the id that answered, as
    the provider resolved it), "ms", "error" ('' when ok)}. Gives up after `timeout_s` seconds (a CLI still running
    is killed). Never raises."""
    usage: dict = {}
    cancel = threading.Event()
    out: dict = {}

    def run() -> None:
        try:
            out["answer"] = "".join(stream(CHECK_SYSTEM, [{"role": "user", "content": "Say ok."}], usage=usage,
                                           cancel=cancel))
        except AIUnavailable as e:
            out["error"] = str(e)
        except Exception as e:                            # a bug in a provider must still give an answer here
            out["error"] = f"{type(e).__name__}: {e}"

    started = time.monotonic()
    worker = threading.Thread(target=run, daemon=True)
    worker.start()
    worker.join(timeout_s)
    ms = round((time.monotonic() - started) * 1000)
    if worker.is_alive():
        cancel.set()
        return {"ok": False, "model": usage.get("model", ""), "ms": ms,
                "error": f"No answer within {timeout_s:g} seconds."}
    error = out.get("error") or ("" if out.get("answer", "").strip() else "The model sent an empty answer.")
    return {"ok": not error, "model": usage.get("model", ""), "ms": ms, "error": error}


# ───────────────────────── the owner's choice and the catalogue ─────────────────────────

def overview(con: sqlite3.Connection | None = None) -> dict:
    """The GET /api/ai payload: {"status": status(), "selected": {"provider", "model", "effort", "source"},
    "providers": catalogue()}."""
    with _connection(con) as c:
        sel = selection(c)
        return {"status": _status_of(sel),
                "selected": {"provider": sel.provider, "model": sel.model, "effort": sel.effort, "source": sel.source},
                "providers": _catalogue(c, sel)}


def catalogue(con: sqlite3.Connection | None = None) -> list[dict]:
    """What each provider offers: [{"name", "label", "account", "available", "why", "note", "default_model",
    "efforts": [...], "models": [{"id", "name", "note", "efforts", "default_effort", "resolved", "custom"}]}].
    A provider paid with an API key is listed only while its key is set (or while it is selected). `resolved` is the
    id the model answered as the last time it was used ('' when not known yet); `custom` marks an id the owner typed
    (the last CUSTOM_KEPT per provider) or one set by BLOCKS_AI_MODEL."""
    with _connection(con) as c:
        return _catalogue(c, selection(c))


def choose(con: sqlite3.Connection, provider: str, model: str = "", effort: str = "") -> None:
    """Store the owner's choice and commit. `model` '' is the provider's default, `effort` '' the model's own. A
    model that is not listed is remembered as a custom id. Raises ValueError with a sentence the UI can show."""
    p = PROVIDERS.get(provider) if isinstance(provider, str) else None
    if p is None:
        raise ValueError(f"{provider!r} is not a provider; use one of: {', '.join(PROVIDERS)}.")
    why = p.missing()
    if why:
        raise ValueError(f"{p.label or p.name} cannot be used here: {why}")
    model, effort = model.strip(), effort.strip()
    if model and not MODEL_ID.fullmatch(model):
        raise ValueError("A model id is 1 to 100 characters: letters, digits and . _ : / [ ] - (not a leading -).")
    listing = _listing(p)
    listed = {m["id"]: m for m in listing.models}
    target = model or default_model(p)
    efforts = listed[target]["efforts"] if target in listed else listing.efforts
    if effort and effort not in efforts:
        takes = f"takes the effort {', '.join(efforts)}" if efforts else "has no effort setting"
        raise ValueError(f"{p.label or p.name} {target} {takes}, not {effort!r}.")
    for key, value in zip(CHOICE, (provider, model, effort)):
        db.meta_set(con, key, value)
    if model and model not in listed:
        kept = [model] + [m for m in _custom_ids(con, provider) if m != model]
        db.meta_set(con, f"ai.custom.{provider}", jdump(kept[:CUSTOM_KEPT]))
    con.commit()


def reset(con: sqlite3.Connection) -> None:
    """Forget the stored choice (the custom ids and resolved ids stay) and commit: the environment or the default
    applies again."""
    con.execute(f"DELETE FROM meta WHERE key IN ({', '.join('?' for _ in CHOICE)})", CHOICE)
    con.commit()


def default_model(p: Provider) -> str:
    """The model used when none is chosen: for Codex the first one it lists, else the built-in default."""
    return _listing(p).default or p.model


@contextmanager
def _connection(con: sqlite3.Connection | None) -> Iterator[sqlite3.Connection]:
    if con is not None:
        yield con
        return
    own = db.connect()
    try:
        yield own
    finally:
        own.close()


def _stored(con: sqlite3.Connection | None) -> dict:
    try:
        with _connection(con) as c:
            return {key.removeprefix("ai."): db.meta_get(c, key) for key in CHOICE}
    except sqlite3.Error:
        return {"provider": "", "model": "", "effort": ""}


def _custom_ids(con: sqlite3.Connection, provider: str) -> list[str]:
    kept = jload(db.meta_get(con, f"ai.custom.{provider}"), [])
    return [m for m in kept if isinstance(m, str) and MODEL_ID.fullmatch(m)] if isinstance(kept, list) else []


def _remember_resolved(sel: Selection, resolved: object) -> None:
    """Keep the id a model answered as (Claude's alias "sonnet" -> "claude-sonnet-5-5") for the catalogue."""
    if not isinstance(resolved, str) or not resolved or resolved == sel.model:
        return
    key = f"ai.seen.{sel.provider}.{sel.model}"
    try:
        with _connection(None) as c:
            if db.meta_get(c, key) != resolved:
                db.meta_set(c, key, resolved)
                c.commit()
    except sqlite3.Error:
        pass                                              # a locked database costs only the hint


def _first_usable() -> str:
    return next((p.name for p in PROVIDERS.values() if not p.missing()), "")


def _status_of(sel: Selection) -> dict:
    out = {"provider": sel.provider, "model": sel.model, "effort": sel.effort, "available": False, "why": ""}
    if not sel.provider:
        out["why"] = ("No AI provider found: install the Claude Code or Codex CLI, or set ANTHROPIC_API_KEY or "
                      "OPENAI_API_KEY.")
    elif sel.provider not in PROVIDERS:
        named = f"BLOCKS_AI={sel.provider}" if sel.source == "env" else sel.provider
        out.update(model="", effort="", why=f"{named} is not a provider; use one of: {', '.join(PROVIDERS)}.")
    elif not MODEL_ID.fullmatch(sel.model):
        out["why"] = f"{sel.model!r} is not a model id: use 1 to 100 letters, digits and . _ : / [ ] -."
    elif sel.effort and not EFFORT.fullmatch(sel.effort):
        out["why"] = f"{sel.effort!r} is not a reasoning effort."
    else:
        out["why"] = PROVIDERS[sel.provider].missing()
        out["available"] = not out["why"]
    return out


def _listing(p: Provider) -> Listing:
    """The provider's listing, with its default model as the one row when it lists none."""
    listing = p.listing() if p.listing else Listing([], [])
    if listing.models:
        return listing
    note = "The built-in default" + (" (the model list is unavailable)" if listing.note else "")
    row = {"id": p.model, "name": p.model, "note": note, "efforts": list(listing.efforts), "default_effort": ""}
    return replace(listing, models=[row])


def _catalogue(con: sqlite3.Connection, sel: Selection) -> list[dict]:
    meta = {r[0]: r[1] for r in con.execute("SELECT key, value FROM meta WHERE key LIKE 'ai.%'")}
    out = []
    for p in PROVIDERS.values():
        why = p.missing()
        if p.keyed and why and p.name != sel.provider:
            continue
        listing = _listing(p)
        models = [{**m, "custom": False} for m in listing.models]
        mine = _custom_ids(con, p.name)
        if sel.provider == p.name and sel.model not in mine:
            mine.append(sel.model)
        for ident in mine:
            if MODEL_ID.fullmatch(ident) and ident not in {m["id"] for m in models}:
                note = ("Set by BLOCKS_AI_MODEL" if sel.source == "env" and ident == sel.model
                        else "A model id you typed")
                models.append({"id": ident, "name": ident, "note": note, "efforts": list(listing.efforts),
                               "default_effort": "", "custom": True})
        for m in models:
            m["resolved"] = meta.get(f"ai.seen.{p.name}.{m['id']}", "")
        out.append({"name": p.name, "label": p.label or p.name, "account": p.account, "available": not why,
                    "why": why, "note": listing.note, "default_model": default_model(p),
                    "efforts": list(listing.efforts), "models": models})
    return out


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
            said = _last_words(stderr.read().decode("utf-8", "replace"))
            raise AIUnavailable(f"{name} exited with status {proc.returncode}: {_advise(said, name)}")


ANSI = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
LIMITED = re.compile(r"usage limit|rate limit|hit your( usage)? limit|limit reached|limit exceeded|quota|"
                     r"out of (credits|usage)|too many requests", re.I)
SIGNED_OUT = re.compile(r"not logged in|logged out|/login|please (log|sign) ?in|codex login|sign in again|"
                        r"unauthori[sz]ed|invalid api key|authenticat|credentials", re.I)
LOGIN = {"Claude Code": "claude, then /login", "Codex": "codex login"}


def _last_words(stderr: str) -> str:
    """What a failed CLI said, from its stderr: its last ERROR line when it has one (Codex echoes the prompt there
    first), else the end of the output, at most 300 characters."""
    lines = [ANSI.sub("", line).strip() for line in stderr.splitlines()]
    errors = [re.sub(r"^error\s*:?\s*", "", line, flags=re.I) for line in lines if re.match(r"error\b", line, re.I)]
    said = errors[-1] if errors else " ".join(line for line in lines if line)
    return said[-300:] or "no error output"


def _advise(said: str, name: str) -> str:
    """A CLI's message as a sentence, with what to do when it is a usage limit or a missing login. A reset time
    sent as a Unix timestamp ("…limit reached|1764360000") becomes a local time."""
    said = re.sub(r"\|(\d{10})\b", lambda m: time.strftime(" (it resets at %H:%M on %b %d)", time.localtime(int(m[1]))),
                  said.strip())
    said = said if said.endswith((".", "!", "?", ")")) else f"{said}."
    if LIMITED.search(said):
        return (f"{said} That is your plan's usage limit, not an error in blocks: choose another model or provider "
                "in the AI menu, or wait until it resets.")
    if SIGNED_OUT.search(said):
        how = f" by running `{LOGIN[name]}` in a terminal" if name in LOGIN else ""
        return f"{said} Sign in{how}, then try again."
    return said


def _claude_cli(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event, *,
                effort: str = "") -> Iterator[str]:
    """Claude Code in print mode: our system prompt instead of its own, no tools, no customizations, no MCP
    servers, no saved session, the answer as a stream of JSON events (flags as of Claude Code 2.1). `model` is an
    alias (the latest of a family) or a full name; the id it resolved to is put in usage["model"]. `effort`, when
    given, is passed as --effort."""
    with tempfile.TemporaryDirectory(prefix="blocks-ai-") as tmp:
        tmp = Path(tmp)
        (tmp / "system.txt").write_text(system, encoding="utf-8")
        argv = ["claude", "--print", "--output-format", "stream-json", "--include-partial-messages", "--verbose",
                "--system-prompt-file", str(tmp / "system.txt"), "--tools", "", "--safe-mode", "--strict-mcp-config",
                "--disable-slash-commands", "--no-session-persistence"]
        argv += ["--effort", effort] if effort else []
        argv += ["--model", model]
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
                if event.get("is_error"):                 # a usage limit, a missing login, an unknown model…
                    said = str(event.get("result") or event.get("subtype") or "no reason given")
                    raise AIUnavailable(f"Claude Code failed: {_advise(said, 'Claude Code')}")
                counts = event.get("usage") or {}
                usage["tokens_in"] = sum(counts.get(k) or 0 for k in (
                    "input_tokens", "cache_creation_input_tokens", "cache_read_input_tokens"))
                usage["tokens_out"] = counts.get("output_tokens") or 0
                if not streamed and event.get("result"):  # an answer that came without partial messages
                    yield event["result"]


def _codex_cli(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event, *,
               effort: str = "") -> Iterator[str]:
    """`codex exec`: read-only sandbox, no saved session, the user's config.toml ignored (their login is still
    used). It has no system-prompt flag, so the system prompt leads the prompt; the answer is read from the file
    codex writes its last message to and yielded once. Token counts are not reported. `effort`, when given, is
    passed as -c model_reasoning_effort="<effort>"."""
    if effort and not EFFORT.fullmatch(effort):          # it goes into a TOML value
        raise AIUnavailable(f"{effort!r} is not a reasoning effort.")
    with tempfile.TemporaryDirectory(prefix="blocks-ai-") as tmp:
        tmp = Path(tmp)
        argv = ["codex", "exec", "--skip-git-repo-check", "--ephemeral", "--ignore-user-config", "--sandbox",
                "read-only", "--color", "never", "--model", model]
        argv += ["-c", f'model_reasoning_effort="{effort}"'] if effort else []
        argv += ["--output-last-message", str(tmp / "answer.txt"), "-"]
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


def _anthropic(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event, *,
               effort: str = "") -> Iterator[str]:
    """The Messages API, streamed. The system prompt (tutor rules + packed map) is one cached block: the next
    question on the same focus within five minutes reads it from the cache. The message history is not cached
    because its window slides. No effort is sent (the catalogue offers none for it)."""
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


def _openai(model: str, system: str, messages: list[dict], usage: dict, cancel: threading.Event, *,
            effort: str = "") -> Iterator[str]:
    """Chat completions, streamed, with the usage chunk asked for. Written from the API reference; not yet run
    against the live API. No effort is sent (the catalogue offers none for it)."""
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


# ───────────────────────── what each provider offers ─────────────────────────

def _claude_listing() -> Listing:
    """Claude Code has no command that lists models, but its aliases always name the latest model of a family; the
    id an alias resolved to is learnt from each run (see `catalogue`)."""
    models = [{"id": alias, "name": name, "note": f"The latest {name} model", "efforts": list(CLAUDE_EFFORTS),
               "default_effort": ""} for alias, name in CLAUDE_ALIASES]
    return Listing(models, list(CLAUDE_EFFORTS))


_codex_memo: dict = {}


def _codex_listing() -> Listing:
    """The models Codex offers this account, from the list Codex itself keeps fresh in $CODEX_HOME/models_cache.json
    (default ~/.codex): those with visibility "list", by priority, the first being the default. Only slug,
    display_name, description, visibility, priority, default_reasoning_level and supported_reasoning_levels are
    read. Parsed again only when the file changes. A missing or unreadable file gives no models and a note."""
    home = os.environ.get("CODEX_HOME")
    path = (Path(home) if home else Path.home() / ".codex") / "models_cache.json"
    where = "$CODEX_HOME/models_cache.json" if home else "~/.codex/models_cache.json"
    try:
        st = path.stat()
    except OSError:
        return Listing([], list(CODEX_FALLBACK_EFFORTS),
                       note=f"Codex has not saved its model list yet ({where} is missing): run codex once to fetch "
                            "it. Until then only the built-in default is offered.")
    key = (str(path), st.st_mtime_ns, st.st_size)
    if _codex_memo.get("key") != key:
        _codex_memo.update(key=key, listing=_read_codex_models(path, where))
    return _codex_memo["listing"]


def _read_codex_models(path: Path, where: str) -> Listing:
    try:
        listed = [m for m in json.loads(path.read_bytes())["models"]
                  if isinstance(m, dict) and m.get("visibility") == "list" and isinstance(m.get("slug"), str)
                  and MODEL_ID.fullmatch(m["slug"])]
    except (OSError, ValueError, KeyError, TypeError) as e:
        return Listing([], list(CODEX_FALLBACK_EFFORTS),
                       note=f"Codex's model list ({where}) could not be read ({type(e).__name__}): only the built-in "
                            "default is offered.")
    listed.sort(key=lambda m: m["priority"] if isinstance(m.get("priority"), int | float) else float("inf"))
    models, efforts = [], []
    for m in listed:
        levels = [x.get("effort") if isinstance(x, dict) else x for x in m.get("supported_reasoning_levels") or []]
        levels = [x for x in dict.fromkeys(levels) if isinstance(x, str) and EFFORT.fullmatch(x)]
        default = m.get("default_reasoning_level")
        models.append({"id": m["slug"], "name": str(m.get("display_name") or m["slug"]),
                       "note": _first_sentence(str(m.get("description") or "")), "efforts": levels,
                       "default_effort": default if default in levels else ""})
        efforts += [x for x in levels if x not in efforts]
    if not models:
        return Listing([], list(CODEX_FALLBACK_EFFORTS),
                       note=f"Codex's model list ({where}) has no model to offer: only the built-in default is.")
    return Listing(models, efforts, default=models[0]["id"])


def _first_sentence(text: str) -> str:
    text = " ".join(text.split())
    found = re.match(r"(.+?[.!?])(\s|$)", text)
    return (found[1] if found else text)[:200]


# In order of preference. `claude --model` takes the alias "sonnet" for the latest Sonnet.
PROVIDERS: dict[str, Provider] = {p.name: p for p in (
    Provider("claude-cli", "sonnet", _on_path("claude"), _claude_cli, label="Claude",
             account="Your Claude subscription, through the Claude Code CLI", listing=_claude_listing),
    Provider("codex-cli", "gpt-6.2-sol", _on_path("codex"), _codex_cli, label="ChatGPT",
             account="Your ChatGPT plan, through the Codex CLI", listing=_codex_listing),
    Provider("anthropic", "claude-sonnet-5-5", _has_env("ANTHROPIC_API_KEY"), _anthropic, label="Anthropic API",
             account="Your Anthropic API key (ANTHROPIC_API_KEY), billed per token", keyed=True),
    Provider("openai", "gpt-6.2-sol", _has_env("OPENAI_API_KEY"), _openai, label="OpenAI API",
             account="Your OpenAI API key (OPENAI_API_KEY), billed per token", keyed=True),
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
