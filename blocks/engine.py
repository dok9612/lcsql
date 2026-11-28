"""The engine's facade: record an attempt and what it says about each block, trace a failure, and build the map,
proposition-graph, block and trace payloads (docs/CONTRACT.md, sections 3, 4 and 8).

`record_attempt`, `set_grade`, `confirm_trace`, `rebuild`, `recredit` and `regrade` are the only writers of attempt,
evidence, mastery, trace and relation; they commit. Everything else reads.

One sitting on one problem is one evidence event, and what it proves depends on its grade (blocks/grades.py). The
rule for one attempt lives in `_apply`, which every writer of evidence for an attempt calls.
"""
from __future__ import annotations

import sqlite3
import time

from . import grades, mastery, relation, trace
from .db import jdump, jload, one, rows

ORIGINS = ("run_local", "run_leetcode", "submit", "manual", "legacy")
VERDICTS = ("accepted", "wrong", "error", "tle", "mle", "unknown")
RUN_ORIGINS = ("run_local", "run_leetcode")   # a run counts toward mastery only when it fails
SUBMISSIONS = ("submit", "manual", "legacy")  # a wrong one before an accept makes it self_fixed; a failed run cannot

PRIMARY_PASS = 1.0        # signal on the problem's primary block when it is solved cleanly (times grades.credit)
REQUIRED_PASS = 0.5       # ... on each block the problem requires
IMPLIED_PASS = 0.25       # ... on each direct `needs` prerequisite of the primary block, when no `requires` are listed
HINTED_PASS = "hinted_pass"   # reason on the primary block of a hinted solve: not mastery.PROOF_REASON, so not proof
FAILURE = -1.0            # total signal of one failure, shared by the problem's own blocks (or on the confirmed block)
FAILURE_WINDOW = 30 * 60  # seconds within which repeated failures on one problem count once

STATE = "COALESCE(m.state, 'unseen') AS state"            # with `LEFT JOIN mastery m`: no row means unseen
# SQL over attempt columns ({a}: '' or a table alias with its dot). A counted attempt is a failure when it is graded
# `fail`, or not graded yet (a row from before grades) and not accepted; it ends a sitting when it was accepted or
# graded as solved; it is solved when its grade says so, or it is not graded yet and was accepted.
FAILED = "({a}grade = 'fail' OR ({a}grade = '' AND {a}verdict != 'accepted'))"
ENDS_SITTING = "({a}verdict = 'accepted' OR {a}grade IN ('clean', 'self_fixed', 'hint'))"
SOLVED = "({a}grade IN ('clean', 'self_fixed', 'hint') OR ({a}grade = '' AND {a}verdict = 'accepted'))"
ATTEMPT = "id, ts, slug, block_id, origin, verdict, counts, symptoms, detail, help, grade, miss, graded"


class NotFound(LookupError):
    """An id that is not in the database. The API answers 404."""


# ───────────────────────── writing ─────────────────────────

def record_attempt(con: sqlite3.Connection, *, slug: str, origin: str, verdict: str, code: str = "", minutes: float = 0,
                   symptoms: list[str] | None = None, detail: dict | None = None, lc_id: str = "",
                   ts: float | None = None, counts: bool | None = None, grade: str = "", miss: str = "",
                   help: str = "") -> dict:
    """Insert the attempt, grade it, write its evidence rows, recompute the mastery of every block touched, and,
    when its grade is `fail`, build and store a trace. Commits. Returns
    {"attempt_id", "trace_id", "block_id", "grade", "mastery": [{"block_id", "state", "p", "was"}]} (only changed
    blocks).

    counts=None means the default: submit / manual / legacy count; a run counts only when it fails. Every counted
    attempt is graded on its row: `grade` when given (graded = 1), else for origin 'legacy' the grade its `detail`
    records (grades.from_legacy, graded = 1), else grades.derive (graded = 0). `miss` is kept when the grade is not
    clean; `help` is what was used before the attempt ('' | 'hint' | 'solution'). An attempt that does not count
    keeps grade '' and leaves no evidence; one whose problem has no primary block is graded but leaves no evidence
    and no trace. What a grade proves: see _apply. Raises ValueError for an unknown origin, verdict, grade, miss or
    help, NotFound for an unknown problem."""
    if origin not in ORIGINS:
        raise ValueError(f"Unknown origin {origin!r}; expected one of {', '.join(ORIGINS)}.")
    if verdict not in VERDICTS:
        raise ValueError(f"Unknown verdict {verdict!r}; expected one of {', '.join(VERDICTS)}.")
    grades.check(grade, miss, optional=True)
    if help not in grades.HELP:
        raise ValueError(f"Unknown help {help!r}; expected 'hint', 'solution' or nothing.")
    now = time.time()
    ts = now if ts is None else ts
    symptoms = list(symptoms or [])
    if counts is None:
        counts = origin not in RUN_ORIGINS or verdict != "accepted"
    problem = one(con, "SELECT track FROM problem WHERE slug = ?", (slug,))
    primary = one(con, "SELECT b.id, b.track FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                       " WHERE bp.slug = ? AND bp.role = 'primary' ORDER BY b.id LIMIT 1", (slug,))
    if not problem and not primary:
        raise NotFound(f"No such problem: {slug}")
    block_id = primary["id"] if primary else None
    given = (grade, miss, 1 if grade else 0) if counts else ("", "", 0)

    with con:
        attempt_id = con.execute(
            "INSERT INTO attempt (ts, day, track, slug, block_id, origin, verdict, counts, minutes, code, symptoms,"
            " detail, lc_id, grade, miss, help, graded) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, time.strftime("%Y-%m-%d", time.localtime(ts)), problem["track"] if problem else primary["track"],
             slug, block_id, origin, verdict, int(bool(counts)), minutes, code, jdump(symptoms), jdump(detail or {}),
             lc_id, *given[:2], help, given[2])).lastrowid
        a = one(con, f"SELECT {ATTEMPT} FROM attempt WHERE id = ?", (attempt_id,))
        touched, trace_id, _, _ = _apply(con, a, now)
        changed = _recompute(con, touched, now)
    return {"attempt_id": attempt_id, "trace_id": trace_id, "block_id": block_id, "grade": a["grade"],
            "mastery": changed}


