"""Write the frontend's fixture payloads from the real curriculum.

    uv run python scripts/make_fixtures.py

Reads data/blocks.db READ-ONLY and writes blocks/static/fixtures/
    tracks.json        GET /api/tracks
    graph-sql.json     GET /api/graph?track=sql
    graph-dsa.json     GET /api/graph?track=dsa
    block-sample.json  GET /api/block/sql:S3.2
    trace-sample.json  GET /api/trace/12
    roadmap-sql.json   GET /api/roadmap?track=sql&goal=<the last goal>   (js/fixtures.js cuts it to a nearer goal)
    roadmap-dsa.json   GET /api/roadmap?track=dsa&goal=<the last goal>
in exactly the shapes of docs/CONTRACT.md sections 4, 8 and 10. The curriculum (blocks, edges, chapters, problem sets)
is real; the activity is invented (the database has none while the app is being built): about a third of each track's
blocks get a mastery state, grown from the bottom so the map has a believable learner's edge, and one failed attempt
has a trace. Propositions are invented for the sample block only (authoring is in progress). The roadmaps are
blocks/roadmap.py's own (personal=0), given the graph's invented states and problem statuses that agree with them.
The page uses these files only when its URL has ?fixtures=1. Deterministic: the same database gives the same files.

Milestones: a track's own (the `milestone` table and `block.milestone`) when the database has them, else the first
proposal of scripts/assign_milestones.py for its blocks, so the fixtures always show the milestone UI (the page's
?fixtures=1&milestones=off shows a track without any). Every block of the first REACHED[track] milestones is made
solid, so a reached milestone can be seen too.
"""
from __future__ import annotations

import json
import random
import sqlite3
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(1, str(Path(__file__).resolve().parent.parent))
import assign_milestones  # noqa: E402  (scripts/assign_milestones.py: the first proposal when the database has none)
from blocks import roadmap as roadmaps  # noqa: E402  (the generic roadmap; it only reads the database)

ROOT = Path(__file__).resolve().parent.parent
DB = ROOT / "data" / "blocks.db"
OUT = ROOT / "blocks" / "static" / "fixtures"
NOW = 1795780000.0                      # a fixed "now" so the files do not change from run to run
DAY = 86400.0

SYMPTOMS = {                            # docs/CONTRACT.md section 6, used when the track row has none yet
    "sql": {
        "missing_rows": "fewer rows than expected (entities with no match, or zero-count groups, dropped)",
        "extra_rows": "more distinct rows than expected (a filter is too loose or missing)",
        "duplicate_rows": "a correct row repeated (fan-out, or a missing DISTINCT / GROUP BY)",
        "inflated_aggregate": "right rows, but a count or sum is larger than expected",
        "wrong_values": "right rows and shape, a value differs for another reason",
        "null_vs_value": "NULL where a value (often 0) is expected, or the reverse",
        "rounding": "values differ only in decimals or precision",
        "wrong_order": "the right rows in the wrong order, on a problem that fixes the order",
        "wrong_columns": "column names, count or order differ from the expected header",
        "empty_result": "no rows where rows (or one NULL row) are expected",
        "syntax_error": "the query did not parse",
        "runtime_error": "it parsed but failed",
        "time_limit": "too slow",
        "tie_handling": "differs only in how ties are kept or ranked",
        "date_boundary": "off by one at a date or range boundary",
    },
    "dsa": {
        "wrong_answer": "a wrong result on some case",
        "edge_empty": "wrong or crashing on an empty, single-element or minimal input",
        "time_limit": "too slow: the complexity is too high",
        "memory_limit": "too much memory",
        "runtime_error": "an exception: index, key, recursion depth, type",
        "syntax_error": "it did not parse",
        "off_by_one": "a boundary is one off",
        "overflow_or_precision": "integer or floating-point limits",
    },
}

