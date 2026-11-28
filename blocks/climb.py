"""The climb: how far you have come on each proposition, by what your solves have shown, and which problem to solve
next to climb further (data/work/briefs/climb-spec.md, section 3, as amended by the coordinator after
docs/MASTERY.md, "What I would change"). Reads only: computed from attempt rows (counts = 1, with their grade) and
problem_prop. No tables of its own; `now` is a parameter everywhere.

The unit is the proposition. Its record is the solves of the problems that turn on it (problem_prop), oldest first.
A solve is one sitting on one problem, as for the blocks' evidence (engine, spec section 2):
- counted failures that an accept fixed later in the same sitting (within grades.SITTING_S, after the problem's
  previous accept) are part of that accept;
- a failure followed by another one on the same problem within engine.FAILURE_WINDOW counts once;
- a second accept within SITTING_S of the problem's previous solve is the same sitting, not a second solve.
A row stored before grades were (grade '') reads as its imported record says, else as grades.derive would grade it.

A spaced solve is an independent solve (clean or self_fixed) at least RETAIN_GAP_DAYS after the solve before it in the
record, of any grade: the last time the proposition was practised. Two things show learning, and neither gates the
other: `kept` (a spaced solve exists; the same problem counts) and `carried` (independent solves of at least 2
different problems, at least one of them not plain). A problem is plain for a proposition when its primary block is
the proposition's block and its tier is learn.

Rungs (what has been shown, never taken back), with `top` the highest rung a proposition's problems allow (0 with no
problem; 4 when they cannot show carrying: fewer than 2, or none not plain; else 5):
  0 unseen    no solve in its record
  1 met       solves, but none on your own or with a hint
  2 guided    the best grade so far is hint
  3 solo      at least one independent solve
  4 firm      solo, and kept or carried
  5 mastered  kept and carried

Standing: mastery.estimate over one evidence row per solve. A pass gives + grades.credit(grade), times 1.0 when the
proposition is in the problem's primary block and OTHER_BLOCK otherwise; a fail gives FAIL split equally among the
propositions the problem turns on, or among those of the block its trace was confirmed on, or all of it to the
proposition the trace's AI answer named when that proposition's block was the one confirmed. Each independent solve
is one proof (reason mastery.PROOF_REASON); `solid` needs mastery.PROOF_COUNT of them in the record. Time does not
move the standing (mastery.estimate weighs the order of the solves); it acts through `due`.

Flags (current concerns; they never move the rung):
- `slipped`: rung >= 3, and a fail or a hint in the record has not been cleared yet. Only an independent solve clears
  it, and only one that is not a same-day redo: of another problem, or at least SLIP_GAP_DAYS after every fail or
  hint on its own problem since the last clear.
- `due`: rung >= 3 and now is past `due_at` = the newest independent solve + the review interval: REVIEW_FIRST_DAYS,
  doubled for each spaced solve in the record, at most REVIEW_MAX_DAYS.
Every word the screens show about the climb (rung names and tests, flag words, the `why` of a next step) is defined
here.
"""
from __future__ import annotations

import datetime as dt
import math
import sqlite3
import time
from dataclasses import dataclass, field

from . import engine, grades, mastery
from .db import jload, one, rows

DAY = 86400.0
RETAIN_GAP_DAYS = 7       # an independent solve this long after the solve before it is spaced: it shows it held
SLIP_GAP_DAYS = 1         # a redo of the problem that slipped clears the slip only this long after it
REVIEW_FIRST_DAYS = 14    # the first review interval after an independent solve ...
REVIEW_MAX_DAYS = 180     # ... doubled for each spaced solve in the record, up to this
OTHER_BLOCK = 0.5         # share of a pass's signal for a proposition outside the problem's primary block
FAIL = -1.0               # total signal of one failed solve, split among the propositions to blame
PROOF = mastery.PROOF_REASON   # evidence reason of an independent solve: the proof `solid` needs
HINTED = "hinted_pass"
SOLVES_SHOWN = 12         # block_view: newest solves listed per proposition
RECENT = 40               # journey: newest solves listed
AGAIN = 25                # journey: rows in `again`, at most ...
AGAIN_SLIPPED = 10        # ... of them slipped,
AGAIN_DUE = 8             # ... and due; climb steps fill the rest
WEEKS = 12                # journey: weeks counted, the current one last
TIER_RANK = {"learn": 0, "practice": 1, "cold": 2}


def _days(n: int) -> str:
    return "a day" if n == 1 else f"{n} days"


