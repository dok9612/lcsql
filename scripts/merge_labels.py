"""Merge the surveyors' label shards (data/labels/<track>-*.json) into data/labels/<track>-merged.json and print
what the block architect has to decide: disagreements with existing labels, proposed blocks grouped by name,
blocks with no problems. Usage: uv run python scripts/merge_labels.py sql
"""
from __future__ import annotations

import json
import sys
from collections import Counter, defaultdict
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import config, curriculum  # noqa: E402

track = sys.argv[1] if len(sys.argv) > 1 else "sql"
labels_dir = config.DATA / "labels"
doc = curriculum.read(curriculum.path_for(track))
block_ids = {b["id"] for b in doc["blocks"]}
existing = {p["slug"]: p["primary"] for p in doc.get("problems", [])}

rows: list[dict] = []
for f in sorted(labels_dir.glob(f"{track}-[0-9]*.json")):
    part = json.loads(f.read_text())
    print(f"{f.name}: {len(part)}")
    rows.extend(part)

slugs = Counter(r["slug"] for r in rows)
dups = [s for s, n in slugs.items() if n > 1]
bad = [r["slug"] for r in rows if r["primary"] not in block_ids or any(x not in block_ids for x in r.get("requires", []))]
print(f"\n{len(rows)} labels, {len(dups)} duplicate slugs, {len(bad)} with unknown block ids {bad[:5]}")

changed = [(r["slug"], existing[r["slug"]], r["primary"], r.get("disagree", "")) for r in rows
           if r["slug"] in existing and existing[r["slug"]] != r["primary"]]
print(f"\n== {len(changed)} labels differ from the existing primary ==")
for s, old, new, why in changed:
    print(f"  {s}: {old} -> {new}  | {why}")

proposed: dict[str, list[dict]] = defaultdict(list)
for r in rows:
    if r.get("proposed_block"):
        proposed[r["proposed_block"].get("name", "?").strip()].append(r)
print(f"\n== {len(proposed)} proposed blocks ==")
for name, rs in sorted(proposed.items(), key=lambda kv: -len(kv[1])):
    pb = rs[0]["proposed_block"]
    print(f"\n  {name}  (ch {pb.get('chapter')}, needs {pb.get('needs')}) x{len(rs)}")
    print(f"    def: {pb.get('definition')}")
    print(f"    why: {pb.get('why')}")
    print("    problems: " + ", ".join(f"{r['num']}:{r['slug']}->{r['primary']}" for r in rs))

per_block = Counter(r["primary"] for r in rows)
print("\n== problems per block (primary) ==")
for b in doc["blocks"]:
    print(f"  {b['id']:7} {per_block.get(b['id'], 0):3}  {b['short']}")
print("\n== tiers ==", dict(Counter(r["tier"] for r in rows)))
print("== symptoms ==", dict(Counter(s for r in rows for s in r.get("symptoms", []))))
low = sorted((r for r in rows if r.get("confidence", 1) < 0.6), key=lambda r: r["confidence"])
print(f"== {len(low)} low-confidence ==", [(r["slug"], r["primary"], r["confidence"]) for r in low][:40])

(labels_dir / f"{track}-merged.json").write_text(json.dumps(rows, indent=1, ensure_ascii=False))