# The one scripted story (sql): a wrong answer on a "Scaffold keys" problem, most plausibly from the outer join under it.
FORCED = {
    "sql": {
        "sql:S1.1": "solid", "sql:S2.1": "solid", "sql:S3.1": "solid", "sql:S1.2": "solid", "sql:S1.3": "solid",
        "sql:S5.1": "solid", "sql:S2.3": "solid",
        "sql:S2.2": "shaky", "sql:S7.1": "shaky", "sql:S3.2": "shaky",
        "sql:S6.4": "weak", "sql:S6.1": "weak",
    },
    "dsa": {"dsa:D1.0": "solid", "dsa:D1.1": "solid", "dsa:D1.2": "solid", "dsa:D1.4": "solid", "dsa:D1.7": "solid",
            "dsa:D2.2": "solid", "dsa:D3.1": "weak"},     # the first steps of the path held, then a block to review
}
REACHED = {"sql": 1, "dsa": 0}          # how many milestones, from the first, are made entirely solid
# A weak block whose own recommended problems are all solved (failures elsewhere were traced to it): done on the
# roadmap, so the path goes on past it, and listed in `review`.
WEAK_DONE = {"dsa": "dsa:D3.1"}
SAMPLE_BLOCK = "sql:S3.2"
TRACE_ID = 12
TRACE_ORIGIN = "sql:S6.1"
TRACE_SUSPECTS = [   # block, score, relation, weakness, symptom, why
    ("sql:S3.2", 0.44, 0.31, 0.38, 1.0,
     "Directly under the failed block, only shaky, and missing rows is the symptom an inner join in place of an "
     "outer join gives."),
    ("sql:S2.2", 0.27, 0.17, 0.41, 1.0,
     "Two steps down through S3.2: counting rows instead of a right-table column also loses the zero groups."),
    ("sql:S6.1", 0.22, 1.0, 0.69, 0.0,
     "The failed block itself: one pass and two fails so far, so the scaffold may simply not be built yet."),
    ("sql:S7.1", 0.12, 0.24, 0.35, 0.0,
     "The scaffold is a derived table; staging by grain is shaky, though no symptom points here."),
    ("sql:S6.4", 0.05, 0.08, 0.72, 0.0,
     "Only a helper of the failed block, but it is weak."),
]


def rows(con, sql, args=()):
    return [dict(r) for r in con.execute(sql, args)]


def invent_mastery(blocks, edges, forced, rng):
    """{block id: mastery dict} for about a third of the blocks, grown upward from level 0."""
    needs = {}
    for e in edges:
        if e["kind"] == "needs":
            needs.setdefault(e["dst"], []).append(e["src"])
    target = round(len(blocks) / 3)
    state = dict(forced)
    for b in sorted(blocks, key=lambda b: (b["level"], b["pos"])):
        if len(state) >= target:
            break
        if b["id"] in state:
            continue
        under = [state.get(n) for n in needs.get(b["id"], [])]
        if any(s is None for s in under) or rng.random() > 0.8:
            continue                                   # not reachable yet, or simply not tried
        held = all(s == "solid" for s in under)
        r = rng.random()
        state[b["id"]] = ("solid" if r < 0.62 else "shaky" if r < 0.88 else "weak") if held else \
                         ("shaky" if r < 0.5 else "weak")
    out = {}
    for bid, s in state.items():
        if s == "solid":
            p, n_pass, n_fail = rng.uniform(0.8, 0.97), rng.randint(3, 7), rng.randint(0, 1)
        elif s == "shaky":
            p, n_pass, n_fail = rng.uniform(0.5, 0.74), rng.randint(1, 3), rng.randint(1, 2)
        else:
            p, n_pass, n_fail = rng.uniform(0.14, 0.4), rng.randint(0, 1), rng.randint(2, 4)
        out[bid] = {"state": s, "p": round(p, 2), "n_pass": n_pass, "n_fail": n_fail,
                    "last_ts": round(NOW - rng.uniform(0.02, 20) * DAY, 1)}
    return out