RUNGS = (
    {"id": 0, "key": "unseen", "name": "Unseen", "test": "No problem on it tried yet."},
    {"id": 1, "key": "met", "name": "Met", "test": "Tried, but not solved yet, not even with a hint."},
    {"id": 2, "key": "guided", "name": "Guided", "test": "Solved with a hint."},
    {"id": 3, "key": "solo", "name": "Solo", "test": "Solved on your own: clean, or a mistake you fixed yourself."},
    {"id": 4, "key": "firm", "name": "Firm",
     "test": f"Solo, and shown once more: solved on your own {RETAIN_GAP_DAYS} days or more after you last worked "
             "on it, or on a second problem with a less plain cue."},
    {"id": 5, "key": "mastered", "name": "Mastered",
     "test": f"Both: it held after {RETAIN_GAP_DAYS} days or more, and it carried over to another problem."},
)
FLAGS = (
    {"id": "slipped", "name": "Slipped",
     "explain": "A try on it needed a hint or did not work. A solve on your own clears it: another problem, or the "
                f"same one {_days(SLIP_GAP_DAYS)} or more later."},
    {"id": "due", "name": "Due",
     "explain": f"Its review date has passed. The first review comes {REVIEW_FIRST_DAYS} days after you solve it on "
                f"your own. Each solve after a break of {RETAIN_GAP_DAYS} days or more doubles the wait, up to "
                f"{REVIEW_MAX_DAYS} days."},
    {"id": "climb", "name": "Next step", "explain": "The problem that takes it up a rung."},
)
WHY = {
    "slipped": "Solve it again on your own. The last try needed a hint or did not work.",
    "slipped_other": "Solve another problem on it on your own. Redoing the one you just missed, the same day, "
                     "shows less.",
    "slipped_later": f"Solve it again on your own, {_days(SLIP_GAP_DAYS)} or more after the last try. Redoing it the "
                     "same day shows less.",
    "first": "Your first problem on it. Solving it on your own shows you can use it.",
    "solo": "Solve one with no hint. That shows you can use it on your own.",
    "carry": "A different problem, with the cue less plain: shows it carries over.",
    "carry_plain": "A second, different problem: shows it carries over to another problem.",
    "keep": f"It has been {RETAIN_GAP_DAYS} days or more since you last worked on it. Solving it again now shows it "
            "held.",
    "due": "Still there? Solve it again. Its review date has passed.",
    "block": "The next problem of this block that you have not solved yet.",
}
LADDER_HOW = ("kept", "carried")     # rung 4's `how`: which of the two earned it


def label(prop_id: str) -> str:
    """The short name of a proposition inside its block: 'sql:S2.1/p7' -> 'p7'."""
    return prop_id.rsplit("/", 1)[-1]


# ───────────────────────── reading the rows ─────────────────────────

@dataclass
class _Data:
    """What the climb reads for one track, or for the propositions of one block (and the problems they turn on)."""
    track: str
    blocks: dict[str, dict]                       # block id -> {"code", "milestone", "level", "pos"}
    props: list[dict]                             # {"id", "block_id", "pos"}, in map order
    prop_block: dict[str, str] = field(default_factory=dict)   # every proposition a loaded problem turns on
    links: dict[str, list[str]] = field(default_factory=dict)  # proposition -> the problems that turn on it
    turns: dict[str, list[str]] = field(default_factory=dict)  # problem -> every proposition it turns on
    home: dict[str, dict] = field(default_factory=dict)        # problem -> {"block_id", "code", "tier", "pos"}
    own: dict[str, list[str]] = field(default_factory=dict)    # block -> its primary problems, learn first
    solves: list[dict] = field(default_factory=list)           # oldest first, one per sitting
    last_try: dict[str, float] = field(default_factory=dict)   # problem -> its latest attempt of any kind
    confirmed: dict[int, tuple[str, str]] = field(default_factory=dict)  # attempt -> (confirmed block, AI's prop)
    kept: frozenset = frozenset()                 # the problems the path keeps for its checkpoints (roadmap.checkpoint_slugs)


