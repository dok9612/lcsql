"""Roadmaps: the recommended path through a track, from its most fundamental blocks up to a goal.

A track's milestones are its goals (m1 Fundamentals ... m4 Confident). The roadmap to a goal has one stage per
milestone up to and including it. A stage lists its blocks in the order to learn them and ends with a checkpoint:
unseen (cold) problems of the stage's blocks, listed without their blocks, so nothing names the technique; passing
them is the milestone's `bar`.

The order inside a stage goes from the most fundamental up: by depth first (a block's level is 0 when it needs
nothing, else one more than its deepest prerequisite, so every block comes after everything it needs), then chapter
by chapter, then in the curriculum's own order inside the chapter (which its authors set foundations first), then the
most asked. Needs never
point to a later milestone, so each stage starts from what the earlier stages hold. Each block recommends its learn
problems (first contact, plain cue) and its most-asked practice problems.

Cold problems are unseen tests: they are never listed under their block (a block with few practice problems simply
shows fewer), and never offered as the next step. The checkpoint draws from them, listed without their blocks.

With `personal`, each block carries its mastery, `done` and `state_why`, and each problem its status (the verdict of
its latest counted attempt) and its `grade` (the grade stored on that attempt, blocks/grades.py; '' when it has
none). A problem is solved when that grade is a solve (clean, self_fixed or hint), or, for an attempt not graded yet,
when it was accepted: an accept graded `fail` (written again from a solution) does not solve it.

Whether a block is done on the path is decided in one place, `_done` (solid, or its listed problems last solved on your own). `state_why` is one
plain sentence on why a block that has evidence is not solid ('' for unseen and solid blocks). `next` says where you
are: the first block on the path that is not done and has a problem to do (else the first not done), the problem to
do there (`_next_in`: its recommended problems not solved yet, then its other learn and practice problems not solved,
then one solved only with a hint, then the one solved longest ago, to solve again on your own; never a cold problem)
with its number, title and difficulty, and `why` (one plain sentence). `review` lists weak blocks before it.
`minutes_left` (on each stage and in the totals) is the rough time of what is not done yet: the reading and the
unsolved recommended problems of every block not done, and the unsolved problems of the checkpoint.
Reads only; the same database gives the same roadmap.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3

from . import engine, grades, mastery
from .db import one, rows

LEARN_MAX = 2              # learn problems recommended per block
PRACTICE_MAX = 3           # practice problems recommended per block
CHECKPOINT_SIZE = 5        # problems in a stage's blind checkpoint
RECENT_SOLVES = 3          # how many of a block's latest solves `state_why` looks at for hints
RECENT_TRIES = 5           # how many of a block's latest tries (evidence rows) `state_why` counts failures among
MINUTES = {"E": 15, "M": 30, "H": 45}   # rough solving time by difficulty, for the estimates
READING_MINUTES = 10       # reading a block's propositions
# Difficulties a checkpoint prefers, by the milestone's position (0 = the first milestone).
CHECKPOINT_DIFF = {0: ("E",), 1: ("E", "M"), 2: ("M",), 3: ("M", "H")}


def _first_sentence(text: str, limit: int = 240) -> str:
    """The text up to its first full stop followed by a new sentence (a colon or semicolon does not end it)."""
    s = re.split(r"(?<=[.!?])\s+(?=[A-Z(`])", (text or "").strip(), maxsplit=1)[0]
    return s if len(s) <= limit else s[:limit - 1].rstrip() + "…"


def _descendants(blocks: list[str], needs: dict[str, set[str]]) -> dict[str, int]:
    """How many blocks need each block, directly or not."""
    users: dict[str, set[str]] = {b: set() for b in blocks}
    for b, pre in needs.items():
        for a in pre:
            users.setdefault(a, set()).add(b)
    memo: dict[str, set[str]] = {}

    def below(b: str) -> set[str]:
        if b not in memo:
            memo[b] = set()
            acc: set[str] = set()
            for u in users.get(b, ()):
                acc |= {u} | below(u)
            memo[b] = acc
        return memo[b]

    return {b: len(below(b)) for b in blocks}


def _order(stage: list[dict], unlock: dict[str, float], chapter_pos: dict[str, int]) -> list[dict]:
    """The stage's blocks in learning order: by level, then chapter, then the curriculum's order in the chapter, then
    weight and how much builds on the block. A block's prerequisites have lower levels, so this order never puts a
    block before something it needs."""
    return sorted(stage, key=lambda b: (b["level"], chapter_pos.get(b["chapter"], 999), b["pos"], -b["weight"],
                                        -unlock[b["id"]], b["code"]))


def _latest(con: sqlite3.Connection, track: str) -> dict[str, dict]:
    """For each problem of the track with an attempt that counts: the latest such attempt,
    {slug: {verdict, grade, ts}}."""
    found = rows(con, "SELECT a.slug, a.verdict, a.grade, a.ts FROM attempt a WHERE a.track = ? AND a.counts = 1"
                      " AND a.id = (SELECT x.id FROM attempt x WHERE x.slug = a.slug AND x.counts = 1"
                      "  ORDER BY x.ts DESC, x.id DESC LIMIT 1)", (track,))
    return {r["slug"]: r for r in found}


def _solved(p: dict) -> bool:
    """A problem of a personal roadmap is solved: its latest counted attempt is graded as a solve, or, not graded
    yet, was accepted."""
    g = p.get("grade", "")
    return g in grades.SOLVED if g else p.get("status") == "accepted"


def _independent(p: dict) -> bool:
    """Whether a problem was last solved on your own (clean or self-fixed; an accept with no grade counts)."""
    g = p.get("grade") or ""
    return g in grades.INDEPENDENT if g else p.get("status") == "accepted"


def _done(b: dict) -> bool:
    """Whether a block is done: the one place this is decided, for the path, for what is open on the map and for a
    milestone being reached. It is solid, or every problem the path recommends for it (learn and practice) was last
    solved on your own. The second half lets the path move on from a block whose own work is finished while its
    standing is held down by failures on harder problems that were traced back to it: those are worked off further
    up the path, not by repeating its easy problems. Standing (unseen, weak, shaky, solid) stays a separate word."""
    if b.get("state") == "solid":
        return True
    mine = [p for kind in ("learn", "practice") for p in (b.get("problems") or {}).get(kind, [])]
    return bool(mine) and all(_independent(p) for p in mine)


def done_blocks(con: sqlite3.Connection, track: str) -> dict[str, bool]:
    """{block id: done} for every block of the track, by `_done`."""
    last = con.execute("SELECT id FROM milestone WHERE track = ? ORDER BY pos DESC, id DESC LIMIT 1", (track,)).fetchone()
    found = roadmap(con, track, goal=last[0] if last else None, _whole=True)
    return {b["id"]: bool(b.get("done")) for s in found["stages"] for b in s["blocks"]}


_CHECKPOINTS: dict[tuple[str, float], frozenset[str]] = {}


def checkpoint_slugs(con: sqlite3.Connection, track: str) -> frozenset[str]:
    """The problems the path keeps for its checkpoints, over every stage of the track. Whoever recommends or names
    problems (the climb, the side panel) leaves these alone until they have been tried: they are the unseen tests.
    Worked out once per load of the track's curriculum."""
    row = con.execute("SELECT loaded_at FROM track WHERE id = ?", (track,)).fetchone()
    if not row:
        return frozenset()
    key = (track, row[0])
    if key not in _CHECKPOINTS:
        last = con.execute("SELECT id FROM milestone WHERE track = ? ORDER BY pos DESC, id DESC LIMIT 1", (track,)).fetchone()
        found = roadmap(con, track, goal=last[0] if last else None, personal=False)
        for old in [k for k in _CHECKPOINTS if k[0] == track]:
            del _CHECKPOINTS[old]
        _CHECKPOINTS[key] = frozenset(p["slug"] for s in found["stages"] for p in s["checkpoint"])
    return _CHECKPOINTS[key]


