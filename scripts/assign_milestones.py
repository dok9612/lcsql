"""A first proposal for a curriculum's milestones, computed from block weights, efforts and `needs` links.

  uv run python scripts/assign_milestones.py <track> [--file PATH] [--cuts 0.30,0.62,0.87] [--verbose] [--write]

It reads curricula/<track>/curriculum.json (or --file) and prints, per milestone, its blocks, its share of the
total weight, the cumulative share, the summed effort and the block codes. With --write it stores the four
milestones of docs/CONTRACT.md section 8 (`milestones`, each with a description and a `bar`) and every block's
`milestone` in the file. It is deterministic: the same file and cuts give the same proposal.

The method, in the order it runs:

1. Order. A block's weight is its share of what the goal asks for (for sql and dsa: of interview asks), relative
   to the other blocks. Repeatedly take, among the weighted blocks not yet placed, the one with the most weight
   gained per unit of effort, where both the weight and the effort count the block together with every
   prerequisite (through `needs`) that is not placed yet. Place those prerequisites first, then the block.
2. Cut. Walk that order adding up each block's share of the total weight. A block goes to m1 while the running
   share (taken at the middle of the block) is within the first cut, to m2 up to the second, to m3 up to the
   third, and to m4 after that. Default cuts 0.30, 0.62, 0.87: m1 holds about 30% of the weight, m1 + m2 about 62%,
   m1 to m3 about 87%.
3. Repair. Every block is pulled to the earliest milestone of the blocks that need it, so that no block needs a
   block of a later milestone. A block with no weight starts in m4 and is pulled the same way: it lands where its
   dependents need it, and stays in m4 when nothing needs it.

This is a proposal, not a decision. It knows weights and links; it does not know what a milestone's `bar` demands.
Run it, read the table, then move blocks by judgement (edit `"milestone"` on the block; a block's prerequisites
must stay in the same or an earlier milestone) and rewrite each `bar` so that a learner can test themselves
against it. Check the result with `uv run python -m blocks.curriculum lint <file>`.
"""
from __future__ import annotations

import argparse
import json
import sys
import textwrap
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import curriculum  # noqa: E402

DEFAULT_CUTS = (0.30, 0.62, 0.87)
IDS = ("m1", "m2", "m3", "m4")
NAMES = ("Fundamentals", "Screening", "Fair chance", "Confident")

# The four milestones of docs/CONTRACT.md section 8, worded per track: (description, bar). A `bar` is what the
# learner can do when the milestone is reached, concretely enough to test themselves against.
TEXTS: dict[str, tuple[tuple[str, str], ...]] = {
    "dsa": (
        ("The base everything else stands on: the basic data structures, the linear and recursive moves the later "
         "patterns are built from, and reading a complexity off the code. Easy problems fall out.",
         "Given an unseen LeetCode Easy, you get Accepted within 15 minutes by the second submit and state its time "
         "and space complexity."),
        ("You pass an online assessment or a phone screen: the patterns asked most often.",
         "Given three unseen Mediums from the most-asked patterns, you get at least two Accepted within 30 minutes "
         "each, having named the technique from the statement's cues before writing any code."),
        ("A fair chance in an onsite loop at a strong company: almost every common Medium.",
         "Across four unseen Mediums drawn from any block of m1 to m3, you solve at least three in 25 minutes each "
         "while explaining the derivation aloud, and you state the complexity and one input that breaks the naive "
         "version."),
        ("Confident at FAANG / Anthropic level: the hard and rare patterns too, proven on unseen problems.",
         "You pass the cold problems of every block: any unseen Medium Accepted within 20 minutes, and at least one "
         "of two unseen Hards within 40 minutes each, deriving the solution from the blocks' propositions instead "
         "of recalling it."),
    ),
    "sql": (
        ("The base everything else stands on: what one row of a result stands for, filtering, NULL, grouping and a "
         "plain join. Easy problems fall out.",
         "Given an unseen LeetCode Database Easy, you get Accepted within 10 minutes and say what one row of your "
         "result stands for (its grain) before you run the query."),
        ("You pass an online assessment or a phone screen: the query patterns asked most often.",
         "Given three unseen Mediums of the most-asked kinds, you get at least two Accepted within 20 minutes each, "
         "and before running each query you say how each of its joins changes the number of rows."),
        ("A fair chance in an onsite loop at a strong company: almost every common Medium.",
         "Across four unseen Mediums drawn from any block of m1 to m3, you get at least three Accepted in 20 "
         "minutes each, with NULLs, ties and empty groups handled before the first submit and not after a wrong "
         "answer."),
        ("Confident at FAANG / Anthropic level: the hard and rare patterns too, proven on unseen problems.",
         "You pass the cold problems of every block: any unseen Medium Accepted within 15 minutes, and at least one "
         "of two unseen Hards within 35 minutes each, explaining grain, join cardinality, NULL handling and ties."),
    ),
}
GENERIC = (
    ("The base everything else stands on; the easiest tasks of the goal fall out.",
     "Given an unseen task of the easiest kind in {name}, you complete it correctly without help, naming the "
     "proposition behind each step."),
    ("You pass a first screen: the ideas asked for most often.",
     "Given three unseen tasks of ordinary difficulty from the most-asked ideas in {name}, you complete at least "
     "two correctly, each within the time such a screen allows."),
    ("A fair chance where the standard is high: almost every common task of ordinary difficulty.",
     "Across four unseen tasks of ordinary difficulty drawn from any block of m1 to m3, you complete at least "
     "three correctly while explaining each step aloud."),
    ("Confident at the level of the goal: the hard and rare ideas too, proven on unseen tasks.",
     "You pass the cold problems of every block, and the goal as written: {goal}"),
)


