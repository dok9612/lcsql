"""Mastery of a block: a pure function of its evidence rows and their age. Recomputed from scratch, never incremented.

Each evidence row weighs |signal| * 0.5 ** (age in days / HALF_LIFE_DAYS). With P the summed weight of the positive
rows and N of the negative ones, p = (1 + P) / (2 + P + N): 0.5 with no evidence, pulled toward 1 by passes and
toward 0 by failures, with old evidence fading.
"""
from __future__ import annotations

import sqlite3
import time

HALF_LIFE_DAYS = 30.0     # evidence this old counts half
SOLID_P = 0.70            # p at or above this, with a pass on one of the block's own problems, is `solid`
WEAK_P = 0.45             # p below this is `weak`
UNSEEN_P = 0.5            # p of a block with no evidence
PROOF_REASON = "primary_pass"   # the evidence a block needs before it can be `solid`


def estimate(evidence: list[tuple[float, str, float]], now: float) -> dict:
    """Mastery from evidence rows (signal, reason, attempt ts): {state, p, n_pass, n_fail, last_ts}."""
    if not evidence:
        return {"state": "unseen", "p": UNSEEN_P, "n_pass": 0, "n_fail": 0, "last_ts": 0.0}
    pos = neg = 0.0
    n_pass = n_fail = 0
    proven = False
    for signal, reason, ts in evidence:
        weight = abs(signal) * 0.5 ** (max(0.0, now - ts) / 86400 / HALF_LIFE_DAYS)
        if signal > 0:
            pos += weight
            n_pass += 1
            proven = proven or reason == PROOF_REASON
        elif signal < 0:
            neg += weight
            n_fail += 1
    p = (1 + pos) / (2 + pos + neg)
    if p >= SOLID_P and proven:
        state = "solid"
    elif p < WEAK_P:
        state = "weak"
    else:
        state = "shaky"
    return {"state": state, "p": round(p, 4), "n_pass": n_pass, "n_fail": n_fail,
            "last_ts": max(ts for _, _, ts in evidence)}


def compute(con: sqlite3.Connection, block_id: str, now: float | None = None) -> dict:
    """The block's mastery as of `now`, from its evidence rows. Reads only."""
    found = con.execute("SELECT e.signal, e.reason, a.ts FROM evidence e JOIN attempt a ON a.id = e.attempt_id"
                        " WHERE e.block_id = ?", (block_id,)).fetchall()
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
