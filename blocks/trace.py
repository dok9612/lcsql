"""Trace: for one failed attempt, the earlier blocks the failure most plausibly comes from.

A suspect's score is relation (how much the failed block leans on it) x weakness (how unproven it is) x symptom
(whether the failure's signature points at it). Every number and every sentence comes from the database; no model.
"""
from __future__ import annotations

import heapq
import sqlite3

from . import mastery, relation
from .db import jload

REQUIRES_FLOOR = 0.10     # least relation of a block the problem itself requires: a strong direct prerequisite's
UNSEEN_WEAKNESS = 0.6     # weakness of a block with no evidence (a block with evidence: 1 - p)
SYMPTOM_BOOST = 1.5       # symptom = 1 + SYMPTOM_BOOST * share of the attempt's symptoms the block lists
MAX_SUSPECTS = 6
MIN_SCORE = 0.03          # a suspect below this share of the blame is dropped


def below(con: sqlite3.Connection, track: str) -> dict[str, dict[str, dict]]:
    """The track's needs / helps links, read downward: {block: {block it uses: {kind, why, weight}}}. Where two
    links join the same pair, the stronger one is kept."""
    down: dict[str, dict[str, dict]] = {}
    edges = con.execute("SELECT e.src, e.dst, e.kind, e.why, e.weight FROM edge e JOIN block b ON b.id = e.dst"
                        " WHERE b.track = ? AND e.kind IN ('needs', 'helps') AND e.weight > 0", (track,))
    for e in edges:
        links = down.setdefault(e["dst"], {})
        if e["src"] not in links or e["weight"] > links[e["src"]]["weight"]:
            links[e["src"]] = {"kind": e["kind"], "why": e["why"], "weight": e["weight"]}
    return down


def strongest_paths(down: dict[str, dict[str, dict]], origin: str) -> dict[str, list[str]]:
    """For every block reachable downward from `origin` (itself included), the chain origin .. block with the
    largest product of edge weights; among equals, the shortest. Edge weights are at most 1."""
    paths: dict[str, list[str]] = {}
    heap: list[tuple[float, int, list[str]]] = [(-1.0, 0, [origin])]
    while heap:
        neg_strength, hops, path = heapq.heappop(heap)
        block = path[-1]
        if block in paths:
            continue
        paths[block] = path
        for lower, link in down.get(block, {}).items():
            if lower not in paths:
                heapq.heappush(heap, (neg_strength * min(link["weight"], 1.0), hops + 1, path + [lower]))
    return paths


def explain(code: dict[str, str], path: list[str], link: dict | None, required: bool, matched: list[str],
            record: dict) -> str:
    """The sentence shown with a suspect: how it is linked to the failed block, which symptoms point at it, and
    the learner's record on it."""
    parts = []
    if len(path) == 1:
        parts.append("The failed problem belongs to this block.")
    if required:
        parts.append("The problem requires it.")
    if link:
        verb = "needs it" if link["kind"] == "needs" else "is easier with it"
        reason = link["why"].strip().rstrip(".")
        parts.append(f"{code[path[-2]]} {verb}: {reason}." if reason else f"{code[path[-2]]} {verb}.")
    if matched:
        parts.append("It matches " + ", ".join(f"`{s}`" for s in matched) + ".")
    if record["state"] == "unseen":
        parts.append("You have no record on it yet.")
    else:
        parts.append(f"Your record on it: {record['n_pass']} passed, {record['n_fail']} failed.")
    return " ".join(parts)


def suspects(con: sqlite3.Connection, *, origin: str, slug: str, symptoms: list[str],
             now: float | None = None) -> list[dict]:
    """Ranked suspects for a failed attempt on `slug`, whose primary block is `origin`:
    [{block_id, score, relation, weakness, symptom, why, path}], best first. Reads only.

    Candidates are the origin, the blocks the problem requires, and every block reachable downward from the origin
    through needs / helps. Scores are normalised to sum to 1 over the candidates; the best MAX_SUSPECTS with at
    least MIN_SCORE are kept (always at least the best one)."""
    row = con.execute("SELECT track FROM block WHERE id = ?", (origin,)).fetchone()
    if row is None:
        raise LookupError(f"No such block: {origin}")
    blocks = {r["id"]: r for r in con.execute("SELECT id, code, symptoms FROM block WHERE track = ?", (row["track"],))}
    code = {b: r["code"] for b, r in blocks.items()}
    down = below(con, row["track"])
    paths = strongest_paths(down, origin)
    required = {r["block_id"] for r in con.execute(
        "SELECT block_id FROM block_problem WHERE slug = ? AND role = 'requires'", (slug,))} & blocks.keys()
    mass = relation.scores(con, origin)

    found = []
    for block_id in paths.keys() | required:
        path = paths.get(block_id, [origin, block_id])      # required but not below the origin: the problem is the link
        link = down.get(path[-2], {}).get(block_id) if len(path) > 1 else None
        record = mastery.compute(con, block_id, now)
        rel = mass.get(block_id, 0.0)
        if block_id in required:
            rel = max(rel, REQUIRES_FLOOR)
        weakness = UNSEEN_WEAKNESS if record["state"] == "unseen" else 1 - record["p"]
        listed = set(jload(blocks[block_id]["symptoms"], []))
        matched = [s for s in symptoms if s in listed]
        symptom = 1 + SYMPTOM_BOOST * len(matched) / len(symptoms) if symptoms else 1.0
        found.append({"block_id": block_id, "score": rel * weakness * symptom, "relation": round(rel, 4),
                      "weakness": round(weakness, 4), "symptom": round(symptom, 4),
                      "why": explain(code, path, link, block_id in required, matched, record), "path": path})

    total = sum(s["score"] for s in found)                  # > 0: the origin holds mass and no block has p = 1
    for s in found:
        s["score"] = round(s["score"] / total, 4)
    found.sort(key=lambda s: (-s["score"], len(s["path"]), s["block_id"]))
    return [s for i, s in enumerate(found[:MAX_SUSPECTS]) if i == 0 or s["score"] >= MIN_SCORE]
