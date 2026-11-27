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

Practice is topped up to PRACTICE_MAX from the block's most-asked unseen problems when the block has too few practice
problems, always holding COLD_KEEP of them back for unseen tests (the checkpoint draws only from those held back).

With `personal`, each block carries its mastery and each problem its status. A block is done on the path when it is
solid, or when every problem recommended for it is solved (a block can stay shaky after that because failures on
other problems were traced to it; such blocks are listed in `review` when they turn weak). `next` says where you are:
the first block on the path that is not done, and its first recommended problem not yet solved.
Reads only; the same database gives the same roadmap.
"""
from __future__ import annotations

import hashlib
import re
import sqlite3

from . import engine
from .db import one, rows

LEARN_MAX = 2              # learn problems recommended per block
PRACTICE_MAX = 3           # practice problems recommended per block
CHECKPOINT_SIZE = 5        # problems in a stage's blind checkpoint
COLD_KEEP = 2              # unseen (cold) problems always held back per block, when practice is topped up from them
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


def _problem(p: dict, status: dict[str, dict] | None) -> dict:
    out = {"slug": p["slug"], "num": p["num"], "title": p["title"], "diff": p["diff"], "premium": p["premium"],
           "asks": round(p["asks"], 6)}
    if "pool" in p:
        out["pool"] = p["pool"]
    if status is not None:
        latest = status.get(p["slug"])
        out["status"] = "unseen" if not latest else ("accepted" if latest["verdict"] == "accepted" else "failed")
    return out


def _by_value(problems: list[dict]) -> list[dict]:
    """Most asked first, then the owner's plan, then easier, then by number."""
    return sorted(problems, key=lambda p: (-p["asks"], -p["planned"],
                                           "EMH".index(p["diff"]) if p["diff"] in "EMH" else 1, p["num"]))


def _recommend(problems: list[dict]) -> dict[str, list[dict]]:
    """A block's recommended problems: up to LEARN_MAX learn problems and PRACTICE_MAX practice problems, practice
    topped up from the most-asked unseen problems while COLD_KEEP of those stay held back. Returns
    {"learn", "practice", "held"} (each problem with its "pool": learn, practice or unseen)."""
    learn = [dict(p, pool="learn") for p in _by_value([p for p in problems if p["tier"] == "learn"])[:LEARN_MAX]]
    practice = [dict(p, pool="practice") for p in _by_value([p for p in problems if p["tier"] == "practice"])]
    practice = practice[:PRACTICE_MAX]
    cold = _by_value([p for p in problems if p["tier"] == "cold"])
    spare = max(0, len(cold) - COLD_KEEP)
    extra = cold[:min(spare, PRACTICE_MAX - len(practice))]
    return {"learn": learn, "practice": practice + [dict(p, pool="unseen") for p in extra],
            "held": cold[len(extra):]}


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


def roadmap(con: sqlite3.Connection, track: str, goal: str | None = None, personal: bool = True) -> dict:
    """The /api/roadmap payload (docs/CONTRACT.md, section 10). `goal` is a milestone id; by default the next one
    not reached (or the last). Raises engine.NotFound for an unknown track or goal."""
    t = one(con, "SELECT id, name, goal, lang FROM track WHERE id = ?", (track,))
    if not t:
        raise engine.NotFound(f"No such track: {track}")
    ms = engine.milestones(con, track) if personal else rows(
        con, "SELECT id, name, description, bar, pos FROM milestone WHERE track = ? ORDER BY pos, id", (track,))
    blocks = rows(con, "SELECT id, code, name, short, chapter, definition, milestone, level, effort, weight, pos"
                       " FROM block WHERE track = ? ORDER BY level, pos", (track,))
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
    status = engine._latest_counted(con, track) if personal else None
    mastery = {r["block_id"]: dict(r) for r in con.execute(
        "SELECT m.block_id, m.state, m.p FROM mastery m JOIN block b ON b.id = m.block_id WHERE b.track = ?",
        (track,))} if personal else {}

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
                ms_ok = all(state(n) == "solid" for n in needs[b["id"]])
                solved_all = bool(learn + practice) and all(p["status"] == "accepted" for p in learn + practice)
                item.update(state=state(b["id"]), p=round(mastery.get(b["id"], {}).get("p", 0.5), 3),
                            open=ms_ok and state(b["id"]) != "solid",
                            done=state(b["id"]) == "solid" or solved_all)
            out_blocks.append(item)
        checkpoint = [_problem(p, status) for p in _checkpoint(ordered, held, m.get("pos", 0))]
        stage = {"milestone": {k: m.get(k) for k in ("id", "name", "description", "bar", "pos")},
                 "blocks": out_blocks, "checkpoint": checkpoint,
                 "minutes": sum(b["minutes"] for b in out_blocks) + sum(MINUTES.get(p["diff"], 30) for p in checkpoint)}
        if personal:
            stage["milestone"]["reached"] = bool(m.get("reached"))
            stage["solid"] = sum(b["state"] == "solid" for b in out_blocks)
        stage["total"] = len(out_blocks)
        stages.append(stage)

    path = [b for s in stages for b in s["blocks"]]
    nxt, review = None, []
    if personal:
        here = next((b for b in path if not b["done"]), None)
        if here:
            todo = [p for p in here["problems"]["learn"] + here["problems"]["practice"] if p["status"] != "accepted"]
            nxt = {"block_id": here["id"], "code": here["code"], "short": here["short"], "step": here["step"],
                   "slug": todo[0]["slug"] if todo else None, "pool": todo[0]["pool"] if todo else None,
                   "why": ("the first block on the path with a recommended problem not solved yet" if todo else
                           "the first block on the path not done yet; it has no problems: read its propositions")}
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
                       "done": sum(b["done"] for b in path)} if personal else {})},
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
             + t["id"] + " --md`. The app shows the same roadmap with your progress (Roadmap tab).", "",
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