def _state_why(state: str, evidence: list[dict], own: list[str]) -> str:
    """One plain sentence on why a block with evidence is not solid ('' when it is solid or unseen). `evidence`: its
    rows ({signal, reason, ts}; one row per try at a problem that uses it); `own`: the grades of the solves of its
    own problems, newest first. Failed tries are counted among its RECENT_TRIES newest rows, as the standing weighs
    the newest evidence most (mastery.DECAY)."""
    if state in ("solid", "unseen"):
        return ""
    latest = sorted(evidence, key=lambda e: -e.get("ts", 0))[:RECENT_TRIES]     # stable: rows without ts keep order
    fails = sum(1 for e in latest if e["signal"] < 0)
    proof = any(e["reason"] == mastery.PROOF_REASON for e in evidence)
    hinted = any(e["reason"] == "hinted_pass" for e in evidence)
    recent = own[:RECENT_SOLVES]
    hints = sum(1 for g in recent if g == "hint")
    tries = "your last try at its problems failed" if len(latest) == 1 else \
        f"{fails} of your last {len(latest)} tries at its problems failed"
    if state == "weak":
        return f"Weak: {tries}; solve one of its own problems on your own." if fails else \
            "Weak: older failed tries still outweigh your solves; solve one of its own problems on your own."
    if not proof and not hinted and not own:
        return "Shaky: it was credited through problems of other blocks; solve one of its own."
    if not proof:
        return "Shaky: your solves of its own problems needed a hint; solve one on your own."
    if hints >= 2:
        return f"Shaky: {hints} of your last {len(recent)} solves of its problems needed a hint."
    if fails:
        return f"Shaky: {tries}; solve one of its problems on your own."
    return "Shaky: not enough recent solves on your own yet; solve one of its problems again."