def stage(con, track, blocks, edges):
    """(milestones [{id, name, description, bar}] in order, {block id: milestone id}): the track's own when the
    database has them, else the first proposal of scripts/assign_milestones.py; ([], {}) when neither gives any."""
    if con.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'milestone'").fetchone():
        own = rows(con, "SELECT id, name, description, bar FROM milestone WHERE track = ? ORDER BY pos, id", (track["id"],))
        if own:
            return own, {b["id"]: b["milestone"] for b in blocks}
    local = lambda gid: gid.split(":", 1)[1]  # noqa: E731  (a curriculum file names blocks without the track)
    doc = {"track": {"id": track["id"], "name": track["name"], "goal": track["goal"]},
           "blocks": [{"id": local(b["id"]), "weight": b["weight"], "effort": b["effort"]} for b in blocks],
           "edges": [{"from": local(e["src"]), "to": local(e["dst"]), "kind": e["kind"]} for e in edges]}
    try:
        proposal = assign_milestones.propose(doc)
    except ValueError:                                  # no block has a weight: no milestones to show
        return [], {}
    at = {f"{track['id']}:{o['id']}": assign_milestones.IDS[o["milestone"]] for o in proposal["order"]}
    return assign_milestones.milestone_texts(doc["track"]), at


def milestone_stats(milestones, blocks):
    """The /api/graph `milestones`: each with how its blocks stand, computed as blocks/engine.py milestones() does
    (`reached`: every block of this milestone and of every earlier one is solid)."""
    total = sum(b["weight"] for b in blocks)
    out, reached = [], True
    for pos, m in enumerate(milestones):
        mine = [b for b in blocks if b["milestone"] == m["id"]]
        n = {s: sum(1 for b in mine if b["state"] == s) for s in ("solid", "shaky", "weak", "unseen")}
        reached = reached and n["solid"] == len(mine)
        out.append({"id": m["id"], "name": m["name"], "description": m["description"], "bar": m["bar"], "pos": pos,
                    "blocks": len(mine), **n,
                    "share": round(sum(b["weight"] for b in mine) / total, 4) if total else 0.0, "reached": reached})
    return out


def graph(con, track, rng):
    t = rows(con, "SELECT id, name, goal, symptoms FROM track WHERE id = ?", (track,))[0]
    symptoms = json.loads(t["symptoms"] or "{}") or SYMPTOMS.get(track, {})
    chapters = rows(con, "SELECT id, name, pos FROM chapter WHERE track = ? ORDER BY pos", (track,))
    has_ms = any(r["name"] == "milestone" for r in rows(con, "PRAGMA table_info(block)"))   # a database from before milestones has no column
    blocks = rows(con, "SELECT id, code, chapter, name, short, kind, level, effort, weight, pos"
                       + (", milestone" if has_ms else ", '' AS milestone")
                       + " FROM block WHERE track = ? ORDER BY level, pos", (track,))
    edges = rows(con, "SELECT e.src, e.dst, e.kind, e.weight, e.why FROM edge e JOIN block b ON b.id = e.src "
                      "WHERE b.track = ? ORDER BY e.src, e.dst, e.kind", (track,))
    n_prob = {r["block_id"]: r["n"] for r in rows(
        con, "SELECT block_id, COUNT(*) AS n FROM block_problem WHERE role = 'primary' GROUP BY block_id")}
    milestones, at = stage(con, t, blocks, edges)
    forced = dict(FORCED.get(track, {}))
    first = {m["id"] for m in milestones[:REACHED.get(track, 0)]}
    forced.update({b["id"]: "solid" for b in blocks if at.get(b["id"]) in first})
    mastery = invent_mastery(blocks, edges, forced, rng)
    out_blocks = []
    for b in blocks:
        m = mastery.get(b["id"])
        n = n_prob.get(b["id"], 0)
        solved = min(n, m["n_pass"]) if m else 0
        failed = min(n - solved, 1 if m and m["state"] != "solid" and m["n_fail"] else 0)
        out_blocks.append({
            "id": b["id"], "code": b["code"], "chapter": b["chapter"], "milestone": at.get(b["id"], ""),
            "name": b["name"], "short": b["short"],
            "kind": b["kind"], "level": b["level"], "effort": b["effort"], "weight": round(b["weight"], 4),
            "state": m["state"] if m else "unseen", "p": m["p"] if m else 0.5,
            "n_pass": m["n_pass"] if m else 0, "n_fail": m["n_fail"] if m else 0,
            "last_ts": m["last_ts"] if m else 0,
            "n_problems": n, "n_solved": solved, "n_failed": failed,
        })
    return {"track": {"id": t["id"], "name": t["name"], "goal": t["goal"], "symptoms": symptoms},
            "chapters": chapters, "milestones": milestone_stats(milestones, out_blocks), "blocks": out_blocks,
            "edges": edges, "open_traces": []}