def milestone_texts(track: dict) -> list[dict]:
    """The four milestones for `track`: worded for sql and dsa, and from the track's name and goal otherwise."""
    texts = TEXTS.get(track["id"], GENERIC)
    return [{"id": i, "name": n, "description": d, "bar": b.format(name=track["name"], goal=track["goal"])}
            for i, n, (d, b) in zip(IDS, NAMES, texts)]


def greedy_order(doc: dict) -> list[dict]:
    """Every block once, in the order of step 1: [{"id", "weight", "effort", "via", "ratio"}]. `via` is the block
    whose turn placed this one (itself, or the block that dragged it in as a prerequisite); `ratio` is that
    turn's weight gained per unit of effort. Weighted blocks first; blocks with no weight that nothing weighted
    needs come last, in file order."""
    blocks = doc["blocks"]
    ids = [b["id"] for b in blocks]
    pos = {i: n for n, i in enumerate(ids)}
    weight = {b["id"]: max(float(b.get("weight") or 0), 0.0) for b in blocks}
    effort = {b["id"]: max(int(b.get("effort") or 2), 1) for b in blocks}
    needs = [(e["from"], e["to"]) for e in doc["edges"] if e["kind"] == "needs"]
    level = curriculum.levels(ids, needs)
    pre: dict[str, set[str]] = {i: set() for i in ids}
    for a, b in needs:
        pre[b].add(a)
    under: dict[str, set[str]] = {}
    for b in sorted(ids, key=lambda i: level[i]):            # prerequisites are always at a lower level
        under[b] = set(pre[b]).union(*(under[a] for a in pre[b]))

    out: list[dict] = []
    placed: set[str] = set()
    waiting = [i for i in ids if weight[i] > 0]
    while waiting:
        best = None
        for c in waiting:
            drag = [x for x in under[c] if x not in placed]
            gain = weight[c] + sum(weight[x] for x in drag)
            cost = effort[c] + sum(effort[x] for x in drag)
            key = (-round(gain / cost, 12), -round(gain, 12), level[c], pos[c])
            if best is None or key < best[0]:
                best = (key, c, drag)
        key, c, drag = best
        for x in sorted(drag, key=lambda i: (level[i], pos[i])) + [c]:
            out.append({"id": x, "weight": weight[x], "effort": effort[x], "via": c, "ratio": -key[0]})
            placed.add(x)
        waiting = [i for i in waiting if i not in placed]
    out += [{"id": i, "weight": 0.0, "effort": effort[i], "via": i, "ratio": 0.0} for i in ids if i not in placed]
    return out