def _next_in(b: dict, plist: list[dict], status: dict[str, dict]) -> tuple[dict | None, str]:
    """The problem to do in block `b` (its recommended problems are in b["problems"]; `plist` holds all its primary
    problems) and why, as (problem, kind): its recommended problems not solved yet ("learn" | "practice" | "failed"),
    then its other learn and practice problems not solved ("other"), then one solved only with a hint ("hint"), then
    the one solved longest ago, to solve again on your own ("again"). Never a cold problem: (None, "") without one."""
    rec = b["problems"]["learn"] + b["problems"]["practice"]
    for p in rec:
        if not _solved(p):
            return p, ("failed" if p.get("grade") == "fail" or p.get("status") == "failed" else p["pool"])
    shown = {p["slug"] for p in rec}
    warm = [_problem(dict(p, pool=p["tier"]), status) for p in _by_value([p for p in plist if p["tier"] != "cold"])]
    other = [p for p in warm if p["slug"] not in shown and not _solved(p)]
    if other:
        return other[0], ("failed" if other[0]["status"] == "failed" else "other")
    hinted = [p for p in warm if p["grade"] == "hint"]
    if hinted:
        return hinted[0], "hint"
    if warm:
        return min(warm, key=lambda p: (status.get(p["slug"]) or {}).get("ts", 0)), "again"
    return None, ""


def _problem(p: dict, status: dict[str, dict] | None) -> dict:
    out = {"slug": p["slug"], "num": p["num"], "title": p["title"], "diff": p["diff"], "premium": p["premium"],
           "asks": round(p["asks"], 6)}
    if "pool" in p:
        out["pool"] = p["pool"]
    if status is not None:
        latest = status.get(p["slug"])
        out["status"] = "unseen" if not latest else ("accepted" if latest["verdict"] == "accepted" else "failed")
        out["grade"] = (latest or {}).get("grade") or ""
    return out


