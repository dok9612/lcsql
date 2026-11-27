"""The engine's facade: record an attempt and what it says about each block, trace a failure, and build the map,
proposition-graph, block and trace payloads (docs/CONTRACT.md, sections 3, 4 and 8).

`record_attempt`, `confirm_trace` and `rebuild` are the only writers of attempt, evidence, mastery, trace and
relation; they commit. Everything else reads.
"""
from __future__ import annotations

import sqlite3
import time

from . import mastery, relation, trace
from .db import jdump, jload, one, rows

ORIGINS = ("run_local", "run_leetcode", "submit", "manual", "legacy")
VERDICTS = ("accepted", "wrong", "error", "tle", "mle", "unknown")
RUN_ORIGINS = ("run_local", "run_leetcode")   # a run counts toward mastery only when it fails

PRIMARY_PASS = 1.0        # signal on the problem's primary block when it is accepted
REQUIRED_PASS = 0.5       # ... on each block the problem requires
IMPLIED_PASS = 0.25       # ... on each direct `needs` prerequisite of the primary block, when no `requires` are listed
FAILURE = -1.0            # total signal of one failure, spread over its suspects (or put on the confirmed block)
FAILURE_WINDOW = 30 * 60  # seconds within which repeated failures on one problem count once

STATE = "COALESCE(m.state, 'unseen') AS state"            # with `LEFT JOIN mastery m`: no row means unseen


class NotFound(LookupError):
    """An id that is not in the database. The API answers 404."""


# ───────────────────────── writing ─────────────────────────

def record_attempt(con: sqlite3.Connection, *, slug: str, origin: str, verdict: str, code: str = "", minutes: float = 0,
                   symptoms: list[str] | None = None, detail: dict | None = None, lc_id: str = "",
                   ts: float | None = None, counts: bool | None = None) -> dict:
    """Insert the attempt, write its evidence rows, recompute the mastery of every block touched, and, when the
    verdict is not 'accepted', build and store a trace. Commits. Returns
    {"attempt_id", "trace_id", "block_id", "mastery": [{"block_id", "state", "p", "was"}]} (only changed blocks).

    counts=None means the default: submit / manual / legacy count; a run counts only when it fails. An attempt that
    does not count, or whose problem has no primary block, leaves no evidence and no trace."""
    if origin not in ORIGINS:
        raise ValueError(f"Unknown origin {origin!r}; expected one of {', '.join(ORIGINS)}.")
    if verdict not in VERDICTS:
        raise ValueError(f"Unknown verdict {verdict!r}; expected one of {', '.join(VERDICTS)}.")
    now = time.time()
    ts = now if ts is None else ts
    symptoms = list(symptoms or [])
    passed = verdict == "accepted"
    if counts is None:
        counts = origin not in RUN_ORIGINS or not passed
    problem = one(con, "SELECT track FROM problem WHERE slug = ?", (slug,))
    primary = one(con, "SELECT b.id, b.track FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                       " WHERE bp.slug = ? AND bp.role = 'primary' ORDER BY b.id LIMIT 1", (slug,))
    if not problem and not primary:
        raise NotFound(f"No such problem: {slug}")
    block_id = primary["id"] if primary else None

    with con:
        attempt_id = con.execute(
            "INSERT INTO attempt (ts, day, track, slug, block_id, origin, verdict, counts, minutes, code, symptoms,"
            " detail, lc_id) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (ts, time.strftime("%Y-%m-%d", time.localtime(ts)), problem["track"] if problem else primary["track"],
             slug, block_id, origin, verdict, int(bool(counts)), minutes, code, jdump(symptoms), jdump(detail or {}),
             lc_id)).lastrowid
        trace_id = None
        touched: set[str] = set()
        if counts and block_id:
            if passed:
                signals = _credit(con, slug, block_id)
            else:
                touched |= _forget_recent_failures(con, slug, attempt_id, ts)
                suspects = trace.suspects(con, origin=block_id, slug=slug, symptoms=symptoms, now=now)
                trace_id = con.execute("INSERT INTO trace (attempt_id, created, origin, suspects) VALUES (?,?,?,?)",
                                       (attempt_id, now, block_id, jdump(suspects))).lastrowid
                share = sum(s["score"] for s in suspects)
                signals = [(s["block_id"], round(FAILURE * s["score"] / share, 4), "suspect") for s in suspects]
            con.executemany("INSERT INTO evidence (attempt_id, block_id, signal, reason) VALUES (?,?,?,?)",
                            [(attempt_id, b, signal, reason) for b, signal, reason in signals])
            touched |= {b for b, _, _ in signals}
        changed = _recompute(con, touched, now)
    return {"attempt_id": attempt_id, "trace_id": trace_id, "block_id": block_id, "mastery": changed}