def propose(doc: dict, cuts: tuple[float, ...] = DEFAULT_CUTS) -> dict:
    """The proposal: {"order": greedy_order(doc) with "share", "cum" and "milestone" (an index, 0 = m1) added to
    every entry, "total": the summed weight}. Raises ValueError when no block has a weight or the needs-graph has
    a cycle."""
    order = greedy_order(doc)
    total = sum(o["weight"] for o in order)
    if total <= 0:
        raise ValueError("no block has a weight: fill `weight` (stage 7 of template/TEMPLATE.md) before staging")
    last = len(cuts)
    ms: dict[str, int] = {}
    run = 0.0
    for o in order:
        o["share"] = o["weight"] / total
        middle = run + o["share"] / 2
        run += o["share"]
        o["cum"] = run
        # a block with no weight is not placed by the walk: it waits in the last milestone for what needs it
        ms[o["id"]] = next((k for k, c in enumerate(cuts) if middle <= c + 1e-12), last) if o["weight"] > 0 else last

    ids = [b["id"] for b in doc["blocks"]]
    needs = [(e["from"], e["to"]) for e in doc["edges"] if e["kind"] == "needs"]
    level = curriculum.levels(ids, needs)
    users: dict[str, list[str]] = {i: [] for i in ids}
    for a, b in needs:
        users[a].append(b)
    # Repair: no block later than a block that needs it. The walk already keeps weighted prerequisites ahead of
    # their dependents (they are placed first), so what this pass moves in practice is the blocks with no weight.
    for b in sorted(ids, key=lambda i: -level[i]):            # dependents are settled before what they need
        ms[b] = min([ms[b]] + [ms[d] for d in users[b]])
    for o in order:
        o["milestone"] = ms[o["id"]]
    return {"order": order, "total": total}


def apply(doc: dict, proposal: dict) -> dict:
    """A copy of `doc` with the proposal stored: `milestones` after `chapters` (the texts of milestones the file
    already has are kept, so edited bars survive a second run) and `milestone` after `chapter` on every block."""
    have = {m["id"]: m for m in doc.get("milestones") or []}
    milestones = [have.get(m["id"], m) for m in milestone_texts(doc["track"])]
    at = {o["id"]: IDS[o["milestone"]] for o in proposal["order"]}
    out: dict = {}
    for key, value in doc.items():
        if key == "milestones":
            continue
        if key == "blocks":
            value = [_with_milestone(b, at[b["id"]]) for b in value]
        out[key] = value
        if key == "chapters":
            out["milestones"] = milestones
    return out


def _with_milestone(block: dict, milestone: str) -> dict:
    out: dict = {}
    for key, value in block.items():
        if key != "milestone":
            out[key] = value
        if key == "chapter":
            out["milestone"] = milestone
    return out


