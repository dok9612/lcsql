"""Merge the PostgreSQL port of the SQL curriculum into one curriculum file.

The sibling of merge_sql_curriculum.py (the MySQL merge), for the files of the PostgreSQL port. Inputs, all in
data/work/:

  pg-author-{A..E}.json  the porters' blocks (with their propositions), the edges into them, `changed`, `notes`;
                         B's file also holds `s77_map` ({"S7.7/pN": "S4.4/pM" | null}), where each proposition of
                         the dropped block S7.7 went
  pg-premise-map.json    {"S4.4?: <claim>": "<prop id>" | null}: the porters' placeholder premises, resolved
  pg-merge-edits.json    the merger's edits, applied in order before anything else (see `apply_edits`); the
                         porters' files are left as they wrote them
  pg-relabel.json        the PostgreSQL problem labels (edited by the `label` edits)
  pg-milestones.json     optional: {"milestones": [...], "blocks": {"<block id>": "<milestone id>"}}

Weights come from interview asks: for each block the sum, over the problems it is primary of, of the six-month
ask share w6 (the lc app's lc.db, read through a private copy), relative to the largest block. A block none of
whose problems has a six-month ask gets the same sum over all-time ask shares wa instead, relative to the largest
all-time sum, so that both measures share the 0..1 range: recent asks decide wherever there are any, and no block
that was ever asked weighs 0. lc.db has no wa column; wa is read from the catalog lc.db was loaded from
(~/Projects/lc/seed/coverage-sql.json), whose w6 is identical to lc.db's.

Usage: uv run python scripts/merge_pg_curriculum.py [--out PATH] [--write]
       uv run python scripts/merge_pg_curriculum.py --after-verify [--out PATH] [--write]
Without --write it validates, lints and prints the counts. With --write it writes the merged file to --out
(default curricula/sql/curriculum.json).

The whole build is three steps: this script with --write; then `uv run python scripts/apply_verify.py sql --glob
'sqlpg-verify-*.json' --write` (the independent verifiers' corrections of proposition texts and examples); then
this script with --after-verify --write, which applies the `after_verify` list of pg-merge-edits.json to the file
as it stands: the propositions where a verifier's text fix and one of the merger's edits meet.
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
DROPPED = {"S7.7"}
CHAPTERS = [
    ("1", "Selecting, filtering, NULL"), ("2", "Grouping and aggregation"), ("3", "Joins and missing matches"),
    ("4", "Self-joins and recursive walks"), ("5", "Conditional logic and metrics"),
    ("6", "Joins + aggregates without fan-out"), ("7", "Staged queries: subqueries and CTEs"),
    ("8", "Dates and first-event reasoning"), ("9", "Text"), ("10", "Set operations and reshaping"),
    ("11", "Ranking"), ("12", "Ordered windows"), ("14", "Modifying data and routines"),
    ("15", "Series, sessions, percentiles, growth"),
]
SYMPTOMS = {                                            # docs/CONTRACT.md section 6, the judge's vocabulary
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
GOAL = ("Solve any LeetCode SQL problem in PostgreSQL by deriving the query, and explain its grain, join "
        "cardinality, NULL handling and ties.")
PLACEHOLDER = re.compile(r"^(S\d+\.\d+)\?:\s*(.+)$", re.S)
RANK = {"needs": 0, "helps": 1, "relates": 2}
WEIGHT = {"needs": 1.0, "helps": 0.4, "relates": 0.25}
TIER = {"learn": 0, "practice": 1, "cold": 2}
PROP_KEYS = ("id", "kind", "text", "from", "why", "example")


def chapter_key(block_id: str) -> tuple[int, int]:
    a, b = block_id[1:].split(".")
    return int(a), int(b)


def arg(name: str) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else None


def _one(items: list, what: str) -> int:
    if len(items) != 1:
        raise SystemExit(f"edit: {what} matches {len(items)} items, not exactly one")
    return items[0]


def apply_edits(blocks: list[dict], edges: list[dict], labels: list[dict], edits: list[dict]) -> list[str]:
    """Apply the merger's edits in order. Every edit names exactly one target, or the merge stops. Operations:
    prop (set / unset fields of a proposition), add_prop (into a block, after a given proposition),
    remove_prop, block (set fields of a block), edge (set fields of the edge from/to/kind), add_edge,
    remove_edge, label (set fields of the label of a slug). Returns one line per edit."""
    done: list[str] = []
    by_block = {b["id"]: b for b in blocks}
    for e in edits:
        op = e["op"]
        if op in ("prop", "remove_prop"):
            b = by_block[e["id"].split("/")[0]]
            k = _one([n for n, p in enumerate(b["props"]) if p["id"] == e["id"]], e["id"])
            if op == "remove_prop":
                b["props"].pop(k)
            else:
                p = b["props"][k]
                p.update(e.get("set", {}))
                for f in e.get("unset", []):
                    p.pop(f, None)
                b["props"][k] = {f: p[f] for f in PROP_KEYS if f in p}
            done.append(f"{op} {e['id']}")
        elif op == "add_prop":
            b = by_block[e["block"]]
            if any(p["id"] == e["prop"]["id"] for p in b["props"]):
                raise SystemExit(f"edit: {e['prop']['id']} exists already")
            k = _one([n for n, p in enumerate(b["props"]) if p["id"] == e["after"]], e["after"]) + 1
            b["props"].insert(k, {f: e["prop"][f] for f in PROP_KEYS if f in e["prop"]})
            done.append(f"add_prop {e['prop']['id']}")
        elif op == "block":
            by_block[e["id"]].update(e["set"])
            done.append(f"block {e['id']}: {', '.join(e['set'])}")
        elif op in ("edge", "remove_edge"):
            k = _one([n for n, x in enumerate(edges) if (x["from"], x["to"], x["kind"]) == (e["from"], e["to"], e["kind"])],
                     f"edge {e['from']} -> {e['to']} ({e['kind']})")
            if op == "remove_edge":
                edges.pop(k)
            else:
                edges[k].update(e["set"])
            done.append(f"{op} {e['from']} -> {e['to']} ({e['kind']})")
        elif op == "add_edge":
            x = e["edge"]
            if any((y["from"], y["to"]) in ((x["from"], x["to"]), (x["to"], x["from"])) for y in edges):
                raise SystemExit(f"edit: an edge between {x['from']} and {x['to']} exists already")
            edges.append(dict(x))
            done.append(f"add_edge {x['from']} -> {x['to']} ({x['kind']})")
        elif op == "label":
            k = _one([n for n, x in enumerate(labels) if x["slug"] == e["slug"]], e["slug"])
            labels[k].update(e["set"])
            done.append(f"label {e['slug']}: {', '.join(e['set'])}")
        else:
            raise SystemExit(f"edit: unknown op {op!r}")
    return done


def ask_shares() -> tuple[dict[str, float], dict[str, float]]:
    """(w6, wa) per problem slug: six-month shares from lc.db, all-time shares from the lc app's catalog."""
    from blocks import importer
    with importer._open_readonly(config.LC_REPO / "data" / "lc.db") as lc:
        cols = {r[1] for r in lc.execute("PRAGMA table_info(problems)")}
        rows = lc.execute("SELECT slug, w6" + (", wa" if "wa" in cols else "") + " FROM problems WHERE track = 'sql'")
        w6, wa = {}, {}
        for r in rows:
            w6[r["slug"]] = float(r["w6"] or 0)
            if "wa" in cols:
                wa[r["slug"]] = float(r["wa"] or 0)
    if not wa:
        cat = json.loads((config.LC_REPO / "seed" / "coverage-sql.json").read_text())["problems"]
        wa = {s: float(p.get("wa") or 0) for s, p in cat.items()}
        differ = [s for s, p in cat.items() if abs(float(p.get("w6") or 0) - w6.get(s, 0.0)) > 1e-9]
        if differ:
            print(f"note: the catalog's w6 differs from lc.db for {len(differ)} problems: {differ[:5]}")
    return w6, wa