def _load(con: sqlite3.Connection, track: str, block_id: str | None = None) -> _Data:
    """Six queries. With `block_id`, only that block's propositions and the problems that bear on them."""
    args = {"track": track, "block": block_id}
    if block_id is None:
        props_where, links_where, home_where, attempt_where = "b.track = :track", "b.track = :track", "", ""
    else:
        slugs = "SELECT slug FROM problem_prop WHERE prop_id IN (SELECT id FROM prop WHERE block_id = :block)"
        props_where = "p.block_id = :block"
        links_where = f"pp.slug IN ({slugs})"
        home_where = f" AND (bp.slug IN ({slugs}) OR bp.block_id = :block)"
        attempt_where = (f" AND (slug IN ({slugs}) OR slug IN"
                         " (SELECT slug FROM block_problem WHERE block_id = :block AND role = 'primary'))")
    blocks = {r["id"]: dict(r) for r in con.execute(
        "SELECT id, code, milestone, level, pos FROM block WHERE track = :track", args)}
    d = _Data(track=track, blocks=blocks, props=rows(
        con, "SELECT p.id, p.block_id, p.pos FROM prop p JOIN block b ON b.id = p.block_id"
             f" WHERE {props_where} ORDER BY b.level, b.pos, p.pos, p.id", args))
    from . import roadmap                                  # imported here: roadmap is heavier and reads the same tables
    d.kept = roadmap.checkpoint_slugs(con, track)
    for p in d.props:
        d.prop_block[p["id"]] = p["block_id"]
        d.links[p["id"]] = []
    for r in con.execute("SELECT pp.slug, pp.prop_id, p.block_id FROM problem_prop pp JOIN prop p ON p.id = pp.prop_id"
                         f" JOIN block b ON b.id = p.block_id WHERE {links_where} ORDER BY pp.slug, pp.pos", args):
        d.prop_block[r["prop_id"]] = r["block_id"]
        d.turns.setdefault(r["slug"], []).append(r["prop_id"])
        if r["prop_id"] in d.links:
            d.links[r["prop_id"]].append(r["slug"])
    for r in con.execute("SELECT bp.slug, bp.block_id, bp.tier, bp.pos FROM block_problem bp JOIN block b"
                         f" ON b.id = bp.block_id WHERE b.track = :track AND bp.role = 'primary'{home_where}"
                         " ORDER BY bp.block_id, bp.slug", args):
        if r["slug"] not in d.home:                       # one primary block per problem (engine: the first by id)
            d.home[r["slug"]] = {"block_id": r["block_id"], "code": blocks[r["block_id"]]["code"],
                                 "tier": r["tier"], "pos": r["pos"]}
            d.own.setdefault(r["block_id"], []).append(r["slug"])
    for mine in d.own.values():
        mine.sort(key=lambda s: (TIER_RANK.get(d.home[s]["tier"], 3), d.home[s]["pos"], s))
    attempts = rows(con, "SELECT id, ts, slug, origin, verdict, counts, grade, miss, help, graded, minutes,"
                         " CASE WHEN grade = '' AND origin = 'legacy' THEN detail ELSE '' END AS detail"
                         f" FROM attempt WHERE track = :track{attempt_where} ORDER BY ts, id", args)
    for a in attempts:
        d.last_try[a["slug"]] = a["ts"]
    d.solves = _solves(attempts)
    for r in con.execute("SELECT t.attempt_id, t.confirmed, t.ai FROM trace t JOIN attempt a ON a.id = t.attempt_id"
                         " WHERE a.track = :track AND t.confirmed != '' ORDER BY t.id", args):
        ai = jload(r["ai"], None)
        named = (ai.get("prop_id") or "") if isinstance(ai, dict) else ""
        d.confirmed[r["attempt_id"]] = (r["confirmed"], named)
    return d


def _grade(a: dict, wrong_before: int) -> tuple[str, str, int]:
    """(grade, miss, graded) of a counted attempt: as stored; for a row stored before grades were (grade ''), the
    imported record's when it says (graded), else grades.derive's (spec section 4, last paragraph)."""
    if a["grade"] in grades.GRADES:
        return a["grade"], a["miss"], a["graded"]
    if a["origin"] == "legacy":
        grade, miss = grades.from_legacy(jload(a["detail"], {}))
        if grade:
            return grade, "" if grade == "clean" else miss, 1
    grade = grades.derive(a["verdict"], a["help"], wrong_before)
    return grade, "" if grade == "clean" else a["miss"], 0


def _solves(attempts: list[dict]) -> list[dict]:
    """The solves among attempts (oldest first): every counted attempt, less the ones that belong to another solve's
    sitting. An accept (or a solve not graded `fail`) takes in the failures since the problem's previous accept and
    within SITTING_S before it, and is itself part of the previous solve's sitting when it comes within SITTING_S of
    that solve's accept; a failure takes in the failures within FAILURE_WINDOW before it."""
    out: list[dict] = []
    open_fails: dict[str, list[dict]] = {}       # problem -> its failed solves since its last accept
    wrong: dict[str, list[float]] = {}           # problem -> ts of its wrong submissions since its last accept
    last_accept: dict[str, float] = {}           # problem -> ts of the accept that is its latest sitting's solve
    for a in attempts:
        if not a["counts"]:
            continue
        slug, ts, passed = a["slug"], a["ts"], a["verdict"] == "accepted"
        before = sum(1 for t in wrong.get(slug, ()) if t >= ts - grades.SITTING_S) if passed else 0
        grade, miss, graded = _grade(a, before)
        s = {"id": a["id"], "ts": ts, "slug": slug, "grade": grade, "miss": miss, "graded": graded,
             "minutes": a["minutes"], "gone": False}
        window = engine.FAILURE_WINDOW if grade == "fail" else grades.SITTING_S
        for f in open_fails.get(slug, ()):
            if f["ts"] >= ts - window:
                f["gone"] = True
        if passed or grade != "fail":
            open_fails[slug], wrong[slug] = [], []
            if slug in last_accept and ts - last_accept[slug] <= grades.SITTING_S:
                s["gone"] = True                 # a second accept in the same sitting
            else:
                last_accept[slug] = ts
        else:
            open_fails[slug] = [f for f in open_fails.get(slug, ()) if not f["gone"]] + [s]
            if a["origin"] not in engine.RUN_ORIGINS:
                wrong.setdefault(slug, []).append(ts)
        out.append(s)
    return [s for s in out if not s.pop("gone")]


