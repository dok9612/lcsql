"""Link problems to the propositions they turn on (problems[].props in a curriculum file).

A problem is labelled with blocks: one primary block and the blocks it requires. That says which concept a problem
belongs to, not which claim inside the concept it exercises, so a proposition has nowhere to send the learner. This
module closes that gap: block by block it gives a model the block's propositions and the problems that use the
block, and asks which propositions each problem turns on (the claims its solution has to apply on purpose and the
traps it springs).

  uv run python -m blocks link sql               ask the model, then write problems[].props into the curriculum file
  uv run python -m blocks link sql --dry-run     print what would be asked and how large it is; calls nothing
  uv run python -m blocks link sql --block S2.1  only this block (repeatable); the other blocks keep their links

Answers are kept in data/work/links/<track>/ under the hash of the question that produced them, so a second run
asks only what changed (a block's propositions, its problems, or the instructions). The model is sent the
propositions' text and, for each problem, its title, cue and trap, plus the opening of its statement when it has
neither cue nor trap. Nothing else leaves the machine. After a run: `blocks load <track>` puts the links in the app.
"""
from __future__ import annotations

import hashlib
import html
import json
import re
import sqlite3
import threading
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, as_completed
from dataclasses import dataclass

from . import ai, config, curriculum, db

CHUNK = 40                            # problems in one question
MAX_PRIMARY, MAX_REQUIRES = 3, 2      # propositions kept per problem, for its primary block and for a required one
PROVIDER, MODEL = "claude-cli", "sonnet"
TRIES = 3
OPENING_CHARS = 480                   # of a statement, when the problem has neither cue nor trap

SYSTEM = """\
You label practice problems with the propositions they turn on. You are given one block of a curriculum (one \
concept), its propositions, and problems whose solutions use that block. For each problem, name the propositions of \
this block that the problem turns on.

A problem turns on a proposition when a solver who does not hold that proposition would most likely get this \
problem wrong or get stuck on it: it is the claim the solution has to apply on purpose, or the trap the problem \
springs.

Rules:
- Use only the labels given (p1, p2, ...). Most decisive first, at most 3 per problem.
- A trap proposition belongs to a problem only when that problem really springs it: its statement, its data or its \
hidden cases punish the wrong belief. Do not attach a trap because it is merely conceivable there.
- A proposition that is simply true of every solution in the block does not count, except for a plain first-contact \
problem that exercises exactly that definition or rule and nothing more.
- A problem marked primary has this block at its crux: give at least 1 label unless nothing fits. A problem marked \
requires uses the block only as an ingredient of a solution whose crux is elsewhere: give 0 to 2 labels, and [] \
when the block is used in passing.
- These are LeetCode problems: use what you know about each one together with the cue and the trap given.
Answer with one JSON object and nothing else, no code fence, with one key per problem given: \
{"<slug>": ["p3", "p7"], "<slug>": []}"""


@dataclass(frozen=True)
class Question:
    """One request to the model: a block and up to CHUNK of its problems."""
    block: str                        # the block's id in the file, 'S2.1'
    part: int                         # which slice of the block's problems, from 0
    roles: dict[str, str]             # slug -> 'primary' | 'requires', in the order asked
    labels: tuple[str, ...]           # the block's proposition labels: 'p1', 'p2', ...
    prompt: str

    @property
    def key(self) -> str:
        return hashlib.sha1(f"{SYSTEM}\n{self.prompt}".encode()).hexdigest()[:16]

    @property
    def name(self) -> str:
        return f"{self.block}.{self.part}"


def _label(prop_id: str) -> str:
    return "p" + prop_id.rsplit("/p", 1)[-1]


def _one_line(text: str) -> str:
    return " ".join(str(text or "").split())


def opening(content: str, limit: int = OPENING_CHARS) -> str:
    """The start of a statement as plain text: tags and entities removed, cut before the first example."""
    text = html.unescape(re.sub(r"<[^>]+>", " ", content or ""))
    text = _one_line(text)
    cut = re.search(r"\bExample\s*1\b", text)
    if cut and cut.start() > 60:
        text = text[:cut.start()].rstrip()
    if len(text) > limit:
        text = text[:limit].rsplit(" ", 1)[0] + " ..."
    return text


def facts(con: sqlite3.Connection, track: str) -> dict[str, dict]:
    """What the database knows about the track's problems: {slug: {"num", "title", "diff", "content"}}."""
    return {r["slug"]: r for r in db.rows(con, "SELECT slug, num, title, diff, content FROM problem WHERE track = ?",
                                          (track,))}