def _apply(con: sqlite3.Connection, a: dict, now: float, *, confirmed: str = "",
           reuse_trace: bool = False) -> tuple[set[str], int | None, bool, str]:
    """The per-attempt rule, the only place it lives: grade the attempt `a` (a row with the ATTEMPT columns, which
    has no evidence rows yet), store the grade on its row (and in `a`), and write the evidence it gives its
    problem's primary block `a["block_id"]` and the blocks under it. Does not commit and recomputes no mastery.
    Returns (the blocks whose evidence changed, the attempt's trace id or None, whether a confirmed block was used,
    the event: 'solve' | 'repeat' | 'failure' | '' for none).

    - Not counted: nothing (grade stays '').
    - The grade: kept when graded = 1; else for origin 'legacy' the one in `detail` (graded = 1); else derived from
      the verdict, the help and the wrong SUBMISSIONS of its sitting (graded = 0). A failed run never counts there.
    - Solved (clean, self_fixed, hint), whatever the verdict: first the evidence (not the attempt or trace rows) of
      the failures of its sitting is dropped, so that one sitting is one event; then the primary block gets
      PRIMARY_PASS, required blocks REQUIRED_PASS (or the direct needs IMPLIED_PASS), all times grades.credit(grade).
      A hinted solve puts reason HINTED_PASS on the primary block, which is not proof: only an independent solve
      makes a block solid. A 'repeat' (an earlier solve of the same problem, a counted attempt graded clean,
      self_fixed or hint, came within grades.SITTING_S before it) is part of that solve's sitting: it keeps its
      grade but credits nothing of its own; the earlier solve stands for the sitting. If that one is later graded
      `fail`, a replay finds no solve before the repeat, and the repeat credits as a solve.
    - `fail`, whatever the verdict: a failure. Earlier failures within FAILURE_WINDOW lose their evidence (they
      count once); a trace is built (suspects as of `now`, with `confirmed` as its confirmed block) or, with
      `reuse_trace`, the attempt's stored trace is used. The trace is what the learner sees and can confirm; it does
      not decide the evidence. FAILURE goes on the confirmed block when there is one (any block), else it is shared
      among the problem's own blocks (_blame)."""
    if not a["counts"]:
        return set(), None, False, ""
    sitting = _sitting(con, a)
    grade, miss, graded = _grade_of(a, sitting)
    if (grade, miss, graded) != (a["grade"], a["miss"], a["graded"]):
        con.execute("UPDATE attempt SET grade = ?, miss = ?, graded = ? WHERE id = ?", (grade, miss, graded, a["id"]))
        a.update(grade=grade, miss=miss, graded=graded)
    block_id = a["block_id"]
    if not block_id:
        return set(), None, False, ""
    touched: set[str] = set()
    trace_id, kept = None, ""
    if grade in grades.SOLVED:
        touched |= _drop_evidence(con, [s["id"] for s in sitting])
        event = "repeat" if _solved_just_before(con, a) else "solve"
        signals = _credit(con, a["slug"], block_id, grade) if event == "solve" else []
    else:
        event = "failure"
        touched |= _forget_recent_failures(con, a)
        trace_id, _, kept = _trace_for(con, a, block_id, now, confirmed, reuse_trace)
        signals = [(kept, FAILURE, "confirmed")] if kept else _blame(con, a["slug"], block_id, a["ts"])
    con.executemany("INSERT INTO evidence (attempt_id, block_id, signal, reason) VALUES (?,?,?,?)",
                    [(a["id"], b, signal, reason) for b, signal, reason in signals])
    return touched | {b for b, _, _ in signals}, trace_id, bool(kept), event


def _blame(con: sqlite3.Connection, slug: str, block_id: str, ts: float) -> list[tuple[str, float, str]]:
    """Where an unconfirmed failure's FAILURE goes: (block, signal, 'suspect') for the problem's own blocks only,
    its primary block `block_id` and the blocks it requires (block_problem), never a block it merely leans on. Each
    takes a share proportional to 1 - p, p as the block stood just before the attempt (mastery.compute as of `ts`,
    the attempt's time: 0.5 for a block without evidence), so the least known takes most; equal shares when every
    p is 1. A problem that requires nothing puts all of it on its primary block."""
    own = [block_id] + [r["block_id"] for r in con.execute(
        "SELECT bp.block_id FROM block_problem bp JOIN block b ON b.id = bp.block_id"
        " WHERE bp.slug = ? AND bp.role = 'requires' AND bp.block_id != ? ORDER BY bp.pos, bp.block_id",
        (slug, block_id))]
    gaps = [1 - mastery.compute(con, b, ts, before=ts)["p"] for b in own]
    total = sum(gaps)
    shares = [g / total for g in gaps] if total > 0 else [1 / len(own)] * len(own)
    return [(b, round(FAILURE * share, 4), "suspect") for b, share in zip(own, shares)]


