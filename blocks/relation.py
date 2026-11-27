"""Relatedness of blocks: personalized PageRank on the block graph.

The walk restarts at one block and steps *down*, from a block to what it uses (an edge src -> dst is walked from
dst to src; `relates` is walked both ways). The mass that settles on another block says how much the start block
leans on it. No model, no tokens: it is computed once per curriculum load into `relation`.
"""
from __future__ import annotations

import sqlite3

DAMPING = 0.55            # share of the mass that takes another step; the rest restarts. Low, so mass stays near the start.
TOP_K = 12                # relations stored per block
TOLERANCE = 1e-10         # stop when one more step moves less mass than this
MAX_ITERATIONS = 100


def walk(con: sqlite3.Connection, track: str) -> dict[str, dict[str, float]]:
    """The downward walk of a track: {block: {block it uses: probability of stepping there}}.

    A step's weight is edge.weight, multiplied by (0.5 + edge.evidence) where the link was measured."""
    out: dict[str, dict[str, float]] = {r["id"]: {} for r in con.execute("SELECT id FROM block WHERE track = ?", (track,))}
    edges = con.execute("SELECT e.src, e.dst, e.kind, e.weight, e.evidence FROM edge e JOIN block b ON b.id = e.dst"
                        " WHERE b.track = ?", (track,))
    for e in edges:
        weight = e["weight"] * (1.0 if e["evidence"] is None else 0.5 + e["evidence"])
        if weight <= 0:
            continue
        steps = [(e["dst"], e["src"])]
        if e["kind"] == "relates":
            steps.append((e["src"], e["dst"]))
        for upper, lower in steps:
            out[upper][lower] = out[upper].get(lower, 0.0) + weight
    for steps_from in out.values():
        total = sum(steps_from.values())
        for lower in steps_from:
            steps_from[lower] /= total
    return out


def pagerank(out: dict[str, dict[str, float]], start: str) -> dict[str, float]:
    """Where a walk that keeps restarting at `start` spends its time: {block: mass}, summing to 1, `start` included.

    A block with nothing under it sends the walk back to `start`."""
    mass = {start: 1.0}
    for _ in range(MAX_ITERATIONS):
        nxt = {start: 1.0 - DAMPING}
        for block, m in mass.items():
            steps = out.get(block)
            if not steps:
                nxt[start] += DAMPING * m
                continue
            for lower, prob in steps.items():
                nxt[lower] = nxt.get(lower, 0.0) + DAMPING * m * prob
        moved = sum(abs(nxt.get(b, 0.0) - mass.get(b, 0.0)) for b in nxt.keys() | mass.keys())
        mass = nxt
        if moved < TOLERANCE:
            break
    return mass


def scores(con: sqlite3.Connection, start: str) -> dict[str, float]:
    """The full score vector for one start block (the mass on the start block included)."""
    row = con.execute("SELECT track FROM block WHERE id = ?", (start,)).fetchone()
    if row is None:
        raise LookupError(f"No such block: {start}")
    return pagerank(walk(con, row["track"]), start)


def rebuild(con: sqlite3.Connection, track: str | None = None) -> int:
    """Replace the `relation` rows of one track (or of all): the TOP_K closest blocks per block. Rows of blocks that
    no longer exist go too. Returns the rows written. Does not commit."""
    if track is None:
        con.execute("DELETE FROM relation")
        tracks = [r["id"] for r in con.execute("SELECT id FROM track ORDER BY id")]
    else:
        con.execute("DELETE FROM relation WHERE a NOT IN (SELECT id FROM block WHERE track != ?)", (track,))
        tracks = [track]
    written = 0
    for t in tracks:
        out = walk(con, t)
        for a in out:
            mass = pagerank(out, a)
            best = sorted(((s, b) for b, s in mass.items() if b != a and s > 0), key=lambda x: (-x[0], x[1]))[:TOP_K]
            con.executemany("INSERT INTO relation (a, b, score) VALUES (?, ?, ?)", [(a, b, s) for s, b in best])
            written += len(best)
    return written