# ───────────────────────── one proposition ─────────────────────────

def _fail_shares(d: _Data, s: dict) -> tuple[dict[str, float], str]:
    """How a failed solve's FAIL is split among the propositions its problem turns on, and the evidence reason."""
    turns = d.turns.get(s["slug"], [])
    block, named = d.confirmed.get(s["id"], ("", ""))
    if not block:
        return {q: FAIL / len(turns) for q in turns}, "suspect"
    if named in turns and d.prop_block.get(named) == block:
        return {named: FAIL}, "confirmed"
    blamed = [q for q in turns if d.prop_block.get(q) == block]
    return {q: FAIL / len(blamed) for q in blamed}, "confirmed"


def _candidates(d: _Data, q: str, record: list[dict]) -> list[dict]:
    """The problems that turn on q, with what the choice of a next step looks at."""
    block = d.prop_block[q]
    alone = {s["slug"] for s in record if grades.independent(s["grade"])}
    last_solve = {s["slug"]: s["ts"] for s in record}
    out = []
    for slug in d.links[q]:
        h = d.home.get(slug) or {"block_id": None, "tier": "", "pos": 0}
        own = h["block_id"] == block
        out.append({"slug": slug, "fresh": slug not in d.last_try, "last_try": d.last_try.get(slug, 0.0),
                    "last_solve": last_solve.get(slug, 0.0), "own": own, "tier": TIER_RANK.get(h["tier"], 3),
                    "plain": own and h["tier"] == "learn", "pos": h["pos"], "alone": slug in alone,
                    # an unseen test of a checkpoint: it counts as one of the proposition's problems, but it is
                    # not offered as a next step and so not named, until it has been tried
                    "held": slug in d.kept and slug not in d.last_try})
    return out


def _pick(cands: list[dict], plain_first: bool) -> dict | None:
    """The first of a choice toward solo, or out of a slip: fresh first; plain first when `plain_first`; tier learn,
    practice, cold; own block first; the least recently attempted."""
    return min(cands, key=lambda c: (not c["fresh"], plain_first and not c["plain"], c["tier"], not c["own"],
                                     c["last_try"], c["pos"], c["slug"]), default=None)


def _pick_carry(cands: list[dict]) -> dict | None:
    """The first of a choice toward carrying: not plain first, fresh first, then as _pick."""
    return min(cands, key=lambda c: (c["plain"], not c["fresh"], c["tier"], not c["own"], c["last_try"], c["pos"],
                                     c["slug"]), default=None)


def _least_recent(cands: list[dict]) -> dict | None:
    """Fresh first (learn, own block first), else the least recently solved."""
    return min(cands, key=lambda c: (not c["fresh"], c["last_solve"], c["tier"], not c["own"], c["pos"], c["slug"]),
               default=None)


def _top(cands: list[dict]) -> int:
    """The highest rung the problems allow: 0 with none, 5 when they can show carrying (two or more, one of them not
    plain), else 4."""
    if not cands:
        return 0
    return 5 if len(cands) >= 2 and any(not c["plain"] for c in cands) else 4


def _replay(record: list[dict], cands: list[dict]) -> dict:
    """Replay the record: {"rung", "by" (rung -> the solve that earned it), "how" (what earned rung 4), "kept",
    "carried", "spaced" (how many spaced solves), "newest_alone" (ts of the newest independent solve, 0 when none),
    "slips" ([(problem, ts)] of the fails and hints not cleared yet, oldest first)}."""
    plain = {c["slug"]: c["plain"] for c in cands}
    alone: dict[str, bool] = {}                  # problem solved independently -> is it plain
    hinted = carried = False
    spaced, newest_alone, prev = 0, 0.0, None
    slips: list[tuple[str, float]] = []
    rung, by, how = 0, {}, None
    for s in record:
        if grades.independent(s["grade"]):
            if prev is not None and s["ts"] >= prev + RETAIN_GAP_DAYS * DAY:
                spaced += 1
            alone[s["slug"]] = plain.get(s["slug"], False)
            newest_alone = s["ts"]
            if not any(slug == s["slug"] and s["ts"] < ts + SLIP_GAP_DAYS * DAY for slug, ts in slips):
                slips = []                       # not a same-day redo of what slipped: cleared
        else:
            slips.append((s["slug"], s["ts"]))
        prev = s["ts"]
        hinted = hinted or s["grade"] == "hint"
        carried = carried or (len(alone) >= 2 and not all(alone.values()))
        kept = spaced > 0
        at = 5 if kept and carried else 4 if kept or carried else 3 if alone else 2 if hinted else 1
        if rung < 4 <= at:
            how = "carried" if carried else "kept"
        for k in range(rung + 1, at + 1):
            by[k] = s
        rung = max(rung, at)
    return {"rung": rung, "by": by, "how": how, "kept": spaced > 0, "carried": carried, "spaced": spaced,
            "newest_alone": newest_alone, "slips": slips}