def questions(doc: dict, known: dict[str, dict] | None = None, only: set[str] | None = None,
              chunk: int = CHUNK) -> list[Question]:
    """The questions for `doc`: for each block that has propositions and problems (primary or requiring it), its
    problems in slices of at most `chunk`, primary ones first. `known` is `facts()` (titles, difficulty, statements);
    without it titles are read off the slugs. `only` keeps the blocks with those ids."""
    known = known or {}
    names = {b["id"]: b["name"] for b in doc["blocks"]}
    out: list[Question] = []
    for b in doc["blocks"]:
        props = b.get("props", [])
        if not props or (only is not None and b["id"] not in only):
            continue
        mine = [(pr, "primary") for pr in doc.get("problems", []) if pr["primary"] == b["id"]]
        mine += [(pr, "requires") for pr in doc.get("problems", []) if b["id"] in pr.get("requires", [])]
        if not mine:
            continue
        head = [f"Block {b['id']}: {b['name']}", f"Definition: {_one_line(b['definition'])}", "", "Propositions:"]
        head += [f"{_label(p['id'])} [{p['kind']}] {_one_line(p['text'])}" for p in props]
        parts = -(-len(mine) // chunk)
        size = -(-len(mine) // parts)                        # slices of nearly equal size
        for i in range(parts):
            rows = mine[i * size:(i + 1) * size]
            lines = [*head, "", "Problems:"]
            for pr, role in rows:
                k = known.get(pr["slug"], {})
                title = k.get("title") or pr["slug"].replace("-", " ").title()
                where = "primary" if role == "primary" else f"requires (its crux is {pr['primary']}: {names[pr['primary']]})"
                lines.append(f"- {pr['slug']} | {where} | {k.get('diff') or '?'} | {title}")
                if pr.get("cue"):
                    lines.append(f"  cue: {_one_line(pr['cue'])}")
                if pr.get("trap"):
                    lines.append(f"  trap: {_one_line(pr['trap'])}")
                if not pr.get("cue") and not pr.get("trap") and k.get("content"):
                    lines.append(f"  statement: {opening(k['content'])}")
            out.append(Question(b["id"], i, {pr["slug"]: role for pr, role in rows},
                                tuple(_label(p["id"]) for p in props), "\n".join(lines)))
    return out


def read_answer(q: Question, text: str) -> dict[str, list[str]]:
    """The model's answer to `q` as {slug: [labels]}: only slugs that were asked, only labels of the block, no
    repeats, cut to MAX_PRIMARY / MAX_REQUIRES. Raises ValueError when the text holds no JSON object or leaves out
    more than a fifth of the problems."""
    start, end = text.find("{"), text.rfind("}")
    if start < 0 or end <= start:
        raise ValueError("no JSON object in the answer")
    try:
        raw = json.loads(text[start:end + 1])
    except ValueError as e:
        raise ValueError(f"the answer is not JSON: {e}") from None
    if not isinstance(raw, dict):
        raise ValueError("the answer is not a JSON object")
    known = set(q.labels)
    out: dict[str, list[str]] = {}
    missing = 0
    for slug, role in q.roles.items():
        got = raw.get(slug)
        if not isinstance(got, list):
            missing += 1
            continue
        keep: list[str] = []
        for lab in got:
            if isinstance(lab, str) and lab in known and lab not in keep:
                keep.append(lab)
        out[slug] = keep[:MAX_PRIMARY if role == "primary" else MAX_REQUIRES]
    if missing * 5 > len(q.roles):
        raise ValueError(f"{missing} of {len(q.roles)} problems are missing from the answer")
    return out


def ask(q: Question, provider: str = PROVIDER, model: str = MODEL) -> tuple[dict[str, list[str]], dict]:
    """Put `q` to the model. Returns (answer as read_answer gives it, usage {"model", "tokens_in", "tokens_out"}).
    Raises ai.AIUnavailable when the model cannot be reached and ValueError when its answer cannot be read."""
    usage: dict = {}
    run = ai.PROVIDERS[provider].run
    text = "".join(run(model, SYSTEM, [{"role": "user", "content": q.prompt}], usage, threading.Event()))
    return read_answer(q, text), usage


def _cache_dir(track: str):
    return config.DATA / "work" / "links" / track


def answers(track: str, asked: list[Question], *, workers: int = 6, provider: str = PROVIDER, model: str = MODEL,
            redo: bool = False, log: Callable[[str], None] = print) -> tuple[dict[str, dict[str, list[str]]], dict]:
    """Answer every question, from the cache where its key is there (unless `redo`), else from the model, `workers`
    at a time and up to TRIES times each. Returns ({block: {slug: [labels]}}, totals {"asked", "cached", "failed":
    [question names], "tokens_in", "tokens_out"}). A question that keeps failing leaves its block out of the result
    for the problems it covered."""
    folder = _cache_dir(track)
    folder.mkdir(parents=True, exist_ok=True)
    out: dict[str, dict[str, list[str]]] = {}
    totals = {"asked": 0, "cached": 0, "failed": [], "tokens_in": 0, "tokens_out": 0}
    lock = threading.Lock()

    def one(q: Question) -> tuple[Question, dict[str, list[str]] | None, str]:
        file = folder / f"{q.name}.json"
        if not redo and file.exists():
            try:
                kept = json.loads(file.read_text())
                if kept.get("key") == q.key:
                    return q, kept["answer"], "cached"
            except ValueError:
                pass
        said = ""
        for attempt in range(TRIES):
            began = time.monotonic()
            try:
                answer, usage = ask(q, provider, model)
            except (ai.AIUnavailable, ValueError) as e:
                said = str(e)[:200]
                time.sleep(4 * (attempt + 1))
                continue
            file.write_text(json.dumps({"key": q.key, "block": q.block, "part": q.part, "model": usage.get("model"),
                                        "answer": answer}, indent=1, ensure_ascii=False))
            with lock:
                totals["tokens_in"] += usage.get("tokens_in") or 0
                totals["tokens_out"] += usage.get("tokens_out") or 0
            return q, answer, f"{time.monotonic() - began:.0f} s"
        return q, None, f"FAILED: {said}"

    with ThreadPoolExecutor(max_workers=max(1, workers)) as pool:
        done = 0
        for future in as_completed([pool.submit(one, q) for q in asked]):
            q, answer, how = future.result()
            done += 1
            if answer is None:
                totals["failed"].append(q.name)
            else:
                totals["cached" if how == "cached" else "asked"] += 1
                out.setdefault(q.block, {}).update(answer)
            linked = sum(1 for v in (answer or {}).values() if v)
            log(f"[{done}/{len(asked)}] {q.name}: {len(q.roles)} problems, {linked} linked ({how})")
    return out, totals


def apply(doc: dict, found: dict[str, dict[str, list[str]]]) -> dict:
    """`doc` with problems[].props set from `found` ({block: {slug: [labels]}}): the primary block's propositions
    first, then each required block's in the order of `requires`. A (problem, block) pair that `found` does not
    cover keeps the propositions the problem already had in that block. A problem with none has no `props` key."""
    problems = []
    for pr in doc.get("problems", []):
        had: dict[str, list[str]] = {}
        for q in pr.get("props", []):
            had.setdefault(q.split("/")[0], []).append(q)
        props: list[str] = []
        for block in [pr["primary"], *pr.get("requires", [])]:
            if pr["slug"] in found.get(block, {}):
                props += [f"{block}/{lab}" for lab in found[block][pr["slug"]]]
            else:
                props += had.get(block, [])
        new = {k: v for k, v in pr.items() if k != "props"}
        if props:
            new["props"] = props
        problems.append(new)
    return dict(doc, problems=problems)


def coverage(doc: dict) -> dict:
    """How far the links reach: {"problems", "linked" (problems with at least one proposition), "links", "props",
    "props_linked", "traps", "traps_linked", "unlinked_traps": [prop ids]}."""
    used: dict[str, int] = {}
    linked = links = 0
    for pr in doc.get("problems", []):
        linked += bool(pr.get("props"))
        for q in pr.get("props", []):
            used[q] = used.get(q, 0) + 1
            links += 1
    props = [(p["id"], p["kind"]) for b in doc["blocks"] for p in b.get("props", [])]
    traps = [i for i, kind in props if kind == "trap"]
    return {"problems": len(doc.get("problems", [])), "linked": linked, "links": links, "props": len(props),
            "props_linked": sum(1 for i, _ in props if i in used), "traps": len(traps),
            "traps_linked": sum(1 for i in traps if i in used), "unlinked_traps": [i for i in traps if i not in used]}


def link(track: str, *, only: list[str] | None = None, workers: int = 6, provider: str = PROVIDER,
         model: str = MODEL, redo: bool = False, dry_run: bool = False, write: bool = True,
         log: Callable[[str], None] = print) -> dict:
    """Link the track's problems to propositions and (unless `write` is False) write the curriculum file. Returns
    the totals of `answers` together with `coverage` of the result. With `dry_run` nothing is asked or written:
    {"questions", "problems", "chars"}."""
    path = curriculum.path_for(track)
    doc = curriculum.read(path)
    con = db.connect()
    try:
        known = facts(con, track)
    finally:
        con.close()
    asked = questions(doc, known, set(only) if only else None)
    if dry_run:
        for q in asked:
            log(f"{q.name}: {len(q.roles)} problems, {len(q.prompt)} chars")
        return {"questions": len(asked), "problems": sum(len(q.roles) for q in asked),
                "chars": sum(len(q.prompt) + len(SYSTEM) for q in asked)}
    found, totals = answers(track, asked, workers=workers, provider=provider, model=model, redo=redo, log=log)
    doc = apply(doc, found)
    errs = curriculum.validate(doc)
    if errs:
        raise ValueError("the linked curriculum is not valid:\n  " + "\n  ".join(errs[:20]))
    if write:
        path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return {**totals, **coverage(doc), "written": str(path) if write else ""}