def _why(b: dict, kind: str) -> str:
    """One plain sentence: why the problem `_next_in` picked (of `kind`) in `b`, the block you are at, is next."""
    name = f"{b['code']} {b['short']}".strip()
    first = f"{name} is the first block on your path that is not done yet"
    return {
        "": f"{first}, and it has no problems to practise on: read its propositions.",
        "failed": f"{first}, and your last try at this problem did not solve it.",
        "learn": f"{first}, and this problem shows its idea plainly.",
        "practice": f"You have solved the problems that teach {name}; this one is for practice.",
        "other": f"{first}, and you have solved the problems listed for it: this is another of its own.",
        "hint": f"{first}: solve this one again, on your own this time.",
        "again": f"{first}: solving this one again on your own shows it has stuck.",
    }.get(kind, f"{first}.")


def _by_value(problems: list[dict]) -> list[dict]:
    """Most asked first, then the owner's plan, then easier, then by number."""
    return sorted(problems, key=lambda p: (-p["asks"], -p["planned"],
                                           "EMH".index(p["diff"]) if p["diff"] in "EMH" else 1, p["num"]))


def _recommend(problems: list[dict]) -> dict[str, list[dict]]:
    """A block's recommended problems: up to LEARN_MAX learn problems and PRACTICE_MAX practice problems, the most
    asked first. Its cold problems are held back, all of them: they are unseen tests, never listed under their block.
    Returns {"learn", "practice", "held"} (the recommended ones with their "pool": learn or practice)."""
    learn = [dict(p, pool="learn") for p in _by_value([p for p in problems if p["tier"] == "learn"])[:LEARN_MAX]]
    practice = [dict(p, pool="practice") for p in _by_value([p for p in problems if p["tier"] == "practice"])]
    return {"learn": learn, "practice": practice[:PRACTICE_MAX],
            "held": _by_value([p for p in problems if p["tier"] == "cold"])}


def _checkpoint(stage_blocks: list[dict], held: dict[str, list[dict]], pos: int) -> list[dict]:
    """Held-back unseen problems of the stage, at most one per block, preferring the milestone's difficulties and the
    most asked, listed in an order that does not follow the blocks (so the list does not name the techniques)."""
    prefer = CHECKPOINT_DIFF.get(min(pos, 3), ("M",))
    cand = []
    for b in stage_blocks:
        cold = sorted(held.get(b["id"], []), key=lambda p: (p["diff"] not in prefer, -p["asks"], -p["planned"],
                                                             p["num"]))
        if cold:
            cand.append((b, cold[0]))
    cand.sort(key=lambda bp: (bp[1]["diff"] not in prefer, -bp[1]["asks"], -bp[0]["weight"], bp[1]["num"]))
    chosen = [p for _, p in cand[:CHECKPOINT_SIZE]]
    return sorted(chosen, key=lambda p: hashlib.sha1(p["slug"].encode()).hexdigest())