def _due_at(st: dict) -> float:
    """When a proposition at rung 3 or more falls due: its newest independent solve + the review interval."""
    if st["rung"] < 3:
        return 0.0
    return st["newest_alone"] + min(REVIEW_MAX_DAYS, REVIEW_FIRST_DAYS * 2 ** st["spaced"]) * DAY


def _next(c: dict, st: dict, top: int, record: list[dict], cands: list[dict], now: float) -> None:
    """Set c["next"], c["wait_until"] and c["_kind"] ('slipped' | 'due' | 'climb': the branch that chose it)."""
    def step(pick: dict | None, why: str, target: int, kind: str = "climb") -> None:
        if pick:
            c["next"] = {"slug": pick["slug"], "why": WHY[why], "rung": target, "fresh": pick["fresh"]}
            c["_kind"] = kind

    def keep(target: int) -> None:               # after the gap since the newest solve, solve one again
        ready = record[-1]["ts"] + RETAIN_GAP_DAYS * DAY
        if now < ready:
            c["wait_until"] = ready
        else:
            step(_least_recent(cands), "keep", target)

    def carry(target: int) -> None:              # a different problem whose solve on your own would show carrying
        others = [x for x in cands if not x["alone"]]
        if not any(x["alone"] and not x["plain"] for x in cands):
            others = [x for x in others if not x["plain"]]
        pick = _pick_carry(others)
        step(pick, "carry_plain" if pick and pick["plain"] else "carry", target)

    rung, flags = st["rung"], c["flags"]
    c["next"], c["wait_until"], c["_kind"] = None, 0.0, ""
    if "slipped" in flags:
        slug = st["slips"][-1][0]
        blocked = {x for x, ts in st["slips"] if now < ts + SLIP_GAP_DAYS * DAY}
        if slug not in blocked:
            step(next(x for x in cands if x["slug"] == slug), "slipped", rung, "slipped")
        elif pick := _pick([x for x in cands if x["slug"] not in blocked], False):
            step(pick, "slipped_other", rung, "slipped")
        else:
            step(next(x for x in cands if x["slug"] == slug), "slipped_later", rung, "slipped")
    elif rung <= 2:
        step(_pick([x for x in cands if not x["alone"]], True), "first" if rung == 0 else "solo", 3)
    elif rung == 3 and top == 5:
        carry(4)
    elif rung == 3:
        keep(4)
    elif rung == 4 and not st["carried"] and top == 5:
        carry(5)
    elif rung == 4 and not st["kept"]:
        keep(5)
    elif "due" in flags:                         # mastered, or firm at its top
        step(_least_recent(cands), "due", rung, "due")


def _prop(d: _Data, q: str, record: list[dict], shares: dict[int, tuple[dict[str, float], str]], now: float) -> dict:
    """The climb of one proposition: its payload fields, plus `_by`, `_how`, `_record`, `_slip` and `_kind` for the
    other views."""
    cands = _candidates(d, q, record)
    block = d.prop_block[q]
    evidence = []
    for s in record:
        if s["grade"] == "fail":
            split, reason = shares[s["id"]]
            evidence.append((round(split.get(q, 0.0), 4), reason, s["ts"]))
        else:
            share = 1.0 if (d.home.get(s["slug"]) or {}).get("block_id") == block else OTHER_BLOCK
            evidence.append((round(grades.credit(s["grade"]) * share, 4),
                             PROOF if grades.independent(s["grade"]) else HINTED, s["ts"]))
    standing = mastery.estimate(evidence, now)
    st = _replay(record, cands)
    due_at = _due_at(st)
    flags = []
    if st["rung"] >= 3 and st["slips"]:
        flags.append("slipped")
    if due_at and now > due_at:
        flags.append("due")
    c = {"rung": st["rung"], "top": _top(cands), "state": standing["state"], "p": standing["p"], "kept": st["kept"],
         "carried": st["carried"], "flags": flags, "n_problems": len(cands), "n_solo": sum(x["alone"] for x in cands)}
    _next(c, st, c["top"], record, [x for x in cands if not x["held"]], now)
    return c | {"due_at": due_at, "_by": st["by"], "_how": st["how"], "_record": record,
                "_slip": st["slips"][-1][1] if st["slips"] else 0.0}