def _solved_just_before(con: sqlite3.Connection, a: dict) -> bool:
    """Whether a counted solve of a's problem (graded clean, self_fixed or hint; an accept not graded yet counts)
    came within grades.SITTING_S before it, in (ts, id) order."""
    return one(con, f"SELECT 1 AS x FROM attempt WHERE slug = ? AND counts = 1 AND {SOLVED.format(a='')}"
                    " AND (ts < ? OR (ts = ? AND id < ?)) AND ts > ? LIMIT 1",
               (a["slug"], a["ts"], a["ts"], a["id"], a["ts"] - grades.SITTING_S)) is not None


def _grade_of(a: dict, sitting: list[dict]) -> tuple[str, str, int]:
    """(grade, miss, graded) of a counted attempt: given > legacy detail > derived (see _apply)."""
    if a["graded"] and a["grade"] in grades.GRADES:
        return a["grade"], a["miss"], 1
    if a["origin"] == "legacy":
        grade, miss = grades.from_legacy(jload(a["detail"], {}))
        if grade:
            return grade, "" if grade == "clean" else miss, 1
    wrong = sum(1 for s in sitting if s["origin"] in SUBMISSIONS)
    grade = grades.derive(a["verdict"], a["help"], wrong)
    return grade, "" if grade == "clean" else a["miss"], 0


def _sitting(con: sqlite3.Connection, a: dict) -> list[dict]:
    """The rest of a's sitting: the counted attempts on its problem that came after its previous accepted (or
    solved) attempt and within grades.SITTING_S before it, oldest first, [{"id", "origin"}]. Every one of them is a
    failure (a counted run among them is a failed run). Order is (ts, id)."""
    before = "slug = ? AND counts = 1 AND (ts < ? OR (ts = ? AND id < ?))"
    args = (a["slug"], a["ts"], a["ts"], a["id"])
    last = one(con, f"SELECT ts, id FROM attempt WHERE {before} AND {ENDS_SITTING.format(a='')}"
                    " ORDER BY ts DESC, id DESC LIMIT 1", args)
    start = (last["ts"], last["id"]) if last else (a["ts"] - grades.SITTING_S, 0)
    return rows(con, f"SELECT id, origin FROM attempt WHERE {before} AND ts > ? AND (ts > ? OR (ts = ? AND id > ?))"
                     " ORDER BY ts, id", args + (a["ts"] - grades.SITTING_S, start[0], start[0], start[1]))


def _credit(con: sqlite3.Connection, slug: str, block_id: str, grade: str = "clean") -> list[tuple[str, float, str]]:
    """What a solve proves: (block, signal, reason) for the primary block and the blocks under it, every signal
    times grades.credit(grade); a hinted solve's primary block gets reason HINTED_PASS instead of 'primary_pass'."""
    signals = [(block_id, PRIMARY_PASS, HINTED_PASS if grade == "hint" else "primary_pass")]
    required = rows(con, "SELECT block_id FROM block_problem WHERE slug = ? AND role = 'requires'", (slug,))
    if required:
        signals += [(r["block_id"], REQUIRED_PASS, "required_pass") for r in required]
    else:
        needed = rows(con, "SELECT src FROM edge WHERE dst = ? AND kind = 'needs'", (block_id,))
        signals += [(r["src"], IMPLIED_PASS, "implied_pass") for r in needed]
    scale = grades.credit(grade)
    return [(b, round(signal * scale, 4), reason) for b, signal, reason in signals]


def _drop_evidence(con: sqlite3.Connection, attempt_ids: list[int]) -> set[str]:
    """Delete the evidence rows of these attempts (the attempt and trace rows stay). Returns the blocks that lost
    evidence."""
    if not attempt_ids:
        return set()
    marks = ",".join("?" * len(attempt_ids))
    lost = {r["block_id"] for r in con.execute(f"SELECT DISTINCT block_id FROM evidence WHERE attempt_id IN ({marks})",
                                               attempt_ids)}
    con.execute(f"DELETE FROM evidence WHERE attempt_id IN ({marks})", attempt_ids)
    return lost


def _forget_recent_failures(con: sqlite3.Connection, a: dict) -> set[str]:
    """Failures on one problem within FAILURE_WINDOW count once: drop the evidence of the counted failures on a's
    problem in the FAILURE_WINDOW before it (their attempt rows stay). Returns the blocks that lost evidence."""
    earlier = [r["id"] for r in con.execute(
        f"SELECT id FROM attempt WHERE slug = ? AND counts = 1 AND {FAILED.format(a='')}"
        " AND (ts < ? OR (ts = ? AND id < ?)) AND ts > ?",
        (a["slug"], a["ts"], a["ts"], a["id"], a["ts"] - FAILURE_WINDOW))]
    return _drop_evidence(con, earlier)