def roadmap(con: sqlite3.Connection, track: str, goal: str | None = None, personal: bool = True,
            _whole: bool = False) -> dict:
    """The /api/roadmap payload (docs/CONTRACT.md, section 10). `goal` is a milestone id; by default the next one
    not reached (or the last). A milestone is reached when every block of it and of the earlier ones is done
    (`_done`), the same rule as on the map. Raises engine.NotFound for an unknown track or goal. `_whole` is for
    `done_blocks` only: the pass that finds which blocks are done cannot ask itself which milestones are reached."""
    t = one(con, "SELECT id, name, goal, lang FROM track WHERE id = ?", (track,))
    if not t:
        raise engine.NotFound(f"No such track: {track}")
    ms = engine.milestones(con, track) if personal else rows(
        con, "SELECT id, name, description, bar, pos FROM milestone WHERE track = ? ORDER BY pos, id", (track,))
    blocks = rows(con, "SELECT id, code, name, short, chapter, definition, milestone, level, effort, weight, pos"
                       " FROM block WHERE track = ? ORDER BY level, pos", (track,))
    if personal and ms and not _whole:
        done = done_blocks(con, track)
        reached = True
        for m in ms:
            mine = [b["id"] for b in blocks if b["milestone"] == m["id"]]
            m["done"] = sum(done.get(b, False) for b in mine)
            reached = reached and m["done"] == len(mine)
            m["reached"] = reached
    chapter_rows = rows(con, "SELECT id, name, pos FROM chapter WHERE track = ?", (track,))
    chapters = {r["id"]: r["name"] for r in chapter_rows}
    chapter_pos = {r["id"]: r["pos"] for r in chapter_rows}
    ids = [b["id"] for b in blocks]
    needs: dict[str, set[str]] = {b: set() for b in ids}
    for e in con.execute("SELECT e.src, e.dst FROM edge e JOIN block b ON b.id = e.dst"
                         " WHERE b.track = ? AND e.kind = 'needs'", (track,)):
        needs[e["dst"]].add(e["src"])
    counts = _descendants(ids, needs)
    top = max(counts.values(), default=0) or 1
    unlock = {b: counts[b] / top for b in ids}
    problems: dict[str, list[dict]] = {}
    for p in con.execute("SELECT bp.block_id, bp.tier, p.slug, p.num, p.title, p.diff, p.premium, p.asks, p.planned"
                         " FROM block_problem bp JOIN problem p ON p.slug = bp.slug JOIN block b ON b.id = bp.block_id"
                         " WHERE b.track = ? AND bp.role = 'primary'", (track,)):
        problems.setdefault(p["block_id"], []).append(dict(p))
    status = _latest(con, track) if personal else None
    mastery = {r["block_id"]: dict(r) for r in con.execute(
        "SELECT m.block_id, m.state, m.p FROM mastery m JOIN block b ON b.id = m.block_id WHERE b.track = ?",
        (track,))} if personal else {}
    evidence: dict[str, list[dict]] = {}
    own: dict[str, list[str]] = {}          # block id -> the grades of the solves of its own problems, newest first
    if personal:
        for e in con.execute("SELECT e.block_id, e.signal, e.reason, a.ts FROM evidence e JOIN block b"
                             " ON b.id = e.block_id JOIN attempt a ON a.id = e.attempt_id WHERE b.track = ?", (track,)):
            evidence.setdefault(e["block_id"], []).append(dict(e))
        for a in con.execute("SELECT block_id, grade, verdict FROM attempt WHERE track = ? AND counts = 1"
                             " AND block_id IS NOT NULL ORDER BY ts DESC, id DESC", (track,)):
            if _solved({"grade": a["grade"], "status": a["verdict"]}):
                own.setdefault(a["block_id"], []).append(a["grade"])

    order = [m["id"] for m in ms]
    if ms:
        if goal is None:
            goal = next((m["id"] for m in ms if not m.get("reached")), order[-1]) if personal else order[-1]
        if goal not in order:
            raise engine.NotFound(f"No such goal in {track}: {goal} (the goals are {', '.join(order)})")
        stages_ms = ms[:order.index(goal) + 1]
    else:
        goal, stages_ms = None, [{"id": "", "name": t["name"], "description": "", "bar": "", "pos": 0}]

    def state(b: str) -> str:
        return mastery.get(b, {}).get("state", "unseen")

    stages, step = [], 0
    finished: dict[str, bool] = {}                       # block id -> done, filled in path order (what a block needs comes first)
    for m in stages_ms:
        members = [b for b in blocks if not ms or b["milestone"] == m["id"]]
        ordered = _order(members, unlock, chapter_pos)
        out_blocks = []
        held: dict[str, list[dict]] = {}
        for b in ordered:
            step += 1
            plist = problems.get(b["id"], [])
            rec = _recommend(plist)
            held[b["id"]] = rec["held"]
            learn = [_problem(p, status) for p in rec["learn"]]
            practice = [_problem(p, status) for p in rec["practice"]]
            item = {"step": step, "id": b["id"], "code": b["code"], "short": b["short"], "name": b["name"],
                    "chapter": b["chapter"], "chapter_name": chapters.get(b["chapter"], ""), "level": b["level"],
                    "effort": b["effort"], "weight": round(b["weight"], 4),
                    "what": _first_sentence(b["definition"]),
                    "needs": sorted(n.split(":", 1)[1] for n in needs[b["id"]]),
                    "problems": {"learn": learn, "practice": practice,
                                 "total": len(plist), "cold_held_back": len(rec["held"])},
                    "minutes": READING_MINUTES + sum(MINUTES.get(p["diff"], 30) for p in learn + practice)}
            if personal:
                item.update(state=state(b["id"]), p=round(mastery.get(b["id"], {}).get("p", 0.5), 3),
                            state_why=_state_why(state(b["id"]), evidence.get(b["id"], []), own.get(b["id"], [])))
                item["done"] = finished[b["id"]] = _done(item)
                item["open"] = not item["done"] and all(finished.get(n, state(n) == "solid") for n in needs[b["id"]])
                item["_left"] = 0 if item["done"] else READING_MINUTES + sum(
                    MINUTES.get(p["diff"], 30) for p in learn + practice if not _solved(p))
                item["_plist"] = plist
            out_blocks.append(item)
        checkpoint = [_problem(p, status) for p in _checkpoint(ordered, held, m.get("pos", 0))]
        stage = {"milestone": {k: m.get(k) for k in ("id", "name", "description", "bar", "pos")},
                 "blocks": out_blocks, "checkpoint": checkpoint,
                 "minutes": sum(b["minutes"] for b in out_blocks) + sum(MINUTES.get(p["diff"], 30) for p in checkpoint)}
        if personal:
            stage["milestone"]["reached"] = bool(m.get("reached"))
            stage["solid"] = sum(b["state"] == "solid" for b in out_blocks)
            stage["minutes_left"] = sum(b.pop("_left") for b in out_blocks) + sum(
                MINUTES.get(p["diff"], 30) for p in checkpoint if not _solved(p))
        stage["total"] = len(out_blocks)
        stages.append(stage)

    path = [b for s in stages for b in s["blocks"]]
    nxt, review = None, []
    if personal:
        # where you are: the first block not done that has a problem to do (a block with none, only propositions or
        # only unseen tests, would hold the path still), else the first block not done
        picks = ((b, *_next_in(b, b.pop("_plist"), status)) for b in path if not b["done"])
        first = here = None
        for b, p, kind in picks:
            first = first or (b, p, kind)
            if p is not None:
                here = (b, p, kind)
                break
        for b in path:
            b.pop("_plist", None)
        here = here or first
        if here:
            b, p, kind = here
            nxt = {"block_id": b["id"], "code": b["code"], "short": b["short"], "step": b["step"],
                   "slug": p["slug"] if p else None, "pool": p["pool"] if p else None, "why": _why(b, kind),
                   **({k: p[k] for k in ("num", "title", "diff", "premium", "status", "grade")} if p else {})}
            here = b
        upto = here["step"] if here else len(path) + 1
        review = [b["code"] for b in path if b["step"] < upto and b["state"] == "weak"][:8]
    return {
        "track": {"id": t["id"], "name": t["name"], "goal": t["goal"], "lang": t["lang"]},
        "goal": goal, "goals": [{"id": m["id"], "name": m["name"], "bar": m.get("bar", ""),
                                 **({"reached": bool(m.get("reached"))} if personal else {})} for m in ms],
        "personal": personal, "stages": stages, "next": nxt, **({"review": review} if personal else {}),
        "totals": {"blocks": len(path), "problems": sum(len(b["problems"]["learn"]) + len(b["problems"]["practice"])
                                                        for b in path) + sum(len(s["checkpoint"]) for s in stages),
                   "minutes": sum(s["minutes"] for s in stages),
                   **({"solid": sum(b["state"] == "solid" for b in path),
                       "done": sum(b["done"] for b in path),
                       "minutes_left": sum(s["minutes_left"] for s in stages)} if personal else {})},
    }