def brief(b, **extra):
    return {"id": b["id"], "code": b["code"], "short": b["short"], "name": b["name"], **extra}


def problems_of(con, block_id, role="primary"):
    return rows(con, """
        SELECT bp.slug, COALESCE(p.num, 0) AS num, COALESCE(p.title, bp.slug) AS title, COALESCE(p.diff, 'M') AS diff,
               COALESCE(p.premium, 0) AS premium, bp.tier, bp.cue, bp.trap, p.slug IS NOT NULL AND p.content != '' AS have
        FROM block_problem bp LEFT JOIN problem p ON p.slug = bp.slug
        WHERE bp.block_id = ? AND bp.role = ?
        ORDER BY CASE bp.tier WHEN 'learn' THEN 0 WHEN 'practice' THEN 1 ELSE 2 END, bp.pos, num""", (block_id, role))


def block_sample(con, g):
    by_id = {b["id"]: b for b in g["blocks"]}
    b = by_id[SAMPLE_BLOCK]
    row = rows(con, "SELECT definition, motivation, cues, symptoms FROM block WHERE id = ?", (SAMPLE_BLOCK,))[0]
    chapter = next(c for c in g["chapters"] if c["id"] == b["chapter"])
    p = f"{SAMPLE_BLOCK}/p"
    props = [   # invented: the database has no propositions yet
        {"id": p + "1", "kind": "definition", "from": [], "why": "",
         "text": "A LEFT JOIN B ON c returns every row of A at least once: once per matching row of B, or once with "
                 "every B column NULL when no row of B matches.",
         "example": "SELECT * FROM a LEFT JOIN b ON b.a_id = a.id"},
        {"id": p + "2", "kind": "axiom", "from": [], "why": "", "example": "",
         "text": "ON decides which rows of B match; WHERE runs afterwards on the joined rows."},
        {"id": p + "3", "kind": "derived", "from": [p + "1", "sql:S3.1/p2"], "example": "",
         "text": "An outer join is the inner join plus the unmatched left rows, padded with NULLs.",
         "why": "The matched rows are exactly the inner join's; the definition adds one padded row per left row "
                "with no match."},
        {"id": p + "4", "kind": "derived", "from": [p + "1", "sql:S2.2/p1"],
         "text": "COUNT(b.col) is 0 for an entity with no match, where COUNT(*) is 1.",
         "why": "The padded row exists, so COUNT(*) counts it; its B columns are NULL, and COUNT(col) skips NULLs.",
         "example": "SELECT a.id, COUNT(b.id) FROM a LEFT JOIN b ON b.a_id = a.id GROUP BY a.id"},
        {"id": p + "5", "kind": "derived", "from": [p + "2", p + "3"], "example": "",
         "text": "A condition on B belongs in ON when unmatched entities must stay.",
         "why": "In ON a failed condition only makes the row unmatched, so it is padded and kept; in WHERE the "
                "padded row is tested and dropped."},
        {"id": p + "6", "kind": "trap", "from": [p + "5", "sql:S1.2/p1"],
         "text": "WHERE b.col = 'x' after a LEFT JOIN does not keep every entity: it turns the join back into an "
                 "inner join.",
         "why": "On a padded row b.col is NULL, the test is UNKNOWN, and WHERE drops UNKNOWN like FALSE.",
         "example": "… LEFT JOIN b ON b.a_id = a.id AND b.col = 'x'   -- keeps all of a"},
    ]
    needs, unlocks = [], []
    for e in g["edges"]:
        if e["kind"] == "relates":
            continue
        if e["dst"] == SAMPLE_BLOCK:
            o = by_id[e["src"]]
            needs.append(brief(o, kind=e["kind"], why=e["why"], state=o["state"]))
        elif e["src"] == SAMPLE_BLOCK:
            o = by_id[e["dst"]]
            unlocks.append(brief(o, kind=e["kind"], why=e["why"], state=o["state"]))
    order = {"needs": 0, "helps": 1}
    needs.sort(key=lambda x: order[x["kind"]])
    unlocks.sort(key=lambda x: order[x["kind"]])
    linked = {x["id"] for x in needs + unlocks} | {SAMPLE_BLOCK}
    pool = [x for x in g["blocks"] if x["id"] not in linked and x["chapter"] in ("1", "2", "3", "6", "7")]
    related = [{"id": o["id"], "code": o["code"], "short": o["short"], "score": s, "state": o["state"]}
               for o, s in zip(pool, (0.21, 0.16, 0.12, 0.09, 0.06, 0.04))]

    problems = []
    status = ["accepted", "accepted", "failed", "unseen", "accepted"]
    for i, r in enumerate(problems_of(con, SAMPLE_BLOCK)):
        st = status[i] if i < len(status) and r["tier"] != "cold" else "unseen"
        problems.append({"slug": r["slug"], "num": r["num"], "title": r["title"], "diff": r["diff"],
                         "premium": r["premium"], "role": "primary", "tier": r["tier"], "cue": r["cue"],
                         "trap": r["trap"], "status": st,
                         "last_ts": round(NOW - (i + 1) * 1.7 * DAY, 1) if st != "unseen" else 0,
                         "have": bool(r["have"])})
    for i, r in enumerate(problems_of(con, TRACE_ORIGIN)[:3]):        # problems of the block above also use this one
        problems.append({"slug": r["slug"], "num": r["num"], "title": r["title"], "diff": r["diff"],
                         "premium": r["premium"], "role": "requires", "tier": r["tier"], "cue": "", "trap": "",
                         "status": "failed" if i == 0 else "unseen", "last_ts": round(NOW - 0.2 * DAY, 1) if i == 0 else 0,
                         "have": bool(r["have"])})
    seen = [x for x in problems if x["status"] != "unseen"]
    evidence = [{"attempt_id": 40, "ts": round(NOW - 0.2 * DAY, 1), "slug": seen[-1]["slug"], "signal": -0.4,
                 "reason": "suspect"}]
    for i, x in enumerate(seen[:-1]):
        ok = x["status"] == "accepted"
        evidence.append({"attempt_id": 39 - i, "ts": x["last_ts"], "slug": x["slug"],
                         "signal": 1.0 if ok else -1.0, "reason": "primary_pass" if ok else "confirmed"})
    milestone = next(({"id": m["id"], "name": m["name"]} for m in g["milestones"] if m["id"] == b["milestone"]), None)
    return {
        "id": b["id"], "code": b["code"], "track": "sql", "chapter": b["chapter"], "chapter_name": chapter["name"],
        "milestone": milestone, "name": b["name"], "short": b["short"], "kind": b["kind"],
        "definition": row["definition"],
        "motivation": row["motivation"] or "List every customer with their number of orders, including the "
                                           "customers who never ordered: an inner join silently drops them.",
        "cues": json.loads(row["cues"] or "[]") or ["“for each …” over a population where some members have nothing",
                                                    "the expected output has zeros or NULLs in it",
                                                    "“including those with no …”"],
        "symptoms": json.loads(row["symptoms"] or "[]") or ["missing_rows", "null_vs_value", "inflated_aggregate"],
        "level": b["level"], "effort": b["effort"], "weight": b["weight"],
        "mastery": {k: b[k] for k in ("state", "p", "n_pass", "n_fail", "last_ts")},
        "props": props, "needs": needs, "unlocks": unlocks, "related": related,
        "problems": problems, "evidence": evidence,
    }