def report(doc: dict) -> list[str]:
    errs = curriculum.validate(doc)
    print(f"{len(errs)} validation errors")
    for e in errs[:80]:
        print("  " + e)
    warns = curriculum.lint_rules(doc)
    print(f"{len(warns)} lint warnings")
    for rule, w in warns[:120]:
        print(f"  [{rule}] {w}")
    return errs


def after_verify() -> int:
    """Apply the `after_verify` edits to the curriculum file as it stands (after apply_verify.py)."""
    out = Path(arg("--out") or curriculum.path_for("sql"))
    doc = curriculum.read(out)
    edits = json.loads((WORK / "pg-merge-edits.json").read_text()).get("after_verify", [])
    for line in apply_edits(doc["blocks"], doc["edges"], doc["problems"], edits):
        print("  after verify:", line)
    errs = report(doc)
    if "--write" in sys.argv and not errs:
        out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {out}")
    return 1 if errs else 0


def main() -> int:
    if "--after-verify" in sys.argv:
        return after_verify()
    blocks, edges, notes = [], [], []
    s77: dict[str, str | None] = {}
    for g in GROUPS:
        d = json.loads((WORK / f"pg-author-{g}.json").read_text())
        for b in d["blocks"]:
            b.pop("problems", None)
            b.pop("milestone", None)
            blocks.append(b)
        edges.extend(d.get("edges", []))
        notes.extend(f"[{g}] {n}" for n in d.get("notes", []))
        s77.update(d.get("s77_map") or {})
    blocks.sort(key=lambda b: chapter_key(b["id"]))
    labels = json.loads((WORK / "pg-relabel.json").read_text())
    edits_file = WORK / "pg-merge-edits.json"
    edits = json.loads(edits_file.read_text())["edits"] if edits_file.exists() else []
    for line in apply_edits(blocks, edges, labels, edits):
        print("  edit:", line)
    ids = {b["id"] for b in blocks}
    assert not ids & DROPPED, "a dropped block is still authored"

    # edges: unique per pair; a needs beats a helps beats a relates; nothing touching an unknown block
    best: dict[tuple[str, str], dict] = {}
    for e in edges:
        if e["from"] not in ids or e["to"] not in ids or e["from"] == e["to"]:
            print(f"dropped edge {e['from']} -> {e['to']} ({e['kind']}): unknown block")
            continue
        k, rk = (e["from"], e["to"]), (e["to"], e["from"])
        if e["kind"] == "relates" and rk in best:
            continue
        if k not in best or RANK[e["kind"]] < RANK[best[k]["kind"]]:
            best[k] = e
    edges = sorted(best.values(), key=lambda e: (chapter_key(e["to"]), RANK[e["kind"]], chapter_key(e["from"])))
    has_need = {e["to"] for e in edges if e["kind"] == "needs"}
    for b in blocks:
        b["kind"] = "derived" if b["id"] in has_need else "foundation"

    # premises: placeholders through the premise map, S7.7 ids through B's s77_map
    pmap = json.loads((WORK / "pg-premise-map.json").read_text())
    prop_ids = {p["id"] for b in blocks for p in b.get("props", [])}
    pending, resolved = [], 0
    for b in blocks:
        for p in b.get("props", []):
            out: list[str] = []
            for q in p.get("from", []):
                target = q
                if q in pmap:
                    target, resolved = pmap[q], resolved + 1
                elif q.split("/")[0] in DROPPED:
                    target, resolved = s77.get(q), resolved + 1
                elif q not in prop_ids:
                    pending.append(f"{p['id']}: unknown premise {q!r}")
                    continue
                if target and target not in prop_ids:
                    pending.append(f"{p['id']}: premise {q!r} maps to {target}, which does not exist")
                elif target and target != p["id"] and target not in out:
                    out.append(target)
            if "from" in p:
                p["from"] = out
    for line in pending:
        print(line)

    # problems: the labels as edited; requires only real other blocks; learn, practice, cold (stable otherwise)
    problems = []
    for r in labels:
        pr = {"slug": r["slug"], "primary": r["primary"],
              "requires": [x for x in r.get("requires", []) if x in ids and x != r["primary"]],
              "tier": r.get("tier", "practice")}
        for f in ("cue", "trap"):
            if r.get(f):
                pr[f] = r[f]
        problems.append(pr)
    problems.sort(key=lambda pr: TIER[pr["tier"]])
    own: dict[str, list[dict]] = {}
    for pr in problems:
        own.setdefault(pr["primary"], []).append(pr)

    # evidence: the measured share of a block's own problems that also require the lower block (3 or more problems)
    for e in edges:
        mine = own.get(e["to"], [])
        if e["kind"] != "relates" and len(mine) >= 3:
            e["evidence"] = round(sum(e["from"] in pr.get("requires", []) for pr in mine) / len(mine), 3)
        else:
            e.pop("evidence", None)
        e["weight"] = e.get("weight", WEIGHT[e["kind"]])

    # weights from asks
    w6, wa = ask_shares()
    s6 = {b["id"]: sum(w6.get(pr["slug"], 0.0) for pr in own.get(b["id"], [])) for b in blocks}
    sa = {b["id"]: sum(wa.get(pr["slug"], 0.0) for pr in own.get(b["id"], [])) for b in blocks}
    top6, topa = max(s6.values()) or 1.0, max(sa.values()) or 1.0
    fallback = []
    for b in blocks:
        if s6[b["id"]] > 0:
            b["weight"] = round(s6[b["id"]] / top6, 4)
        else:
            b["weight"] = round(sa[b["id"]] / topa, 4)
            fallback.append(b["id"])

    # milestones, when they have been decided
    ms_file = WORK / "pg-milestones.json"
    milestones = None
    if ms_file.exists():
        ms = json.loads(ms_file.read_text())
        milestones = ms["milestones"]
        placed = []
        for b in blocks:
            m = ms["blocks"].get(b["id"])
            placed.append({k: v for k, v in b.items() if k != "milestone"})
            if m:
                out = {}
                for k, v in placed[-1].items():
                    out[k] = v
                    if k == "chapter":
                        out["milestone"] = m
                placed[-1] = out
        blocks = placed

    n_props = sum(len(b.get("props", [])) for b in blocks)
    kinds: dict[str, int] = {}
    for b in blocks:
        for p in b.get("props", []):
            kinds[p["kind"]] = kinds.get(p["kind"], 0) + 1
    ekinds = {k: sum(e["kind"] == k for e in edges) for k in RANK}
    tiers = {t: sum(pr["tier"] == t for pr in problems) for t in TIER}
    context = (
        "PostgreSQL port (2026-11-27) of the SQL curriculum compiled the same day for MySQL. Sources: all "
        f"{len(problems)} LeetCode Database problems, read and labelled with the crux of their PostgreSQL solution "
        "(data/work/pg-relabel.json and pg-relabel-log.md; 316 of them offer PostgreSQL on LeetCode, the 7 that do not "
        "keep their MySQL labels); the lc app's twice-adjudicated prerequisite map of SQL techniques; its interview ask "
        "shares (15 companies' LeetCode lists, pulled 2026-10-28). Blocks ported in place by five porters, every example "
        "executed on PostgreSQL 18 using nothing newer than PostgreSQL 14; the MySQL block that made rows by recursion "
        "was dropped and absorbed by S4.4 (recursive walk), since a series is generate_series here (S15.1), and its "
        "id is retired. Floor: none beyond reading a table "
        "schema; the bottom blocks are S1.1 (row filter) and S9.3 (string functions). Out of scope: database design, "
        "indexes and performance tuning beyond a time limit. Weights: a block's share of six-month asks over the "
        "problems it is primary of, relative to the largest block; for the "
        f"{len(fallback)} blocks none of whose problems has a six-month ask, the share of all-time asks relative to "
        "the largest all-time block (7 of them have no asks at all and weigh 0). Evidence: the share of a block's "
        "primary problems that list the lower block in requires, measured where a block has 3 or more problems. "
        f"Counts: {len(blocks)} blocks, {n_props} propositions, {len(edges)} edges ({ekinds['needs']} needs, "
        f"{ekinds['helps']} helps, {ekinds['relates']} relates), {len(problems)} problems ({tiers['learn']} learn, "
        f"{tiers['practice']} practice, {tiers['cold']} cold). The lc app's map this track started from (179 problems, "
        "68 techniques) had 97.8% agreement on primary (kappa 0.977) and kappa 0.855 on links before adjudication. "
        "Every proposition was then checked by one of five independent verifiers on PostgreSQL 18 "
        "(data/work/sqlpg-verify-{A..E}.json); their corrections of texts and examples are applied by "
        "scripts/apply_verify.py, those to propositions the merge dropped are carried into the propositions that now "
        "state the claim, and where a correction met a merge edit both are kept. Merge decisions: "
        "data/work/pg-merge-log.md."
    )
    if milestones:
        context += (" Milestones: first proposed by scripts/assign_milestones.py from weight, effort and needs, then "
                    "placed by judgement against each bar, with the owner's list of the 41 most-asked problems as the "
                    "reference for m2 (data/work/pg-merge-log.md lists every move).")
    doc = {"format": 1,
           "track": {"id": "sql", "name": "SQL", "goal": GOAL, "context": context, "lang": "postgresql",
                     "symptoms": SYMPTOMS},
           "chapters": [{"id": c, "name": n} for c, n in CHAPTERS if any(b["chapter"] == c for b in blocks)]}
    if milestones:
        doc["milestones"] = milestones
    doc.update({"blocks": blocks, "edges": edges, "problems": problems})

    print(f"\n{len(blocks)} blocks, {n_props} props {kinds}, {len(edges)} edges {ekinds}, {len(problems)} problems "
          f"{tiers}; {resolved} placeholder or S7.7 premises resolved, {len(pending)} unknown premises; weights from "
          f"all-time asks for {len(fallback)} blocks: {' '.join(fallback)}")
    errs = report(doc)
    if "--write" in sys.argv and not errs and not pending:
        out = Path(arg("--out") or curriculum.path_for("sql"))
        out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {out}")
    return 1 if errs or pending else 0


if __name__ == "__main__":
    sys.exit(main())