# ───────────────────────── Markdown ─────────────────────────

def _link(p: dict) -> str:
    lock = " · premium" if p["premium"] else ""
    return f"[{p['num']}. {p['title']}](https://leetcode.com/problems/{p['slug']}/) ({p['diff']}{lock})"


def _hours(minutes: int) -> str:
    return f"{minutes / 60:.0f} h" if minutes >= 90 else f"{minutes} min"


def to_markdown(con: sqlite3.Connection, track: str) -> str:
    """The track's generic roadmap (no personal data) as Markdown: one table of goals, then every stage."""
    full = roadmap(con, track, goal=None, personal=False)
    goals = full["goals"]
    if goals:
        full = roadmap(con, track, goal=goals[-1]["id"], personal=False)
    t = full["track"]
    lines = [f"# {t['name']} roadmap", "",
             f"Goal of the track: {t['goal']}", "",
             "Generated from `curricula/" + t["id"] + "/curriculum.json` by `uv run python -m blocks roadmap "
             + t["id"] + " --md`. The app shows the same roadmap with your progress (its Path page).", "",
             "How to read it: each goal is a milestone. The path to a goal is every stage up to it, in order. Inside a "
             "stage, learn the blocks in the order given (each comes after everything it needs), and for each block "
             "solve its learn problems first, then its practice problems. A stage ends with a blind checkpoint: unseen "
             "problems from the stage, listed without their blocks, so nothing tells you the technique. Passing them "
             "as the milestone's bar describes is reaching the goal. Times are rough (Easy 15, Medium 30, Hard 45 "
             "minutes, plus reading).", ""]
    if goals:
        lines += ["| Goal | What reaching it means | Stages | Blocks | Problems | Rough time |",
                  "|---|---|---|---|---|---|"]
        cum_b = cum_p = cum_m = 0
        for i, s in enumerate(full["stages"], 1):
            cum_b += len(s["blocks"])
            cum_p += sum(len(b["problems"]["learn"]) + len(b["problems"]["practice"]) for b in s["blocks"])
            cum_p += len(s["checkpoint"])
            cum_m += s["minutes"]
            m = s["milestone"]
            lines.append(f"| **{m['id']} {m['name']}** | {m['bar']} | 1–{i} | {cum_b} | {cum_p} | {_hours(cum_m)} |")
        lines.append("")
    for i, s in enumerate(full["stages"], 1):
        m = s["milestone"]
        lines += [f"## Stage {i} · {m['id']} {m['name']}" if m["id"] else f"## {m['name']}", ""]
        if m.get("description"):
            lines += [m["description"], ""]
        if m.get("bar"):
            lines += [f"**Endpoint:** {m['bar']}", ""]
        lines += [f"{len(s['blocks'])} blocks, about {_hours(s['minutes'])}.", "",
                  "| Step | Block | What it is | Learn | Practice |", "|---|---|---|---|---|"]
        for b in s["blocks"]:
            learn = "<br>".join(_link(p) for p in b["problems"]["learn"]) or "–"
            practice = "<br>".join(_link(p) for p in b["problems"]["practice"]) or "–"
            needs = f"<br><sub>after {', '.join(b['needs'])}</sub>" if b["needs"] else ""
            what = b["what"].replace("|", "\\|")
            lines.append(f"| {b['step']} | **{b['code']}** {b['short']}{needs} | {what} | {learn} | {practice} |")
        lines.append("")
        if s["checkpoint"]:
            lines += ["**Checkpoint** (blind: solve these cold, without looking up which block they belong to):", ""]
            lines += [f"- {_link(p)}" for p in s["checkpoint"]]
            lines.append("")
    return "\n".join(lines).rstrip() + "\n"