def _props(d: _Data, now: float) -> dict[str, dict]:
    """The climb of every proposition loaded, by id, in map order."""
    records: dict[str, list[dict]] = {p["id"]: [] for p in d.props}
    shares: dict[int, tuple[dict[str, float], str]] = {}
    for s in d.solves:
        mine = [q for q in d.turns.get(s["slug"], ()) if q in records]
        if not mine:
            continue
        if s["grade"] == "fail":
            shares[s["id"]] = _fail_shares(d, s)
        for q in mine:
            records[q].append(s)
    return {p["id"]: _prop(d, p["id"], records[p["id"]], shares, now) for p in d.props}


def _public(c: dict) -> dict:
    return {k: v for k, v in c.items() if not k.startswith("_")}


# ───────────────────────── blocks, milestones, track ─────────────────────────

def _block(d: _Data, block_id: str, props: list[dict], climbs: dict[str, dict], solved: set[str]) -> dict:
    """{"dist", "testable", "rung", "floor", "next"} of one block from the climbs of its propositions (`props`).
    `rung` is the highest rung that at least half of its testable propositions have reached, `floor` the lowest;
    both None when none is testable. `next` is a slipped proposition's re-solve first, then the step of the weakest
    (lowest rung, then position); when no testable proposition has one, the block's own first unsolved problem."""
    mine = [(p, climbs[p["id"]]) for p in props if climbs[p["id"]]["top"] > 0]
    dist = [0] * len(RUNGS)
    for _, c in mine:
        dist[c["rung"]] += 1
    reached = sorted((c["rung"] for _, c in mine), reverse=True)
    moving = [("slipped" not in c["flags"], c["rung"], p["pos"], p["id"]) for p, c in mine if c["next"]]
    step = None
    if moving:
        q = min(moving)[3]
        step = climbs[q]["next"] | {"prop": q}
    else:
        slug = next((s for s in d.own.get(block_id, ()) if s not in solved
                     and not (s in d.kept and s not in d.last_try)), None)
        if slug:
            step = {"slug": slug, "why": WHY["block"], "rung": None, "fresh": slug not in d.last_try, "prop": None}
    return {"dist": dist, "testable": len(mine), "rung": reached[math.ceil(len(reached) / 2) - 1] if reached else None,
            "floor": reached[-1] if reached else None, "next": step}


def _empty() -> dict:
    return {"dist": [0] * len(RUNGS), "testable": 0}


def _add(into: dict, entry: dict) -> None:
    into["dist"] = [a + b for a, b in zip(into["dist"], entry["dist"])]
    into["testable"] += entry["testable"]


def _solved(d: _Data) -> set[str]:
    """Problems with a solve that is not a fail."""
    return {s["slug"] for s in d.solves if s["grade"] != "fail"}


def _check_track(con: sqlite3.Connection, track: str) -> None:
    if not one(con, "SELECT id FROM track WHERE id = ?", (track,)):
        raise engine.NotFound(f"No such track: {track}")


def _milestones(con: sqlite3.Connection, track: str) -> list[dict]:
    return rows(con, "SELECT id, name FROM milestone WHERE track = ? ORDER BY pos, id", (track,))


def _view(con: sqlite3.Connection, track: str, now: float) -> tuple[_Data, dict, dict, dict, dict]:
    """(data, climbs, blocks, milestones, totals) of a whole track."""
    d = _load(con, track)
    climbs = _props(d, now)
    solved = _solved(d)
    by_block: dict[str, list[dict]] = {}
    for p in d.props:
        by_block.setdefault(p["block_id"], []).append(p)
    blocks = {b: _block(d, b, by_block.get(b, []), climbs, solved)
              for b in sorted(d.blocks, key=lambda b: (d.blocks[b]["level"], d.blocks[b]["pos"]))}
    milestones = {m["id"]: _empty() for m in _milestones(con, track)}
    totals = _empty()
    for b, entry in blocks.items():
        _add(totals, entry)
        if d.blocks[b]["milestone"] in milestones:
            _add(milestones[d.blocks[b]["milestone"]], entry)
    return d, climbs, blocks, milestones, totals