def trace_sample(con, g):
    by_id = {b["id"]: b for b in g["blocks"]}
    down = {}
    for e in g["edges"]:
        if e["kind"] in ("needs", "helps"):
            down.setdefault(e["dst"], []).append(e["src"])

    def path(to):                                   # shortest chain origin -> ... -> suspect, walking down
        seen, frontier = {TRACE_ORIGIN: [TRACE_ORIGIN]}, [TRACE_ORIGIN]
        while frontier and to not in seen:
            nxt = []
            for u in frontier:
                for v in down.get(u, []):
                    if v not in seen:
                        seen[v] = seen[u] + [v]
                        nxt.append(v)
            frontier = nxt
        return seen[to]

    prob = problems_of(con, TRACE_ORIGIN)[0]
    suspects = []
    for bid, score, rel, weak, sym, why in TRACE_SUSPECTS:
        o = by_id[bid]
        suspects.append({"block_id": bid, "code": o["code"], "short": o["short"], "name": o["name"],
                         "state": o["state"], "score": score, "relation": rel, "weakness": weak, "symptom": sym,
                         "why": why, "path": path(bid)})
    ts = round(NOW - 0.2 * DAY, 1)
    return {"id": TRACE_ID, "created": ts, "origin": TRACE_ORIGIN, "confirmed": "",
            "attempt": {"id": 40, "slug": prob["slug"], "title": prob["title"], "num": prob["num"],
                        "verdict": "wrong", "origin": "run_local", "symptoms": ["missing_rows"], "ts": ts},
            "suspects": suspects, "ai": None}