def _credit(con: sqlite3.Connection, slug: str, block_id: str) -> list[tuple[str, float, str]]:
    """What an accepted solution proves: (block, signal, reason) for the primary block and the blocks under it."""
    signals = [(block_id, PRIMARY_PASS, "primary_pass")]
    required = rows(con, "SELECT block_id FROM block_problem WHERE slug = ? AND role = 'requires'", (slug,))
    if required:
        return signals + [(r["block_id"], REQUIRED_PASS, "required_pass") for r in required]
    needed = rows(con, "SELECT src FROM edge WHERE dst = ? AND kind = 'needs'", (block_id,))
    return signals + [(r["src"], IMPLIED_PASS, "implied_pass") for r in needed]


def _forget_recent_failures(con: sqlite3.Connection, slug: str, attempt_id: int, ts: float) -> set[str]:
    """Failures on one problem within FAILURE_WINDOW count once: drop the evidence of the earlier ones (their attempt
    rows stay). Returns the blocks that lost evidence."""
    earlier = [r["id"] for r in con.execute(
        "SELECT id FROM attempt WHERE slug = ? AND verdict != 'accepted' AND id != ? AND ts <= ? AND ts > ?",
        (slug, attempt_id, ts, ts - FAILURE_WINDOW))]
    marks = ",".join("?" * len(earlier))
    lost = {r["block_id"] for r in con.execute(f"SELECT DISTINCT block_id FROM evidence WHERE attempt_id IN ({marks})",
                                               earlier)}
    con.execute(f"DELETE FROM evidence WHERE attempt_id IN ({marks})", earlier)
    return lost


def _recompute(con: sqlite3.Connection, block_ids: set[str], now: float) -> list[dict]:
    """Recompute the mastery of these blocks; the rows that changed, with their state before."""
    changed = (mastery.recompute(con, b, now) for b in sorted(block_ids))
    return [c for c in changed if c]


def confirm_trace(con: sqlite3.Connection, trace_id: int, block_id: str) -> dict:
    """The learner says which block the failure came from: the attempt's blame moves from the suspects onto
    `block_id`. Commits. Returns the trace payload plus "mastery" as in record_attempt."""
    t = one(con, "SELECT attempt_id FROM trace WHERE id = ?", (trace_id,))
    if not t:
        raise NotFound(f"No such trace: {trace_id}")
    if not one(con, "SELECT id FROM block WHERE id = ?", (block_id,)):
        raise NotFound(f"No such block: {block_id}")
    with con:
        blamed = "attempt_id = ? AND reason IN ('suspect', 'confirmed')"
        touched = {r["block_id"] for r in con.execute(f"SELECT block_id FROM evidence WHERE {blamed}", (t["attempt_id"],))}
        con.execute(f"DELETE FROM evidence WHERE {blamed}", (t["attempt_id"],))
        con.execute("INSERT INTO evidence (attempt_id, block_id, signal, reason) VALUES (?,?,?,?)",
                    (t["attempt_id"], block_id, FAILURE, "confirmed"))
        con.execute("UPDATE trace SET confirmed = ? WHERE id = ?", (block_id, trace_id))
        changed = _recompute(con, touched | {block_id}, time.time())
    return get_trace(con, trace_id) | {"mastery": changed}


def rebuild(con: sqlite3.Connection, track: str | None = None) -> dict:
    """Recompute relation and mastery from scratch, for one track or for all (after a curriculum load). Commits."""
    if track is not None and not one(con, "SELECT id FROM track WHERE id = ?", (track,)):
        raise NotFound(f"No such track: {track}")
    with con:
        return {"track": track, "relations": relation.rebuild(con, track), "mastery": mastery.rebuild(con, track)}