def track_view(con: sqlite3.Connection, track: str, now: float | None = None) -> dict:
    """The /api/climb payload: {"track", "rungs": [{"id", "key", "name", "test"}], "flags": [{"id", "name",
    "explain"}], "props": {id: {"rung", "top", "state", "p", "kept", "carried", "flags", "n_problems", "n_solo",
    "next", "wait_until", "due_at"}}, "blocks": {id: {"dist", "testable", "rung", "floor", "next"}},
    "milestones": {id: {"dist", "testable"}}, "totals": {"dist", "testable"}}. A proposition's `next` is {"slug",
    "why", "rung" (the rung it aims at), "fresh"} or None; `wait_until` is when the next step opens when it waits
    for the gap (else 0); `due_at` is when it falls due for review (0 below rung 3). A block's `next` adds "prop",
    which is None (with "rung" None) when it is the block's own first unsolved problem. Every proposition and block
    of the track is listed. Raises engine.NotFound for an unknown track."""
    _check_track(con, track)
    now = time.time() if now is None else now
    _, climbs, blocks, milestones, totals = _view(con, track, now)
    return {"track": track, "rungs": [dict(r) for r in RUNGS], "flags": [dict(f) for f in FLAGS],
            "props": {q: _public(c) for q, c in climbs.items()}, "blocks": blocks, "milestones": milestones,
            "totals": totals}


def _problems(con: sqlite3.Connection, slugs) -> dict[str, dict]:
    """{slug: {"num", "title", "diff"}} for these problems (a labelled problem not fetched yet gets a title)."""
    slugs = sorted(set(slugs))
    found = {r["slug"]: r for r in rows(con, "SELECT slug, num, title, diff FROM problem WHERE slug IN"
                                             f" ({','.join('?' * len(slugs))})", tuple(slugs))} if slugs else {}
    return {s: {k: found[s][k] for k in ("num", "title", "diff")} if s in found
            else {"num": 0, "title": engine._title(s), "diff": ""} for s in slugs}


def block_view(con: sqlite3.Connection, block_id: str, now: float | None = None) -> dict:
    """What /api/block/{id} gains: {"climb": the block's entry as in track_view, "props": {id: the proposition's
    entry as in track_view plus "ladder": [{"rung", "key", "name", "test", "reached", "by": {"slug", "num", "title",
    "ts", "grade"} | None}] (rungs 1 to 5; `by` is the solve that earned the rung, for rung 5 the one that completed
    the pair; rung 4's entry also has "how": "kept" | "carried" | None, what earned it, "carried" when one solve
    showed both) and "solves": [{"slug", "num", "title", "ts", "grade", "miss", "home", "tier", "role"}] (its record,
    newest first, at most SOLVES_SHOWN; `home` is the code of the problem's primary block, `role` this block's role
    in the problem)}}. Every proposition of the block is listed. Raises engine.NotFound for an unknown block."""
    b = one(con, "SELECT track FROM block WHERE id = ?", (block_id,))
    if not b:
        raise engine.NotFound(f"No such block: {block_id}")
    now = time.time() if now is None else now
    d = _load(con, b["track"], block_id)
    climbs = _props(d, now)
    entry = _block(d, block_id, d.props, climbs, _solved(d))
    shown = {s["slug"] for c in climbs.values() for s in c["_record"][-SOLVES_SHOWN:]}
    shown |= {s["slug"] for c in climbs.values() for s in c["_by"].values()}
    info = _problems(con, shown)

    def ref(s: dict) -> dict:
        return {"slug": s["slug"], "num": info[s["slug"]]["num"], "title": info[s["slug"]]["title"], "ts": s["ts"],
                "grade": s["grade"]}

    out = {}
    for q, c in climbs.items():
        ladder = []
        for r in RUNGS[1:]:
            rung = {"rung": r["id"], "key": r["key"], "name": r["name"], "test": r["test"],
                    "reached": c["rung"] >= r["id"], "by": ref(c["_by"][r["id"]]) if r["id"] in c["_by"] else None}
            ladder.append(rung | {"how": c["_how"]} if r["id"] == 4 else rung)
        solves = []
        for s in reversed(c["_record"][-SOLVES_SHOWN:]):
            h = d.home.get(s["slug"]) or {"block_id": None, "code": "", "tier": ""}
            solves.append(ref(s) | {"miss": s["miss"], "home": h["code"], "tier": h["tier"],
                                    "role": "primary" if h["block_id"] == block_id else "requires"})
        out[q] = _public(c) | {"ladder": ladder, "solves": solves}
    return {"climb": entry, "props": out}


# ───────────────────────── the journey ─────────────────────────

def _monday(ts: float) -> dt.date:
    """The Monday of the local week of ts (attempt.day is a local date too)."""
    day = dt.date.fromtimestamp(ts)
    return day - dt.timedelta(days=day.weekday())


def _iso(monday: dt.date) -> str:
    year, week, _ = monday.isocalendar()
    return f"{year}-W{week:02d}"