def _status(state: str, tier: str, i: int, rng: random.Random) -> str:
    """An invented status for the i-th recommended problem of a tier, agreeing with the block's invented state."""
    if state == "solid":
        return "accepted" if tier == "learn" or rng.random() < 0.55 else "unseen"
    if state == "shaky":
        if tier == "learn":
            return "accepted" if i == 0 else rng.choice(("accepted", "failed", "unseen"))
        return "accepted" if rng.random() < 0.3 else "unseen"
    if state == "weak":
        return "failed" if tier == "learn" and i == 0 else "unseen"
    return "unseen"


def roadmap_fixture(con, track: str, g: dict) -> dict:
    """The /api/roadmap payload of the whole path (the last goal) with the personal fields: blocks/roadmap.py's
    generic roadmap, the graph fixture's invented states, problem statuses that agree with them, and `done`, `open`,
    `reached`, `solid`, `next`, `review` and the totals worked out as blocks/roadmap.py does. (A database without
    milestones gives one stage, as the server does, whatever milestones the graph fixture was given.)"""
    full = roadmaps.roadmap(con, track, goal=None, personal=False)        # personal=0: the last goal, the whole path
    rng = random.Random(f"roadmap-{track}")
    by_id = {b["id"]: b for b in g["blocks"]}
    reached = {m["id"]: bool(m["reached"]) for m in g["milestones"]}
    state = lambda bid: by_id.get(bid, {}).get("state", "unseen")  # noqa: E731
    for s in full["stages"]:
        m = s["milestone"]
        m["reached"] = reached.get(m["id"], False)
        for b in s["blocks"]:
            st = state(b["id"])
            b["state"], b["p"] = st, by_id.get(b["id"], {}).get("p", 0.5)
            for tier in ("learn", "practice"):
                for i, p in enumerate(b["problems"][tier]):
                    p["status"] = "accepted" if b["id"] == WEAK_DONE.get(track) else _status(st, tier, i, rng)
            rec = b["problems"]["learn"] + b["problems"]["practice"]
            b["open"] = st != "solid" and all(state(f"{track}:{n}") == "solid" for n in b["needs"])
            b["done"] = st == "solid" or (bool(rec) and all(p["status"] == "accepted" for p in rec))
        for p in s["checkpoint"]:
            p["status"] = "accepted" if m["reached"] else "unseen"
        s["solid"] = sum(b["state"] == "solid" for b in s["blocks"])
    for goal in full["goals"]:
        goal["reached"] = reached.get(goal["id"], False)
    path = [b for s in full["stages"] for b in s["blocks"]]
    here = next((b for b in path if not b["done"]), None)
    full["next"] = None
    if here:
        todo = [p for p in here["problems"]["learn"] + here["problems"]["practice"] if p["status"] != "accepted"]
        full["next"] = {"block_id": here["id"], "code": here["code"], "short": here["short"], "step": here["step"],
                        "slug": todo[0]["slug"] if todo else None, "pool": todo[0]["pool"] if todo else None,
                        "why": ("the first block on the path with a recommended problem not solved yet" if todo else
                                "the first block on the path not done yet; it has no problems: read its propositions")}
    upto = here["step"] if here else len(path) + 1
    full["review"] = [b["code"] for b in path if b["step"] < upto and b["state"] == "weak"][:8]
    full["personal"] = True
    full["totals"].update(solid=sum(b["state"] == "solid" for b in path), done=sum(b["done"] for b in path))
    return full