def recredit(con: sqlite3.Connection, track: str | None = None) -> dict:
    """Re-derive the evidence and traces of every attempt from the current curriculum, oldest first, as if each
    attempt were recorded again. Needed after a curriculum is reloaded with blocks merged, split, renamed or dropped,
    or problems relabelled: evidence written under the old labels no longer points where the problems now belong.
    Mastery is replayed in time order, so each trace sees the record as it stood when the attempt was made. A trace
    the learner confirmed keeps its confirmed block when that block still exists; an AI explanation of a trace is
    not kept. Run it after `rebuild` (traces need the relations). Commits.
    Returns {"attempts", "credited", "traces", "unlabelled", "confirmed_kept", "mastery"}."""
    where, args = ("WHERE track = ?", (track,)) if track else ("", ())
    attempts = rows(con, f"SELECT id, ts, slug, verdict, counts, symptoms FROM attempt {where} ORDER BY ts, id", args)
    ids = [a["id"] for a in attempts]
    confirmed = {r["attempt_id"]: r["confirmed"] for r in con.execute(
        "SELECT attempt_id, confirmed FROM trace WHERE confirmed != ''")}
    existing = {r["id"] for r in con.execute("SELECT id FROM block")}
    out = {"attempts": len(attempts), "credited": 0, "traces": 0, "unlabelled": 0, "confirmed_kept": 0}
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
            block_id = primary["id"] if primary else None
            con.execute("UPDATE attempt SET block_id = ? WHERE id = ?", (block_id, a["id"]))
            if not a["counts"]:
                continue
            if not block_id:
                out["unlabelled"] += 1
                continue
            touched: set[str] = set()
            if a["verdict"] == "accepted":
                signals = _credit(con, a["slug"], block_id)
                out["credited"] += 1
            else:
                touched |= _forget_recent_failures(con, a["slug"], a["id"], a["ts"])
                found = trace.suspects(con, origin=block_id, slug=a["slug"], symptoms=jload(a["symptoms"], []),
                                       now=a["ts"])
                kept = confirmed.get(a["id"], "")
                kept = kept if kept in existing else ""
                con.execute("INSERT INTO trace (attempt_id, created, origin, suspects, confirmed) VALUES (?,?,?,?,?)",
                            (a["id"], a["ts"], block_id, jdump(found), kept))
                out["traces"] += 1
                if kept:
                    signals = [(kept, FAILURE, "confirmed")]
                    out["confirmed_kept"] += 1
                else:
                    share = sum(s["score"] for s in found) or 1.0
                    signals = [(s["block_id"], round(FAILURE * s["score"] / share, 4), "suspect") for s in found]
            con.executemany("INSERT INTO evidence (attempt_id, block_id, signal, reason) VALUES (?,?,?,?)",
                            [(a["id"], b, signal, reason) for b, signal, reason in signals])
            touched |= {b for b, _, _ in signals}
            _recompute(con, touched, a["ts"])
        out["mastery"] = mastery.rebuild(con, track)
    return out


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
    """For each problem of the track with an attempt that counts: the latest such attempt, {slug: {verdict, ts}}."""
    found = rows(con, "SELECT a.slug, a.verdict, a.ts FROM attempt a WHERE a.track = ? AND a.counts = 1 AND a.id ="
                      " (SELECT x.id FROM attempt x WHERE x.slug = a.slug AND x.counts = 1"
                      "  ORDER BY x.ts DESC, x.id DESC LIMIT 1)", (track,))
    return {r["slug"]: r for r in found}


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
                       " WHERE t.confirmed = '' AND b.track = ? AND a.origin != 'legacy'"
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
    proposition-level graph. {"props": [{"id", "block_id", "kind", "text", "pos"}], "chains": [{"premise",
    "conclusion"}]}; props in block order (level, pos), then by their position in the block. A track without
    authored propositions answers with two empty lists."""
    if not one(con, "SELECT id FROM track WHERE id = ?", (track,)):
        raise NotFound(f"No such track: {track}")
    return {
        "props": rows(con, "SELECT p.id, p.block_id, p.kind, p.text, p.pos FROM prop p JOIN block b ON b.id = p.block_id"
                           " WHERE b.track = ? ORDER BY b.level, b.pos, p.pos, p.id", (track,)),
        "chains": rows(con, "SELECT c.premise, c.conclusion FROM chain c JOIN prop p ON p.id = c.conclusion"
                            " JOIN block b ON b.id = p.block_id WHERE b.track = ? ORDER BY c.conclusion, c.premise",
                       (track,)),
    }


def block_detail(con: sqlite3.Connection, block_id: str) -> dict:
    """The /api/block/{id} payload: the block, its milestone ({"id", "name"}, or None when its track has none),
    its propositions, neighbours, problems and newest evidence."""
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
    b["problems"] = rows(con,
                         "SELECT bp.slug, COALESCE(p.num, 0) AS num, p.title, COALESCE(p.diff, '') AS diff,"
                         " COALESCE(p.premium, 0) AS premium, bp.role, bp.tier, bp.cue, bp.trap,"
                         " COALESCE(p.content, '') != '' AS have"
                         " FROM block_problem bp LEFT JOIN problem p ON p.slug = bp.slug WHERE bp.block_id = ?"
                         " ORDER BY bp.role != 'primary', CASE bp.tier WHEN 'learn' THEN 0 WHEN 'practice' THEN 1 ELSE 2 END,"
                         " bp.pos, bp.slug", (block_id,))
    for p in b["problems"]:
        last = latest.get(p["slug"])
        p["title"] = p["title"] or _title(p["slug"])
        p["have"] = bool(p["have"])
        p["status"] = "unseen" if not last else "accepted" if last["verdict"] == "accepted" else "failed"
        p["last_ts"] = last["ts"] if last else 0

    b["evidence"] = rows(con, "SELECT e.attempt_id, a.ts, a.slug, e.signal, e.reason FROM evidence e"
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
