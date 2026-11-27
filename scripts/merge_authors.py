"""Merge authors' block files into a track's curriculum file.

The base file (default curricula/<track>/curriculum.json: the layout) gives the track, milestones, chapters,
problems and each block's layout fields (chapter, milestone, effort, weight). The authors' files
(data/work/<glob>) give each block's content (name, short, definition, motivation, cues, symptoms, props) and the
edges into it. Premises written as "<block id>?: <claim>" are resolved through data/work/<track>-premise-map.json
({placeholder: prop id | null}); the unresolved ones are listed in data/work/<track>-placeholders.json, and the
file is only validated once there are none.

Usage: uv run python scripts/merge_authors.py dsa --authors 'dsa-author-*.json' [--base FILE] [--write]
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import config, curriculum  # noqa: E402

WORK = config.DATA / "work"
PLACEHOLDER = re.compile(r"^([A-Za-z][A-Za-z0-9.]*)\?:\s*(.+)$", re.S)
CONTENT = ("name", "short", "definition", "motivation", "cues", "symptoms", "props")
RANK = {"needs": 0, "helps": 1, "relates": 2}
WEIGHT = {"needs": 1.0, "helps": 0.4, "relates": 0.25}


def arg(name: str, default: str | None = None) -> str | None:
    return sys.argv[sys.argv.index(name) + 1] if name in sys.argv else default


def main() -> int:
    track = sys.argv[1] if len(sys.argv) > 1 and not sys.argv[1].startswith("-") else "dsa"
    base_path = Path(arg("--base") or curriculum.path_for(track))
    pattern = arg("--authors", f"{track}-author-*.json")
    doc = curriculum.read(base_path)
    layout = {b["id"]: b for b in doc["blocks"]}

    authored: dict[str, dict] = {}
    author_edges: list[dict] = []
    notes: list[str] = []
    unverified: list[str] = []
    for f in sorted(WORK.glob(pattern)):
        d = json.loads(f.read_text())
        for b in d["blocks"]:
            if b["id"] not in layout:
                print(f"{f.name}: block {b['id']} is not in the layout; skipped")
                continue
            authored[b["id"]] = b
        author_edges.extend(d.get("edges", []))
        notes.extend(f"[{f.stem}] {n}" for n in d.get("notes", []))
        unverified.extend(d.get("unverified", []))
        print(f"{f.name}: {len(d['blocks'])} blocks")

    blocks = []
    for b in doc["blocks"]:
        merged = dict(b)
        a = authored.get(b["id"])
        if a:
            for k in CONTENT:
                if a.get(k):
                    merged[k] = a[k]
        blocks.append(merged)
    missing = [b["id"] for b in doc["blocks"] if b["id"] not in authored]

    # Edges into an authored block come from its author; the layout's edges stay for the others.
    edges = [e for e in doc["edges"] if e["to"] not in authored] + author_edges
    best: dict[tuple[str, str], dict] = {}
    for e in edges:
        if e["from"] not in layout or e["to"] not in layout or e["from"] == e["to"]:
            print(f"dropped edge {e['from']} -> {e['to']} ({e['kind']}): unknown block")
            continue
        k, rk = (e["from"], e["to"]), (e["to"], e["from"])
        if e["kind"] == "relates" and rk in best:
            continue
        if k not in best or RANK[e["kind"]] < RANK[best[k]["kind"]]:
            best[k] = e
    edges = sorted(best.values(), key=lambda e: (e["to"], RANK[e["kind"]], e["from"]))
    for e in edges:
        e.setdefault("weight", WEIGHT[e["kind"]])
        if e.get("evidence") is None:
            e.pop("evidence", None)
    has_need = {e["to"] for e in edges if e["kind"] == "needs"}
    for b in blocks:
        b["kind"] = "derived" if b["id"] in has_need else "foundation"

    pmap_file = WORK / f"{track}-premise-map.json"
    pmap = json.loads(pmap_file.read_text()) if pmap_file.exists() else {}
    prop_ids = {p["id"] for b in blocks for p in b.get("props", [])}
    pending: list[dict] = []
    for b in blocks:
        for p in b.get("props", []):
            out = []
            for q in p.get("from", []):
                if q in prop_ids:
                    out.append(q)
                elif q in pmap:
                    if pmap[q] and pmap[q] in prop_ids and pmap[q] not in out and pmap[q] != p["id"]:
                        out.append(pmap[q])
                elif (m := PLACEHOLDER.match(q)):
                    pending.append({"placeholder": q, "block": m.group(1), "claim": m.group(2), "used_by": p["id"]})
                    out.append(q)
                else:
                    print(f"{p['id']}: unknown premise {q!r}")
            if "from" in p:
                p["from"] = out
    (WORK / f"{track}-placeholders.json").write_text(json.dumps(pending, indent=1, ensure_ascii=False))

    doc = dict(doc, blocks=blocks, edges=edges)
    print(f"\n{len(blocks)} blocks ({len(authored)} authored, {len(missing)} not: {' '.join(missing[:20])}), "
          f"{sum(len(b.get('props', [])) for b in blocks)} props, {len(edges)} edges, {len(doc.get('problems', []))} "
          f"problems, {len(pending)} unresolved premises, {len(unverified)} unverified props")
    (WORK / f"{track}-author-notes.md").write_text("\n".join(f"- {n}" for n in notes) + "\n\nUnverified:\n"
                                                + "\n".join(f"- {u}" for u in unverified) + "\n")
    if pending:
        print(f"unresolved premises listed in data/work/{track}-placeholders.json; not validating yet")
        return 0
    errs = curriculum.validate(doc)
    print(f"{len(errs)} validation errors")
    for e in errs[:60]:
        print("  " + e)
    warns = curriculum.lint(doc)
    print(f"{len(warns)} lint warnings")
    for w in warns[:80]:
        print("  " + w)
    if "--write" in sys.argv and not errs:
        out = curriculum.path_for(track)
        out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
        print(f"wrote {out}")
    return 1 if errs else 0


if __name__ == "__main__":
    sys.exit(main())
