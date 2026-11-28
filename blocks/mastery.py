"""Mastery of a block: a pure function of its evidence rows, in the order they came. Recomputed from scratch, never
incremented.

Newest first, each evidence row weighs |signal| * DECAY ** (the summed |signal| of the rows newer than it): a clean
solve's worth of newer evidence leaves older evidence DECAY of its weight, a small implied pass much less; rows with
the same ts do not age each other. With P the summed weight of the positive rows and N of the negative ones,
p = (1 + P) / (2 + P + N): 0.5 with no evidence, pulled toward 1 by passes and toward 0 by failures. `solid` also
needs PROOF_COUNT independent solves of the block's own problems.

Why the order of the evidence and not its age: on the owner's history no calendar fading predicted the next sitting
better than none, and a half-life turned a weak block shaky, and a solid one shaky, by time alone
(data/work/calibration.md). Time alone changes nothing here; the passing of time is the climb's business: its `due`
asks for a check when the newest independent solve is old. A side effect: a stored mastery row stays exact between
writes.
"""
from __future__ import annotations

import itertools
import sqlite3
import time

DECAY = 0.8               # each unit of newer evidence (a clean solve's worth) leaves older evidence this much weight
SOLID_P = 0.70            # p at or above this, with PROOF_COUNT proofs, is `solid`
WEAK_P = 0.45             # p below this is `weak`
UNSEEN_P = 0.5            # p of a block with no evidence
PROOF_REASON = "primary_pass"   # the evidence that counts as proof: an independent solve of one of its own problems
PROOF_COUNT = 2           # proofs a block needs before it can be `solid`


def estimate(evidence: list[tuple[float, str, float]], now: float) -> dict:
    """Mastery from evidence rows (signal, reason, attempt ts): {state, p, n_pass, n_fail, last_ts}.

    Newest first, a row weighs |signal| * DECAY ** (the summed |signal| of the rows newer than it); rows with the
    same ts are simultaneous and do not age each other. With P the summed weight of the positive rows and N of the
    negative ones, p = (1 + P) / (2 + P + N). `solid`: p >= SOLID_P and at least PROOF_COUNT rows with reason
    PROOF_REASON; `weak`: p < WEAK_P; else `shaky`. Time alone changes nothing: `now` is kept for the callers, and
    the passing of time is the climb's business (`due`), not the standing's."""
    if not evidence:
        return {"state": "unseen", "p": UNSEEN_P, "n_pass": 0, "n_fail": 0, "last_ts": 0.0}
    pos = neg = newer = 0.0
    n_pass = n_fail = proofs = 0
    for _, same_ts in itertools.groupby(sorted(evidence, key=lambda r: -r[2]), key=lambda r: r[2]):
        group = list(same_ts)
        factor = DECAY ** newer
        for signal, reason, _ in group:
            if signal > 0:
                pos += signal * factor
                n_pass += 1
                proofs += reason == PROOF_REASON
            elif signal < 0:
                neg += -signal * factor
                n_fail += 1
        newer += sum(abs(signal) for signal, _, _ in group)
    p = (1 + pos) / (2 + pos + neg)
    if p >= SOLID_P and proofs >= PROOF_COUNT:
        state = "solid"
    elif p < WEAK_P:
        state = "weak"
    else:
        state = "shaky"
    return {"state": state, "p": round(p, 4), "n_pass": n_pass, "n_fail": n_fail,
            "last_ts": max(ts for _, _, ts in evidence)}


def compute(con: sqlite3.Connection, block_id: str, now: float | None = None, before: float | None = None) -> dict:
    """The block's mastery from its evidence rows. With `before` (a time), only the evidence of attempts made before
    it counts: the block as it stood just before an attempt, whatever was recorded since. Reads only."""
    found = con.execute("SELECT e.signal, e.reason, a.ts FROM evidence e JOIN attempt a ON a.id = e.attempt_id"
                        " WHERE e.block_id = ? AND (? IS NULL OR a.ts < ?)", (block_id, before, before)).fetchall()
    return estimate([tuple(r) for r in found], time.time() if now is None else now)


def recompute(con: sqlite3.Connection, block_id: str, now: float | None = None) -> dict | None:
    """Recompute the block's `mastery` row (no row for a block without evidence). Returns
    {block_id, state, p, was} when the row changed, else None. Does not commit."""
    now = time.time() if now is None else now
    old = con.execute("SELECT state, p, n_pass, n_fail, last_ts FROM mastery WHERE block_id = ?", (block_id,)).fetchone()
    new = compute(con, block_id, now)
    if new["state"] == "unseen":
        if old is None:
            return None
        con.execute("DELETE FROM mastery WHERE block_id = ?", (block_id,))
    else:
        if old is not None and dict(old) == new:
            return None
        con.execute("INSERT OR REPLACE INTO mastery (block_id, state, p, n_pass, n_fail, last_ts, updated)"
                    " VALUES (?, ?, ?, ?, ?, ?, ?)",
                    (block_id, new["state"], new["p"], new["n_pass"], new["n_fail"], new["last_ts"], now))
    return {"block_id": block_id, "state": new["state"], "p": new["p"], "was": old["state"] if old else "unseen"}


def rebuild(con: sqlite3.Connection, track: str | None = None, now: float | None = None) -> int:
    """Replace every `mastery` row of one track (or of all) from the evidence. Rows of blocks that no longer exist
    go too. Returns the rows written. Does not commit."""
    now = time.time() if now is None else now
    in_curriculum = "SELECT DISTINCT e.block_id FROM evidence e JOIN block b ON b.id = e.block_id"
    if track is None:
        con.execute("DELETE FROM mastery")
        found = con.execute(in_curriculum)
    else:
        con.execute("DELETE FROM mastery WHERE block_id NOT IN (SELECT id FROM block WHERE track != ?)", (track,))
        found = con.execute(in_curriculum + " WHERE b.track = ?", (track,))
    block_ids = [r["block_id"] for r in found]
    for block_id in block_ids:
        recompute(con, block_id, now)
    return len(block_ids)
