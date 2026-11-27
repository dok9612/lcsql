"""Apply the verifiers' corrections (data/work/<track>-verify-*.json) to curricula/<track>/curriculum.json.

A finding with verdict wrong / imprecise / example_wrong and a fix replaces the proposition's text and/or example.
`unsure` findings are only listed.
Usage: uv run python scripts/apply_verify.py sql [--glob 'sqlpg-verify-*.json'] [--write]
(--glob picks the findings files in data/work; the default is '<track>-verify-*.json'.)
"""
from __future__ import annotations

import json
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import config, curriculum  # noqa: E402

args = sys.argv[1:]
pattern = args[args.index("--glob") + 1] if "--glob" in args else None
track = next((a for i, a in enumerate(args) if not a.startswith("-") and (i == 0 or args[i - 1] != "--glob")), "sql")
pattern = pattern or f"{track}-verify-*.json"
path = curriculum.path_for(track)
doc = curriculum.read(path)
props = {p["id"]: p for b in doc["blocks"] for p in b.get("props", [])}

findings: list[dict] = []
for f in sorted((config.DATA / "work").glob(pattern)):
    part = json.loads(f.read_text())
    print(f"{f.name}: {len(part)} checked, {dict(Counter(x['verdict'] for x in part))}")
    findings.extend(part)

applied = 0
for x in findings:
    if x["verdict"] == "ok":
        continue
    p = props.get(x["id"])
    if not p:
        print(f"  ? {x['id']}: not in the curriculum")
        continue
    if x["verdict"] == "unsure":
        print(f"  unsure {x['id']} ({x.get('confidence')}): {x.get('finding', '')[:160]}")
        continue
    changed = []
    if x.get("fix_text") and x["fix_text"] != p["text"]:
        p["text"] = x["fix_text"]
        changed.append("text")
    if x.get("fix_example") and x["fix_example"] != p.get("example", ""):
        p["example"] = x["fix_example"]
        changed.append("example")
    print(f"  {x['verdict']} {x['id']} -> {', '.join(changed) or 'NO FIX GIVEN'}: {x.get('finding', '')[:160]}")
    applied += bool(changed)

errs = curriculum.validate(doc)
print(f"\n{applied} propositions corrected; {len(errs)} validation errors after the change")
for e in errs[:20]:
    print("  " + e)
if "--write" in sys.argv and not errs:
    path.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    print(f"wrote {path}")