def main() -> None:
    con = sqlite3.connect(f"file:{DB}?mode=ro", uri=True)          # read-only: nothing is ever written to the database
    con.row_factory = sqlite3.Row
    OUT.mkdir(parents=True, exist_ok=True)
    graphs = {t: graph(con, t, random.Random(f"blocks-{t}")) for t in ("sql", "dsa")}
    trace = trace_sample(con, graphs["sql"])
    graphs["sql"]["open_traces"] = [{"id": trace["id"], "attempt_id": trace["attempt"]["id"], "origin": trace["origin"],
                                     "slug": trace["attempt"]["slug"], "ts": trace["created"],
                                     "top": trace["suspects"][0]["block_id"]}]
    tracks = []
    for t, g in graphs.items():
        n = con.execute("SELECT COUNT(*) FROM problem WHERE track = ?", (t,)).fetchone()[0]
        labelled = con.execute("SELECT COUNT(DISTINCT bp.slug) FROM block_problem bp JOIN block b ON b.id = bp.block_id "
                               "WHERE b.track = ? AND bp.role = 'primary'", (t,)).fetchone()[0]
        states = {s: sum(1 for b in g["blocks"] if b["state"] == s) for s in ("solid", "shaky", "weak", "unseen")}
        ms = g["milestones"]
        tracks.append({"id": t, "name": g["track"]["name"], "goal": g["track"]["goal"], "blocks": len(g["blocks"]),
                       "problems": n, "labelled": labelled, "states": states,
                       "milestone": {"reached": next((m["id"] for m in reversed(ms) if m["reached"]), None),
                                     "next": next((m["id"] for m in ms if not m["reached"]), None)}})
    for g in graphs.values():
        for b in g["blocks"]:
            b.pop("pos", None)
    files = {"tracks.json": tracks, "graph-sql.json": graphs["sql"], "graph-dsa.json": graphs["dsa"],
             "block-sample.json": block_sample(con, graphs["sql"]), "trace-sample.json": trace,
             "roadmap-sql.json": roadmap_fixture(con, "sql", graphs["sql"]),
             "roadmap-dsa.json": roadmap_fixture(con, "dsa", graphs["dsa"])}
    for name, payload in files.items():
        (OUT / name).write_text(json.dumps(payload, ensure_ascii=False, indent=1) + "\n")
        print(f"{name:20} {len(json.dumps(payload)):>8} bytes")
    for t in tracks:
        print(t["id"], t["blocks"], "blocks", len(graphs[t["id"]]["edges"]), "edges", t["states"], "milestones",
              " ".join(f"{m['id']}:{m['solid']}/{m['blocks']}{'+' if m['reached'] else ''}" for m in graphs[t["id"]]["milestones"]))
        r = files[f"roadmap-{t['id']}.json"]
        print("  roadmap", r["goal"], r["totals"], "next", (r["next"] or {}).get("code"), "review", r["review"])


if __name__ == "__main__":
    main()