def _again(d: _Data, climbs: dict[str, dict], now: float) -> list[dict]:
    """What to solve again or next for the climb, one row per problem: at most AGAIN_SLIPPED slipped propositions (the
    latest slip first), then at most AGAIN_DUE due ones (the longest overdue first; their `why` is their own step's:
    every step above solo is a solve on your own, which re-tests them), then the next steps of the
    propositions you have started (rung 1 to 4; the lowest rung first, then the most recently worked on), AGAIN rows
    in all. Unseen propositions are left to the roadmap. `since_days`: days since the slip, since the newest
    independent solve (due), or since the newest solve (climb)."""
    def days(ts: float) -> int:
        return max(0, int((now - ts) // DAY))

    groups: dict[str, list[tuple]] = {"slipped": [], "due": [], "climb": []}
    for p in d.props:
        c = climbs[p["id"]]
        if not c["next"] or c["rung"] == 0:
            continue
        b = d.blocks[p["block_id"]]
        place = (b["level"], b["pos"], p["pos"], p["id"])
        if c["_kind"] == "slipped":
            groups["slipped"].append(((-c["_slip"],) + place, p["id"], days(c["_slip"])))
        elif "due" in c["flags"]:
            newest = max(s["ts"] for s in c["_record"] if grades.independent(s["grade"]))
            groups["due"].append(((c["due_at"],) + place, p["id"], days(newest)))
        else:
            last = c["_record"][-1]["ts"]
            groups["climb"].append(((c["rung"], -last) + place, p["id"], days(last)))
    out, seen = [], set()
    for kind, cap in (("slipped", AGAIN_SLIPPED), ("due", AGAIN_DUE), ("climb", AGAIN)):
        taken = 0
        for _, q, since in sorted(groups[kind]):
            if taken == cap or len(out) == AGAIN:
                break
            slug = climbs[q]["next"]["slug"]
            if slug in seen:
                continue
            seen.add(slug)
            taken += 1
            out.append({"slug": slug, "block": d.blocks[d.prop_block[q]]["code"], "prop": q, "label": label(q),
                        "why": climbs[q]["next"]["why"], "flag": kind, "since_days": since})
    return out


def journey(con: sqlite3.Connection, track: str, now: float | None = None) -> dict:
    """The /api/journey payload: {"track", "flags" (as in track_view), "counts": {grade: n} over every solve of the
    track, "weeks": [{"week": "2026-W47", "start", "clean", "self_fixed", "hint", "fail"}] (the last WEEKS local
    weeks, the current one last, empty weeks included; `start` is its Monday's local midnight), "recent":
    [{"attempt_id", "slug", "num", "title", "diff", "ts", "grade", "miss", "graded", "block", "minutes"}] (the newest
    RECENT solves, newest first; `block` is the code of the problem's primary block, '' when it has none), "again":
    [{"slug", "num", "title", "diff", "block", "prop", "label", "why", "flag": "slipped" | "due" | "climb",
    "since_days"}] (see _again; `block` is the proposition's block), "climb": {"totals", "milestones": [{"id", "name",
    "dist", "testable"}]}}. Raises engine.NotFound for an unknown track."""
    _check_track(con, track)
    now = time.time() if now is None else now
    d, climbs, _, milestones, totals = _view(con, track, now)
    this = _monday(now)
    weeks = []
    for k in range(WEEKS - 1, -1, -1):
        monday = this - dt.timedelta(weeks=k)
        weeks.append({"week": _iso(monday), "start": dt.datetime.combine(monday, dt.time()).timestamp()}
                     | {g: 0 for g in grades.GRADES})
    by_week = {w["week"]: w for w in weeks}
    counts = {g: 0 for g in grades.GRADES}
    for s in d.solves:
        counts[s["grade"]] += 1
        if s["ts"] >= weeks[0]["start"] and (w := by_week.get(_iso(_monday(s["ts"])))):
            w[s["grade"]] += 1
    newest = d.solves[::-1][:RECENT]
    again = _again(d, climbs, now)
    info = _problems(con, [s["slug"] for s in newest] + [a["slug"] for a in again])
    recent = [{"attempt_id": s["id"], "slug": s["slug"], **info[s["slug"]], "ts": s["ts"], "grade": s["grade"],
               "miss": s["miss"], "graded": s["graded"], "block": (d.home.get(s["slug"]) or {}).get("code", ""),
               "minutes": s["minutes"]} for s in newest]
    return {"track": track, "flags": [dict(f) for f in FLAGS], "counts": counts, "weeks": weeks, "recent": recent,
            "again": [{"slug": a["slug"], **info[a["slug"]], **a} for a in again],
            "climb": {"totals": totals, "milestones": [{"id": m["id"], "name": m["name"], **milestones[m["id"]]}
                                                       for m in _milestones(con, track)]}}