def _trace_for(con: sqlite3.Connection, a: dict, block_id: str, now: float, confirmed: str,
               reuse: bool) -> tuple[int, list[dict], str]:
    """The trace of a failed attempt: (trace id, suspects, confirmed block or ''). With `reuse`, the attempt's stored
    trace when it has one: its suspects (recomputed as of `now` when its origin is no longer the problem's primary
    block) and its confirmed block when that still exists. Otherwise a new trace, with the suspects as of `now` and
    `confirmed` as its confirmed block."""
    stored = one(con, "SELECT id, origin, suspects, confirmed FROM trace WHERE attempt_id = ? ORDER BY id DESC LIMIT 1",
                 (a["id"],)) if reuse else None
    if stored:
        kept = stored["confirmed"] if one(con, "SELECT id FROM block WHERE id = ?", (stored["confirmed"],)) else ""
        if stored["origin"] == block_id:
            return stored["id"], jload(stored["suspects"], []), kept
        found = trace.suspects(con, origin=block_id, slug=a["slug"], symptoms=jload(a["symptoms"], []), now=now)
        con.execute("UPDATE trace SET origin = ?, suspects = ?, confirmed = ? WHERE id = ?",
                    (block_id, jdump(found), kept, stored["id"]))
        return stored["id"], found, kept
    found = trace.suspects(con, origin=block_id, slug=a["slug"], symptoms=jload(a["symptoms"], []), now=now)
    trace_id = con.execute("INSERT INTO trace (attempt_id, created, origin, suspects, confirmed) VALUES (?,?,?,?,?)",
                           (a["id"], now, block_id, jdump(found), confirmed)).lastrowid
    return trace_id, found, confirmed


def _recompute(con: sqlite3.Connection, block_ids: set[str], now: float) -> list[dict]:
    """Recompute the mastery of these blocks; the rows that changed, with their state before."""
    changed = (mastery.recompute(con, b, now) for b in sorted(block_ids))
    return [c for c in changed if c]


def confirm_trace(con: sqlite3.Connection, trace_id: int, block_id: str) -> dict:
    """The learner says which block the failure came from (any block, a suspect or not): all of the attempt's blame
    moves from the problem's own blocks onto `block_id`. A failure whose evidence was dropped (a solve later in its sitting, or a failure within
    FAILURE_WINDOW after it, stands for it) has no blame to move: only the confirmed block is stored, so that
    `recredit` gives the same evidence. Commits. Returns the trace payload plus "mastery" as in record_attempt."""
    t = one(con, "SELECT attempt_id FROM trace WHERE id = ?", (trace_id,))
    if not t:
        raise NotFound(f"No such trace: {trace_id}")
    if not one(con, "SELECT id FROM block WHERE id = ?", (block_id,)):
        raise NotFound(f"No such block: {block_id}")
    with con:
        blamed = "attempt_id = ? AND reason IN ('suspect', 'confirmed')"
        touched = {r["block_id"] for r in con.execute(f"SELECT block_id FROM evidence WHERE {blamed}", (t["attempt_id"],))}
        if touched:
            con.execute(f"DELETE FROM evidence WHERE {blamed}", (t["attempt_id"],))
            con.execute("INSERT INTO evidence (attempt_id, block_id, signal, reason) VALUES (?,?,?,?)",
                        (t["attempt_id"], block_id, FAILURE, "confirmed"))
            touched.add(block_id)
        con.execute("UPDATE trace SET confirmed = ? WHERE id = ?", (block_id, trace_id))
        changed = _recompute(con, touched, time.time())
    return get_trace(con, trace_id) | {"mastery": changed}


def rebuild(con: sqlite3.Connection, track: str | None = None) -> dict:
    """Recompute relation and mastery from scratch, for one track or for all (after a curriculum load). Commits."""
    if track is not None and not one(con, "SELECT id FROM track WHERE id = ?", (track,)):
        raise NotFound(f"No such track: {track}")
    with con:
        return {"track": track, "relations": relation.rebuild(con, track), "mastery": mastery.rebuild(con, track)}


