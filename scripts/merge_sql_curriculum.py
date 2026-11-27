"""Merge the SQL authors' work into curricula/sql/curriculum.json.

Inputs (data/work/): sql-author-{A..E}.json (blocks, edges into them), sql-relabel.json (the final problem labels),
sql-premise-map.json (optional: {"<block>?: claim": "<prop id>" | null}, written by the premise resolver).
Cross-group premises the authors could not know are written as "<block id>?: <claim>". This script lists the
unresolved ones in data/work/sql-placeholders.json; with a premise map it replaces them (a null drops the premise).

Usage: uv run python scripts/merge_sql_curriculum.py [--write]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import config, curriculum  # noqa: E402

WORK = config.DATA / "work"
GROUPS = "ABCDE"
CHAPTERS = [
    ("1", "Selecting, filtering, NULL"), ("2", "Grouping and aggregation"), ("3", "Joins and missing matches"),
    ("4", "Self-joins"), ("5", "Conditional logic and metrics"), ("6", "Joins + aggregates without fan-out"),
    ("7", "Staged queries: subqueries, CTEs, recursion"), ("8", "Dates and first-event reasoning"), ("9", "Text"),
    ("10", "Set operations and reshaping"), ("11", "Ranking"), ("12", "Ordered windows"),
    ("14", "Modifying data and routines"), ("15", "Series, sessions, percentiles, growth"),
]
SYMPTOMS = {
    "missing_rows": "fewer rows than expected (entities with no match, or zero-count groups, dropped)",
    "extra_rows": "more distinct rows than expected (a filter is too loose or missing)",
    "duplicate_rows": "a correct row repeated (fan-out, or a missing DISTINCT / GROUP BY)",
    "inflated_aggregate": "right rows, but a count or sum is larger than expected (a join multiplied rows before aggregating)",
    "wrong_values": "right rows and shape, a value differs for another reason",
    "null_vs_value": "NULL where a value (often 0) is expected, or the reverse",
    "rounding": "values differ only in decimals or precision (ROUND, integer division)",
    "wrong_order": "the right rows in the wrong order, on a problem that fixes the order",
    "wrong_columns": "column names, count or order differ from the expected header",
    "empty_result": "no rows where rows (or one NULL row) are expected",
    "syntax_error": "the query did not parse",
    "runtime_error": "it parsed but failed: unknown column or function, invalid use of an aggregate or window",
    "time_limit": "too slow",
    "tie_handling": "differs only in how ties are kept or ranked",
    "date_boundary": "off by one at a date or range boundary",
}
PLACEHOLDER = re.compile(r"^(S\d+\.\d+)\?:\s*(.+)$", re.S)


def chapter_key(block_id: str) -> tuple[int, int]:
    a, b = block_id[1:].split(".")
    return int(a), int(b)


def main() -> int:
    blocks, edges, notes, unverified = [], [], [], []
    for g in GROUPS:
        f = WORK / f"sql-author-{g}.json"
        if not f.exists():
            print(f"missing {f.name}")
            continue
        d = json.loads(f.read_text())
        for b in d["blocks"]:
            b.pop("problems", None)
            blocks.append(b)
        edges.extend(d.get("edges", []))
        notes.extend(f"[{g}] {n}" for n in d.get("notes", []))
        unverified.extend(d.get("unverified", []))
    blocks.sort(key=lambda b: chapter_key(b["id"]))
    ids = {b["id"] for b in blocks}

    # edges: unique per (from, to, kind); a needs edge beats helps beats relates for the same pair
    rank = {"needs": 0, "helps": 1, "relates": 2}
    best: dict[tuple[str, str], dict] = {}
    for e in edges:
        if e["from"] not in ids or e["to"] not in ids or e["from"] == e["to"]:
            print(f"dropped edge {e['from']} -> {e['to']} ({e['kind']}): unknown block")
            continue
        k = (e["from"], e["to"])
        rk = (e["to"], e["from"])
        if e["kind"] == "relates" and rk in best:
            continue
        if k not in best or rank[e["kind"]] < rank[best[k]["kind"]]:
            best[k] = e
    edges = sorted(best.values(), key=lambda e: (chapter_key(e["to"]), rank[e["kind"]], chapter_key(e["from"])))
    for e in edges:
        if e.get("evidence") is None:
            e.pop("evidence", None)

    # premises
    pmap_file = WORK / "sql-premise-map.json"
    pmap = json.loads(pmap_file.read_text()) if pmap_file.exists() else {}
    prop_ids = {p["id"] for b in blocks for p in b.get("props", [])}
    pending: list[dict] = []
    for b in blocks:
        for p in b.get("props", []):
            out = []
            for q in p.get("from", []):
                if q in prop_ids:
                    out.append(q)
                    continue
                m = PLACEHOLDER.match(q)
                if q in pmap:
                    if pmap[q] and pmap[q] in prop_ids and pmap[q] not in out and pmap[q] != p["id"]:
                        out.append(pmap[q])
                elif m:
                    pending.append({"placeholder": q, "block": m.group(1), "claim": m.group(2), "used_by": p["id"]})
                    out.append(q)
                else:
                    print(f"{p['id']}: unknown premise {q!r}")
            if "from" in p:
                p["from"] = out
            if p["kind"] in ("derived", "trap") and not p.get("from") and not pending:
                print(f"{p['id']}: {p['kind']} left with no premises")
    (WORK / "sql-placeholders.json").write_text(json.dumps(pending, indent=1, ensure_ascii=False))

    labels_file = WORK / "sql-relabel.json"
    problems = []
    if labels_file.exists():
        for r in json.loads(labels_file.read_text()):
            pr = {"slug": r["slug"], "primary": r["primary"], "tier": r.get("tier", "practice")}
            if r.get("requires"):
                pr["requires"] = [x for x in r["requires"] if x in ids and x != r["primary"]]
            if r.get("cue"):
                pr["cue"] = r["cue"]
            if r.get("trap"):
                pr["trap"] = r["trap"]
            problems.append(pr)

    # evidence: the measured share of a block's own problems that also require the lower block (3+ problems)
    own: dict[str, list[dict]] = {}
    for pr in problems:
        own.setdefault(pr["primary"], []).append(pr)
    for e in edges:
        mine = own.get(e["to"], [])
        if e["kind"] != "relates" and len(mine) >= 3:
            e["evidence"] = round(sum(e["from"] in pr.get("requires", []) for pr in mine) / len(mine), 3)
        else:
            e.pop("evidence", None)
        e.setdefault("weight", {"needs": 1.0, "helps": 0.4, "relates": 0.25}[e["kind"]])

    # weight: the block's share of six-month interview asks (the sum over its own problems, from the lc app's
    # data), relative to the largest block
    try:
        from blocks import importer
        with importer._open_readonly(config.LC_REPO / "data" / "lc.db") as lc:
            w6 = {r["slug"]: r["w6"] for r in lc.execute("SELECT slug, w6 FROM problems WHERE track = 'sql'")}
        share = {b: sum(w6.get(pr["slug"], 0) for pr in prs) for b, prs in own.items()}
        top = max(share.values(), default=0) or 1
        for b in blocks:
            b["weight"] = round(share.get(b["id"], 0) / top, 4)
    except (OSError, ImportError) as ex:
        print(f"weights kept as authored (lc.db not readable: {ex})")

    doc = {
        "format": 1,
        "track": {
            "id": "sql", "name": "SQL",
            "goal": "Solve any LeetCode SQL problem in MySQL by deriving the query, and explain its grain, join "
                    "cardinality, NULL handling and ties.",
            "context": f"All {len(problems)} LeetCode Database problems (read and labelled with their crux), the lc app's "
                       "twice-adjudicated prerequisite map of SQL techniques, and its six-month interview ask shares.",
            "lang": "mysql", "symptoms": SYMPTOMS,
        },
        "chapters": [{"id": c, "name": n} for c, n in CHAPTERS if any(b["chapter"] == c for b in blocks)],
        "blocks": blocks, "edges": edges, "problems": problems,
    }
    print(f"\n{len(blocks)} blocks, {sum(len(b.get('props', [])) for b in blocks)} props, {len(edges)} edges, "
          f"{len(problems)} problems, {len(pending)} unresolved premises, {len(unverified)} unverified props")
    if pending:
        print("unresolved premises listed in data/work/sql-placeholders.json; not validating yet")
        return 0
    errs = curriculum.validate(doc)
    print(f"\n{len(errs)} validation errors")
    for e in errs[:60]:
        print("  " + e)
    warns = curriculum.lint(doc) if hasattr(curriculum, "lint") else []
    print(f"{len(warns)} lint warnings")
    for w in warns[:80]:
        print("  " + w)
    (WORK / "sql-author-notes.md").write_text("\n".join(f"- {n}" for n in notes) + "\n\nUnverified (MySQL-specific, not executed):\n"
                                             + "\n".join(f"- {u}" for u in unverified) + "\n")
    if "--write" in sys.argv and not errs:
        out = curriculum.path_for("sql")
        out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {out}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