def table(doc: dict, proposal: dict, cuts: tuple[float, ...], verbose: bool = False) -> str:
    """The proposal as text: one row per milestone, then how it differs from a staging the file already has."""
    order = proposal["order"]
    lines = [f"track {doc['track']['id']}: {len(order)} blocks, total weight {proposal['total']:.4f}, "
             f"cuts {', '.join(f'{c:.2f}' for c in cuts)}",
             "", f"{'':3} {'milestone':<15}{'blocks':>6}{'share':>8}{'cum.':>8}{'effort':>8}  codes "
                 "(in the order they were taken; ° = no weight)"]
    cum = 0.0
    named = {m["id"]: m["name"] for m in doc.get("milestones") or []}      # the file's own names, when it has them
    for k, (mid, name) in enumerate(zip(IDS, NAMES)):
        name = named.get(mid, name)[:14]
        mine = [o for o in order if o["milestone"] == k]
        share = sum(o["share"] for o in mine)
        cum += share
        codes = " ".join(o["id"] + "°" * (o["weight"] <= 0) for o in mine) or "(none)"
        wrapped = textwrap.wrap(codes, 76) or [""]
        row = f"{mid:<3} {name:<15}{len(mine):>6}{share:>8.3f}{cum:>8.3f}{sum(o['effort'] for o in mine):>8}  "
        lines.append(row + wrapped[0])
        lines += [" " * len(row) + w for w in wrapped[1:]]          # continued codes stay in their column
    current = {b["id"]: b.get("milestone") for b in doc["blocks"]}
    if any(current.values()):
        differs = [f"{o['id']} {current[o['id']] or '-'}→{IDS[o['milestone']]}" for o in order
                   if current[o["id"]] != IDS[o["milestone"]]]
        lines += ["", f"differs from the file's current assignment in {len(differs)} block"
                      f"{'s' * (len(differs) != 1)}" + (": " + ", ".join(differs) if differs else "")]
    if verbose:
        short = {b["id"]: b["short"] for b in doc["blocks"]}
        lines += ["", f"{'ms':<4}{'block':<10}{'short':<22}{'share':>7}{'cum.':>7}{'effort':>7}{'gain/effort':>12}  taken with"]
        for o in order:
            lines.append(f"{IDS[o['milestone']]:<4}{o['id']:<10}{short[o['id']]:<22}{o['share']:>7.3f}{o['cum']:>7.3f}"
                         f"{o['effort']:>7}{o['ratio']:>12.4f}  " + ("" if o["via"] == o["id"] else o["via"]))
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="assign_milestones.py", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("track", help="the track id: reads curricula/<track>/curriculum.json")
    p.add_argument("--file", help="another curriculum file to read (and to write, with --write)")
    p.add_argument("--cuts", default=",".join(str(c) for c in DEFAULT_CUTS),
                   help="three rising cumulative shares of the total weight where m1, m2 and m3 end (default %(default)s)")
    p.add_argument("--verbose", action="store_true", help="also print one line per block, in the order taken")
    p.add_argument("--write", action="store_true", help="store `milestones` and every block's `milestone` in the file")
    a = p.parse_args(argv)

    try:
        cuts = tuple(float(c) for c in a.cuts.split(","))
    except ValueError:
        cuts = ()
    if len(cuts) != len(IDS) - 1 or not all(0 < c < 1 for c in cuts) or not all(x < y for x, y in zip(cuts, cuts[1:])):
        print(f"--cuts takes three rising numbers between 0 and 1, like 0.30,0.62,0.87; got {a.cuts!r}")
        return 2
    path = Path(a.file) if a.file else curriculum.path_for(a.track)
    doc = curriculum.read(path)
    if doc["track"]["id"] != a.track:
        print(f"{path} holds track {doc['track']['id']!r}, not {a.track!r}")
        return 2
    staged = {key: value for key, value in doc.items() if key != "milestones"}       # judge the file without its
    staged["blocks"] = [{k: v for k, v in b.items() if k != "milestone"} for b in doc["blocks"]]   # current staging
    errs = curriculum.validate(staged)
    if errs:
        print("\n".join(errs[:20]))
        print(f"{len(errs)} error{'s' * (len(errs) != 1)}: the file is not valid; fix these first")
        return 1
    try:
        proposal = propose(doc, cuts)
    except ValueError as e:
        print(e)
        return 1
    print(table(doc, proposal, cuts, a.verbose))

    out = apply(doc, proposal)
    errs = curriculum.validate(out)
    warnings = [msg for rule, msg in curriculum.lint_rules(out)
                if rule in ("milestone-no-bar", "empty-milestone", "milestone-no-learn", "last-milestone-heavy",
                            "foundation-not-first")]
    if warnings:
        print(f"\nthe linter will say, about this staging ({len(warnings)}):")
        print("\n".join("  " + w for w in warnings[:12]))
        if len(warnings) > 12:
            print(f"  … and {len(warnings) - 12} more")
    if errs:                                                 # cannot happen after the repair; never write such a file
        print("\nnot valid after staging:\n  " + "\n  ".join(errs[:20]))
        return 1
    if a.write:
        before = {b["id"]: b.get("milestone") for b in doc["blocks"]}
        replaced = sum(1 for b in out["blocks"] if before[b["id"]] and before[b["id"]] != b["milestone"])
        path.write_text(json.dumps(out, indent=1, ensure_ascii=False) + "\n")
        print(f"\nwrote {path}: `milestones` and a `milestone` on each of {len(out['blocks'])} blocks."
              + (f" This replaced the file's own placement of the {replaced} block{'s' * (replaced != 1)} listed "
                 "above as differing." if replaced else "")
              + ("" if doc["track"]["id"] in TEXTS or doc.get("milestones") else
                 " The bars are generic: rewrite each `bar` for this track's goal."))
    else:
        print("\nnothing written; add --write to store this in the file, then adjust by judgement")
    return 0


if __name__ == "__main__":
    sys.exit(main())