def recredit(con: sqlite3.Connection, track: str | None = None) -> dict:
    """Re-derive the grades, evidence and traces of every attempt from the current curriculum, oldest first, as if
    each attempt were recorded again (the per-attempt rule, _apply). Needed after a curriculum is reloaded with
    blocks merged, split, renamed or dropped, or problems relabelled: evidence written under the old labels no
    longer points where the problems now belong. A grade with graded = 1 (the learner's, or an imported record's)
    is never overwritten; one with graded = 0, or none yet, is derived again. Mastery is replayed in time order, so
    each trace sees the record as it stood when the attempt was made. A trace the learner confirmed keeps its
    confirmed block when that block still exists; an AI explanation of a trace is not kept. Run it after `rebuild`
    (traces need the relations). Commits.
    Returns {"attempts", "credited", "repeats", "traces", "unlabelled", "confirmed_kept", "mastery"}; `credited`
    counts the solves (clean, self_fixed, hint) that credit, `repeats` those an earlier solve of their sitting stands
    for, `traces` the failures."""
    where, args = ("WHERE track = ?", (track,)) if track else ("", ())
    attempts = rows(con, f"SELECT {ATTEMPT} FROM attempt {where} ORDER BY ts, id", args)
    ids = [a["id"] for a in attempts]
    confirmed = {r["attempt_id"]: r["confirmed"] for r in con.execute(
        "SELECT attempt_id, confirmed FROM trace WHERE confirmed != ''")}
    existing = {r["id"] for r in con.execute("SELECT id FROM block")}
    out = {"attempts": len(attempts), "credited": 0, "repeats": 0, "traces": 0, "unlabelled": 0, "confirmed_kept": 0}
    with con:
        for start in range(0, len(ids), 500):
            part = ids[start:start + 500]
            marks = ",".join("?" * len(part))
            con.execute(f"DELETE FROM evidence WHERE attempt_id IN ({marks})", part)
            con.execute(f"DELETE FROM trace WHERE attempt_id IN ({marks})", part)
        if track:                                     # stale rows would skew the replayed traces' weakness
            con.execute("DELETE FROM mastery WHERE block_id IN (SELECT id FROM block WHERE track = ?)", (track,))
        else:
            con.execute("DELETE FROM mastery")
        for a in attempts:
            primary = one(con, "SELECT b.id FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                               " WHERE bp.slug = ? AND bp.role = 'primary' ORDER BY b.id LIMIT 1", (a["slug"],))
            a["block_id"] = primary["id"] if primary else None
            con.execute("UPDATE attempt SET block_id = ? WHERE id = ?", (a["block_id"], a["id"]))
            kept = confirmed.get(a["id"], "")
            touched, trace_id, used, event = _apply(con, a, a["ts"], confirmed=kept if kept in existing else "")
            if not a["counts"]:
                continue
            if not a["block_id"]:
                out["unlabelled"] += 1
                continue
            out["credited"] += event == "solve"
            out["repeats"] += event == "repeat"
            out["traces"] += trace_id is not None
            out["confirmed_kept"] += used
            _recompute(con, touched, a["ts"])
        out["mastery"] = mastery.rebuild(con, track)
    return out


def set_grade(con: sqlite3.Connection, attempt_id: int, grade: str, miss: str = "") -> dict:
    """The learner says how a solve went: store `grade` and `miss` on the attempt with graded = 1, then re-derive
    the evidence of every counted attempt on its problem in time order with the per-attempt rule (_apply; the
    traces they have are kept, a failure without one gets one), and recompute the mastery of every block touched.
    Commits. Returns {"attempt": {"id", "slug", "track", "ts", "origin", "verdict", "block_id", "grade", "miss",
    "help", "graded"}, "mastery": [{"block_id", "state", "p", "was"}]} (only changed blocks).
    Raises NotFound for an unknown attempt, ValueError for an unknown grade or miss, a miss on a clean solve, or an
    attempt that does not count (a passing run: grade the submission)."""
    grades.check(grade, miss)
    a = one(con, "SELECT slug, counts FROM attempt WHERE id = ?", (attempt_id,))
    if not a:
        raise NotFound(f"No such attempt: {attempt_id}")
    if not a["counts"]:
        raise ValueError(f"Attempt {attempt_id} does not count toward mastery (a passing run): grade the submission.")
    now = time.time()
    with con:
        con.execute("UPDATE attempt SET grade = ?, miss = ?, graded = 1 WHERE id = ?", (grade, miss, attempt_id))
        touched = _replay_problem(con, a["slug"], now)
        changed = _recompute(con, touched, now)
    return {"attempt": one(con, "SELECT id, slug, track, ts, origin, verdict, block_id, grade, miss, help, graded"
                                " FROM attempt WHERE id = ?", (attempt_id,)), "mastery": changed}


def _replay_problem(con: sqlite3.Connection, slug: str, now: float) -> set[str]:
    """Drop the evidence of every attempt on one problem and write it again, oldest first, with the per-attempt rule
    (keeping their traces). Returns the blocks whose evidence changed. Does not commit."""
    attempts = rows(con, f"SELECT {ATTEMPT} FROM attempt WHERE slug = ? ORDER BY ts, id", (slug,))
    touched = _drop_evidence(con, [a["id"] for a in attempts])
    for a in attempts:
        touched |= _apply(con, a, now, reuse_trace=True)[0]
    return touched


def regrade(con: sqlite3.Connection, track: str | None = None) -> dict:
    """The backfill of grades: every counted attempt without a grade gets one (origin 'legacy' the one its `detail`
    records, graded = 1; the others derived, graded = 0), then `recredit` re-derives the evidence with the
    per-attempt rule. Repeatable: a second run changes nothing. Run it after `rebuild`. Commits.
    Returns recredit's counts plus "filled" (attempts that had no grade) and "grades": {track: {grade: n}} over the
    counted attempts."""
    if track is not None and not one(con, "SELECT id FROM track WHERE id = ?", (track,)):
        raise NotFound(f"No such track: {track}")
    where, args = ("AND track = ?", (track,)) if track else ("", ())
    filled = con.execute(f"SELECT COUNT(*) FROM attempt WHERE counts = 1 AND grade = '' {where}", args).fetchone()[0]
    out = recredit(con, track)                         # _apply fills a missing grade the way record_attempt would
    by_track: dict[str, dict[str, int]] = {}
    for r in con.execute(f"SELECT track, grade, COUNT(*) AS n FROM attempt WHERE counts = 1 {where}"
                         " GROUP BY track, grade ORDER BY track, grade", args):
        by_track.setdefault(r["track"], {})[r["grade"]] = r["n"]
    return out | {"filled": filled, "grades": by_track}


# ───────────────────────── reading ─────────────────────────

def _title(slug: str) -> str:
    """A readable title for a problem that is labelled but not fetched from LeetCode yet."""
    return slug.replace("-", " ").title()


def _neighbours(con: sqlite3.Connection, block_id: str, near: str, far: str) -> list[dict]:
    """The blocks joined to `block_id` by a needs / helps edge, needs first. `near` is the edge column the block
    itself is in ('src' or 'dst'), `far` the other one."""
    return rows(con, f"SELECT b.id, b.code, b.short, b.name, e.kind, e.why, {STATE} FROM edge e"
                     f" JOIN block b ON b.id = e.{far} LEFT JOIN mastery m ON m.block_id = b.id"
                     f" WHERE e.{near} = ? AND e.kind IN ('needs', 'helps') ORDER BY e.kind = 'helps', b.level, b.pos",
                (block_id,))


def _latest_counted(con: sqlite3.Connection, track: str) -> dict[str, dict]:
    """For each problem of the track with an attempt that counts: the latest such attempt, {slug: {verdict, ts,
    grade}}. `verdict` says whether the problem stands as solved, and the grade decides that: an accept the learner
    graded `fail` (written again from a solution) is reported as 'wrong', and an attempt graded as a solve as
    'accepted', so every count of solved problems agrees with the path and the climb."""
    found = rows(con, "SELECT a.slug, a.verdict, a.ts, a.grade FROM attempt a WHERE a.track = ? AND a.counts = 1"
                      " AND a.id = (SELECT x.id FROM attempt x WHERE x.slug = a.slug AND x.counts = 1"
                      "  ORDER BY x.ts DESC, x.id DESC LIMIT 1)", (track,))
    for r in found:
        if r["grade"] in grades.SOLVED:
            r["verdict"] = "accepted"
        elif r["grade"] == "fail" and r["verdict"] == "accepted":
            r["verdict"] = "wrong"
    return {r["slug"]: r for r in found}


def _solved_ts(con: sqlite3.Connection, track: str) -> dict[str, float]:
    """{slug: ts of its latest solve} for the track's problems solved at least once (clean, self_fixed or hint; an
    accept not graded yet counts as solved)."""
    return dict(con.execute(f"SELECT slug, MAX(ts) FROM attempt WHERE track = ? AND counts = 1"
                            f" AND {SOLVED.format(a='')} GROUP BY slug", (track,)).fetchall())


def milestones(con: sqlite3.Connection, track: str) -> list[dict]:
    """The track's milestones in order, each with how its blocks stand: {"id", "name", "description", "bar", "pos",
    "blocks", "solid", "shaky", "weak", "unseen", "share", "reached"}. `share` is the summed weight of its blocks
    as a fraction of the track's total (0 when no block has a weight); `reached` is true when every block of this
    and of every earlier milestone is solid. [] for a track without milestones."""
    out = rows(con, "SELECT id, name, description, bar, pos FROM milestone WHERE track = ? ORDER BY pos, id", (track,))
    by_id = {m["id"]: m for m in out}
    for m in out:
        m.update(blocks=0, solid=0, shaky=0, weak=0, unseen=0, share=0.0)
    total = 0.0
    for r in con.execute(f"SELECT b.milestone, b.weight, {STATE} FROM block b LEFT JOIN mastery m ON m.block_id = b.id"
                         " WHERE b.track = ?", (track,)):
        total += r["weight"]
        m = by_id.get(r["milestone"])
        if m:
            m["blocks"] += 1
            m[r["state"]] += 1
            m["share"] += r["weight"]
    reached = True
    for m in out:
        m["share"] = round(m["share"] / total, 4) if total else 0.0
        reached = reached and m["solid"] == m["blocks"]
        m["reached"] = reached
    return out


def _progress(found: list[dict]) -> dict:
    """Where a learner stands among a track's milestones: the last one reached and the first one not reached."""
    return {"reached": next((m["id"] for m in reversed(found) if m["reached"]), None),
            "next": next((m["id"] for m in found if not m["reached"]), None)}


def tracks(con: sqlite3.Connection) -> list[dict]:
    """The /api/tracks payload: every track with its sizes, how many blocks are in each mastery state, and the
    milestone reached and the next one (both None for a track without milestones)."""
    out = rows(con,
               "SELECT t.id, t.name, t.goal,"
               " (SELECT COUNT(*) FROM block b WHERE b.track = t.id) AS blocks,"
               " (SELECT COUNT(*) FROM problem p WHERE p.track = t.id) AS problems,"
               " (SELECT COUNT(DISTINCT bp.slug) FROM block_problem bp JOIN block b ON b.id = bp.block_id"
               "  WHERE b.track = t.id AND bp.role = 'primary') AS labelled"
               " FROM track t ORDER BY t.id")
    for t in out:
        states = {"solid": 0, "shaky": 0, "weak": 0}
        for r in con.execute("SELECT m.state, COUNT(*) AS n FROM mastery m JOIN block b ON b.id = m.block_id"
                             " WHERE b.track = ? AND m.state != 'unseen' GROUP BY m.state", (t["id"],)):
            states[r["state"]] = r["n"]
        t["states"] = states | {"unseen": t["blocks"] - sum(states.values())}
        t["milestone"] = _progress(milestones(con, t["id"]))
    return out


def graph(con: sqlite3.Connection, track: str) -> dict:
    """The /api/graph payload: the track, its chapters, milestones (with progress; [] when the track has none),
    blocks (with mastery, problem counts and milestone id, '' when the track has none), edges and the traces still
    open (unconfirmed, from this app, and the latest attempt on their problem: a later attempt either solved it or
    has a trace of its own)."""
    t = one(con, "SELECT id, name, goal, symptoms FROM track WHERE id = ?", (track,))
    if not t:
        raise NotFound(f"No such track: {track}")
    t["symptoms"] = jload(t["symptoms"], {})
    blocks = rows(con,
                  f"SELECT b.id, b.code, b.chapter, b.milestone, b.name, b.short, b.kind, b.level, b.effort,"
                  f" b.weight, {STATE},"
                  " COALESCE(m.p, ?) AS p, COALESCE(m.n_pass, 0) AS n_pass, COALESCE(m.n_fail, 0) AS n_fail,"
                  " COALESCE(m.last_ts, 0) AS last_ts, 0 AS n_problems, 0 AS n_solved, 0 AS n_failed"
                  " FROM block b LEFT JOIN mastery m ON m.block_id = b.id WHERE b.track = ? ORDER BY b.level, b.pos",
                  (mastery.UNSEEN_P, track))
    by_id = {b["id"]: b for b in blocks}
    latest = _latest_counted(con, track)
    for r in con.execute("SELECT bp.block_id, bp.slug FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                         " WHERE b.track = ? AND bp.role = 'primary'", (track,)):
        b = by_id[r["block_id"]]
        b["n_problems"] += 1
        if r["slug"] in latest:
            b["n_solved" if latest[r["slug"]]["verdict"] == "accepted" else "n_failed"] += 1
    open_traces = rows(con,
                       "SELECT t.id, t.attempt_id, t.origin, a.slug, a.ts, t.suspects FROM trace t"
                       " JOIN attempt a ON a.id = t.attempt_id JOIN block b ON b.id = t.origin"
                       f" WHERE t.confirmed = '' AND b.track = ? AND a.origin != 'legacy' AND {FAILED.format(a='a.')}"
                       " AND NOT EXISTS (SELECT 1 FROM attempt later WHERE later.slug = a.slug AND later.ts > a.ts)"
                       " ORDER BY a.ts DESC, t.id DESC LIMIT 10", (track,))
    for o in open_traces:
        suspects = jload(o.pop("suspects"), [])
        o["top"] = suspects[0]["block_id"] if suspects else None
    return {
        "track": t,
        "chapters": rows(con, "SELECT id, name, pos FROM chapter WHERE track = ? ORDER BY pos", (track,)),
        "milestones": milestones(con, track),
        "blocks": blocks,
        "edges": rows(con, "SELECT e.src, e.dst, e.kind, e.weight, e.why FROM edge e JOIN block b ON b.id = e.dst"
                           " WHERE b.track = ? ORDER BY e.dst, e.src, e.kind", (track,)),
        "open_traces": open_traces,
    }


def props_graph(con: sqlite3.Connection, track: str) -> dict:
    """The /api/props payload: every proposition of the track and every reasoning-chain link between them, for the
    proposition-level graph. {"props": [{"id", "block_id", "kind", "text", "pos", "n_problems", "n_solved"}],
    "chains": [{"premise", "conclusion"}]}; props in block order (level, pos), then by their position in the block.
    `n_problems` counts the problems that turn on the proposition (problem_prop) and `n_solved` those of them whose
    latest counted attempt was accepted. A track without authored propositions answers with two empty lists."""
    if not one(con, "SELECT id FROM track WHERE id = ?", (track,)):
        raise NotFound(f"No such track: {track}")
    props = rows(con, "SELECT p.id, p.block_id, p.kind, p.text, p.pos, 0 AS n_problems, 0 AS n_solved FROM prop p"
                      " JOIN block b ON b.id = p.block_id WHERE b.track = ? ORDER BY b.level, b.pos, p.pos, p.id", (track,))
    by_id = {p["id"]: p for p in props}
    latest = _latest_counted(con, track)
    for r in con.execute("SELECT pp.prop_id, pp.slug FROM problem_prop pp JOIN prop p ON p.id = pp.prop_id"
                         " JOIN block b ON b.id = p.block_id WHERE b.track = ?", (track,)):
        p = by_id[r["prop_id"]]
        p["n_problems"] += 1
        p["n_solved"] += latest.get(r["slug"], {}).get("verdict") == "accepted"
    return {
        "props": props,
        "chains": rows(con, "SELECT c.premise, c.conclusion FROM chain c JOIN prop p ON p.id = c.conclusion"
                            " JOIN block b ON b.id = p.block_id WHERE b.track = ? ORDER BY c.conclusion, c.premise",
                       (track,)),
    }


def block_detail(con: sqlite3.Connection, block_id: str) -> dict:
    """The /api/block/{id} payload: the block, its milestone ({"id", "name"}, or None when its track has none),
    its propositions, neighbours, problems and newest evidence. Each problem carries `props`, the ids of this
    block's propositions it turns on (the most decisive first; [] when none is recorded), `home`, the code of
    its primary block (this block's own code unless its role here is 'requires'), `grade`, the grade of its latest
    counted attempt ('' when none), and `solved_ts`, the ts of its latest clean, self-fixed or hinted solve (0 when
    none). Each evidence row carries the `grade` of its attempt."""
    b = one(con, "SELECT b.id, b.code, b.track, b.chapter, COALESCE(c.name, '') AS chapter_name, b.name, b.short,"
                 " b.kind, b.definition, b.motivation, b.cues, b.symptoms, b.level, b.effort, b.weight, b.milestone"
                 " FROM block b LEFT JOIN chapter c ON c.track = b.track AND c.id = b.chapter WHERE b.id = ?", (block_id,))
    if not b:
        raise NotFound(f"No such block: {block_id}")
    b["milestone"] = one(con, "SELECT id, name FROM milestone WHERE track = ? AND id = ?", (b["track"], b["milestone"]))
    b["cues"] = jload(b["cues"], [])
    b["symptoms"] = jload(b["symptoms"], [])
    m = one(con, "SELECT state, p, n_pass, n_fail, last_ts FROM mastery WHERE block_id = ?", (block_id,))
    b["mastery"] = m or {"state": "unseen", "p": mastery.UNSEEN_P, "n_pass": 0, "n_fail": 0, "last_ts": 0}

    b["props"] = rows(con, "SELECT id, kind, text, example, why FROM prop WHERE block_id = ? ORDER BY pos", (block_id,))
    for p in b["props"]:
        p["from"] = [r["premise"] for r in con.execute(
            "SELECT premise FROM chain WHERE conclusion = ? ORDER BY premise", (p["id"],))]

    b["needs"] = _neighbours(con, block_id, near="dst", far="src")
    b["unlocks"] = _neighbours(con, block_id, near="src", far="dst")
    linked = {n["id"] for n in b["needs"] + b["unlocks"]}
    related = rows(con, f"SELECT b.id, b.code, b.short, ROUND(r.score, 4) AS score, {STATE} FROM relation r"
                        " JOIN block b ON b.id = r.b LEFT JOIN mastery m ON m.block_id = b.id"
                        " WHERE r.a = ? ORDER BY r.score DESC, b.id", (block_id,))
    b["related"] = [r for r in related if r["id"] not in linked][:6]

    latest = _latest_counted(con, b["track"])
    solved = _solved_ts(con, b["track"])
    b["problems"] = rows(con,
                         "SELECT bp.slug, COALESCE(p.num, 0) AS num, p.title, COALESCE(p.diff, '') AS diff,"
                         " COALESCE(p.premium, 0) AS premium, bp.role, bp.tier, bp.cue, bp.trap,"
                         " COALESCE(p.content, '') != '' AS have,"
                         " COALESCE((SELECT hb.code FROM block_problem h JOIN block hb ON hb.id = h.block_id"
                         "  WHERE h.slug = bp.slug AND h.role = 'primary' AND hb.track = ? LIMIT 1), '') AS home"
                         " FROM block_problem bp LEFT JOIN problem p ON p.slug = bp.slug WHERE bp.block_id = ?"
                         " ORDER BY bp.role != 'primary', CASE bp.tier WHEN 'learn' THEN 0 WHEN 'practice' THEN 1 ELSE 2 END,"
                         " bp.pos, bp.slug", (b["track"], block_id))
    turns: dict[str, list[str]] = {}                      # slug -> this block's propositions the problem turns on
    for r in con.execute("SELECT pp.slug, pp.prop_id FROM problem_prop pp JOIN prop p ON p.id = pp.prop_id"
                         " WHERE p.block_id = ? ORDER BY pp.slug, pp.pos", (block_id,)):
        turns.setdefault(r["slug"], []).append(r["prop_id"])
    for p in b["problems"]:
        p["props"] = turns.get(p["slug"], [])
        last = latest.get(p["slug"])
        p["title"] = p["title"] or _title(p["slug"])
        p["have"] = bool(p["have"])
        p["status"] = "unseen" if not last else "accepted" if last["verdict"] == "accepted" else "failed"
        p["last_ts"] = last["ts"] if last else 0
        p["grade"] = last["grade"] if last else ""
        p["solved_ts"] = solved.get(p["slug"], 0)

    b["evidence"] = rows(con, "SELECT e.attempt_id, a.ts, a.slug, e.signal, e.reason, a.grade FROM evidence e"
                              " JOIN attempt a ON a.id = e.attempt_id WHERE e.block_id = ?"
                              " ORDER BY a.ts DESC, a.id DESC LIMIT 12", (block_id,))
    return b


def get_trace(con: sqlite3.Connection, trace_id: int) -> dict:
    """The /api/trace/{id} payload: the failed attempt and its suspects, each with the block's current state."""
    t = one(con, "SELECT t.id, t.created, t.origin, t.confirmed, t.suspects, t.ai, a.id AS attempt_id, a.slug,"
                 " p.title, COALESCE(p.num, 0) AS num, a.verdict, a.origin AS attempt_origin,"
                 " a.symptoms, a.ts FROM trace t JOIN attempt a ON a.id = t.attempt_id"
                 " LEFT JOIN problem p ON p.slug = a.slug WHERE t.id = ?", (trace_id,))
    if not t:
        raise NotFound(f"No such trace: {trace_id}")
    suspects = []
    for s in jload(t["suspects"], []):
        block = one(con, f"SELECT b.code, b.short, b.name, {STATE} FROM block b LEFT JOIN mastery m ON m.block_id = b.id"
                         " WHERE b.id = ?", (s["block_id"],))
        if block:                                             # a block removed by a later curriculum load is left out
            suspects.append({"block_id": s["block_id"], **block,
                             **{k: s[k] for k in ("score", "relation", "weakness", "symptom", "why", "path")}})
    return {
        "id": t["id"], "created": t["created"], "origin": t["origin"], "confirmed": t["confirmed"],
        "attempt": {"id": t["attempt_id"], "slug": t["slug"], "title": t["title"] or _title(t["slug"]), "num": t["num"],
                    "verdict": t["verdict"], "origin": t["attempt_origin"], "symptoms": jload(t["symptoms"], []),
                    "ts": t["ts"]},
        "suspects": suspects,
        "ai": jload(t["ai"], None),
    }
