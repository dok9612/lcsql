"""Compile a first curriculum.json for a track from the lc app's prerequisite map (structure only: blocks, edges,
problem labels; no propositions). Usage: uv run python scripts/bootstrap_from_lc.py sql|dsa

This is the mechanical starting point. The authored curriculum (propositions, cues, symptoms, every problem labelled)
replaces it; see template/TEMPLATE.md.
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import config, curriculum  # noqa: E402

track = sys.argv[1] if len(sys.argv) > 1 else "sql"
m = json.loads((config.LC_REPO / "data" / f"{track}-prereq-map.json").read_text())
cov_path = config.LC_REPO / (".coverage-sql.json" if track == "sql" else ".coverage.json")
cov = json.loads(cov_path.read_text()) if cov_path.exists() else {}
micro = {x["id"]: x for x in cov.get("micro", [])} if isinstance(cov.get("micro"), list) else (cov.get("micro") or {})
micro = {("D" + k if k[:1].isdigit() else k): v for k, v in micro.items()}

techs = m["techniques"]
# Block ids must start with a letter and hold only letters, digits and dots: '8.1' -> 'D8.1', 'NEW:5:sqrt ...' -> 'D5.x1'.
_new: dict[str, int] = {}


def bid(raw: str) -> str:
    if re.fullmatch(r"[A-Za-z][A-Za-z0-9.]*", raw):
        return raw
    if raw[0].isdigit():
        return "D" + raw
    mm = re.match(r"NEW:(\d+):", raw)
    ch = mm.group(1) if mm else "0"
    if raw not in _idmap:
        _new[ch] = _new.get(ch, 0) + 1
        _idmap[raw] = f"D{ch}.x{_new[ch]}"
    return _idmap[raw]


_idmap: dict[str, str] = {}
for t in techs:
    t["lc_id"] = t["id"]
    t["id"] = bid(t["id"])
    for k in ("needs", "helps", "evidence"):
        for n in t.get(k, []) or []:
            n["id"] = bid(n["id"])
ids = {t["id"] for t in techs}
chapters, seen = [], set()
for t in techs:
    if t["chapter"] not in seen:
        seen.add(t["chapter"])
        chapters.append({"id": str(t["chapter"]), "name": re.sub(r"^Ch \d+ · ", "", t.get("chapter_name") or str(t["chapter"]))})

max_share = max((t.get("share6_pct") or 0) for t in techs) or 1
blocks, edges = [], []
for t in techs:
    needs = [n for n in t.get("needs", []) if n["id"] in ids]
    blocks.append({
        "id": t["id"], "chapter": str(t["chapter"]), "name": t["name"],
        "short": (t.get("short") or t["name"])[:20], "kind": "derived" if needs else "foundation",
        "definition": t.get("definition") or t["name"], "effort": int(t.get("effort") or 2),
        "weight": round((t.get("share6_pct") or 0) / max_share, 4),
    })
    ev = {e["id"]: e.get("also_required_frac") for e in t.get("evidence", [])}
    for n in needs:
        edges.append({"from": n["id"], "to": t["id"], "kind": "needs", "why": n.get("why") or "prerequisite",
                      "weight": 1.0, "evidence": ev.get(n["id"])})
    for h in t.get("helps", []):
        if h["id"] in ids and h["id"] not in {n["id"] for n in needs}:
            edges.append({"from": h["id"], "to": t["id"], "kind": "helps", "why": h.get("why") or "makes it easier",
                          "weight": 0.4, "evidence": ev.get(h["id"])})

problems = []
pm = cov.get("problem_micro") or {}
for slug, tid in sorted(pm.items()):
    tid = bid(tid) if isinstance(tid, str) else tid
    if tid not in ids:
        continue
    mi = micro.get(tid, {})
    tier = "learn" if slug in (mi.get("learn") or []) else "cold" if slug in (mi.get("cold") or []) else "practice"
    problems.append({"slug": slug, "primary": tid, "tier": tier})

doc = {
    "format": 1,
    "track": {"id": track, "name": {"sql": "SQL", "dsa": "DSA"}[track],
              "goal": {"sql": "Solve any LeetCode SQL problem by deriving the query, and explain its grain, joins, NULLs and ties.",
                       "dsa": "Solve an unseen LeetCode medium by recognising its technique and deriving the solution."}[track],
              "context": f"Bootstrapped from lc's {track}-prereq-map.json ({len(techs)} techniques) and coverage labels ({len(problems)} problems).",
              "lang": config.TRACK_LANG[track], "symptoms": {}},
    "chapters": chapters, "blocks": blocks, "edges": edges, "problems": problems,
}
errs = curriculum.validate(doc)
if errs:
    print("\n".join(errs))
    sys.exit(1)
out = curriculum.path_for(track)
if out.exists() and "--force" not in sys.argv:
    prev = json.loads(out.read_text())
    if prev.get("milestones") or any(b.get("props") for b in prev.get("blocks", [])):
        print(f"{out} is an authored curriculum (it has milestones or propositions); not overwriting it. "
              "Pass --force to replace it with the bootstrap anyway.")
        sys.exit(1)
out.parent.mkdir(parents=True, exist_ok=True)
out.write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
print(f"{out}: {len(blocks)} blocks, {len(edges)} edges, {len(problems)} problems")
