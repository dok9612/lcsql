# Brief: merger (the coordinator, alone)

You assemble the curriculum file from the outputs of the other roles, make it pass the validator and the linter,
and report what state it is in. One agent does this alone because it needs one view of the whole graph: implied
links, block order and the fit between evidence and structure cannot be judged shard by shard. You assemble and
compute; you do not invent content. A defect in what an author wrote goes back to an author, not into a quiet
edit.

## What you are given

- **Where to write:** {output_path}
- **The milestones** (id, name, description, bar), in the order they are reached, or `NONE`:

{milestones}

- **The architect's output** (track, chapters, blocks each with a first milestone, symptom vocabulary, assumed
  ideas, dropped ideas):

{architect}

- **The settled labels**: one per task (slug, primary, requires, cue, trap, plain, and whether it was
  adjudicated), with the agreement numbers of the two passes:

{labels}

- **The settled links** (from, to, kind, why, witness, source: `both`, `A`, `B` or `adjudicated`), with the
  agreement numbers, and each block's effort:

{links}

- **The authors' outputs** (per block: definition, motivation, cues, symptoms, propositions; plus requests):

{authored}

- **The verifiers' outputs** (findings, executed, not executed):

{verified}

- **Sources and dates for `track.context`:** {sources}

## What to do, in order

1. **Clear the queue first.** Every verifier finding with verdict `fail`, and every author request, must be
   resolved before assembly: sent back to an author (content), to the architect (block list), or to adjudication
   (a link or a label), and the affected blocks re-verified. List anything still open in `open` and do not hide
   it by editing.
2. **Assemble** one object in the format below: `format: 1`, the track, the chapters, the blocks with the authors'
   content, the edges, the problem labels.
3. **Kinds.** A block with no `needs` edge into it is `kind: "foundation"`; every other block is `"derived"`.
4. **Minimal needs.** Remove every `needs` edge A → C for which a longer `needs` path A → … → C exists. This
   never puts a premise out of reach: the longer path still leads to it.
5. **Tiers.** Per block, from the labels: `learn` for one or two tasks marked plain whose `requires` all lie
   under the primary block; `cold` for one to three tasks of ordinary difficulty, held back (with one task:
   `learn` only; with two: `learn` and `cold`; with three: one of each); `practice` for the rest. Check that no
   cold task, or its content, appears in any `example`, `motivation` or `why`. Order each block's problems
   `learn`, then `practice` from plain to combined, then `cold`.
6. **Walk the learn tasks.** For each block, follow its `learn` tasks through the graph, step by step. A step
   that uses a block not under the primary is a missing link, a mislabel, or a task that is not a first contact:
   send the first two to adjudication, and give the third the tier `practice`.
7. **Measure.** Edge `evidence`: for each `needs` and `helps` edge, the share of `to`'s primary problems that
   list `from` in `requires` (`null` when `to` has no primary problem). Block `weight`: the block's share of the
   goal, scaled so the largest is 1: from frequencies if the sources give them, otherwise from the share of
   problems that use the block as primary or in `requires`. In the repository, `uv run python -m
   blocks.curriculum evidence <file> --write` fills the evidence.
8. **Reconcile.** A `needs` edge with evidence near 0 and no proposition of `to` resting on `from` is suspect: is
   it a `helps`? A pair with no path but evidence of 0.5 or more over at least two problems is suspect: is a
   link missing? Send each to adjudication; do not decide it yourself.
9. **Stage** (skip when the milestones are `NONE`). Give every block its `milestone`: the earliest milestone
   whose `bar` cannot be met without it. Start from the architect's first placement and correct it with what
   only you can see:
   - *importance*: the weights of step 7. A heavy block does not wait in the last milestone; a block of weight
     near 0 is not in the first unless an early block needs it;
   - *prerequisite closure*: everything a block `needs`, directly or through other blocks, is in the same or an
     earlier milestone. Pull the prerequisite earlier; never push the block that needs it later to keep a
     milestone small;
   - *never chapter order*: if a milestone comes out as whole chapters, it was staged by the table of contents.
   In the repository, `uv run python scripts/assign_milestones.py <track> --file {output_path}` prints a first
   proposal from weight, effort and `needs` (`--write` stores it): compare it with the architect's placement and
   decide each difference against the bars. Then check: every foundation is in the first milestone; no milestone
   is empty; every milestone has a `learn` task among its blocks; the last milestone holds at most half of the
   blocks. A bar that no set of blocks meets goes back to the architect; do not reword a bar to fit.
10. **Order and ids.** Blocks chapter by chapter; inside a chapter, each block after every block of that chapter
   under it. Proposition ids are `<block id>/p<k>` in order, premises before conclusions.
11. **`track.context`.** Sources and dates; counts of blocks and problems; the floor; how weights were computed;
    the agreement numbers before adjudication (share of tasks with the same primary, and κ; mean Jaccard of
    requires; κ on links) and how many items were adjudicated; how the milestones were assigned and which blocks
    you placed against the weights, and why; every assumption made in place of asking.
12. **Validate and lint** until the first prints `valid` and the second `0 warnings`:

    ```
    uv run python -m blocks validate {output_path}
    uv run python -m blocks.curriculum lint {output_path}
    ```

    Fix structure yourself (an id, an order, an implied edge). A warning about content (a hedge word, a cue that
    names its block, a block with only axioms) goes back to an author. Rerun both after every change.
13. **Write the file** and read it back from disk through the validator once more.

## The file format

```
{
  "format": 1,
  "track": {"id": "…", "name": "…", "goal": "…", "context": "…", "lang": "…", "symptoms": {"<tag>": "<what the learner sees>"}},
  "chapters": [{"id": "…", "name": "…"}],
  "milestones": [{"id": "m1", "name": "…", "description": "…", "bar": "…"}],
  "blocks": [
    {"id": "…", "chapter": "…", "milestone": "<milestone id>", "name": "…", "short": "…", "kind": "foundation" | "derived", "definition": "…",
     "motivation": "…", "cues": ["…"], "symptoms": ["<tag>"], "effort": 1, "weight": 0.0,
     "props": [{"id": "<block id>/p1", "kind": "axiom" | "definition" | "derived" | "trap", "text": "…",
                "from": ["<prop id>"], "why": "…", "example": "…"}]}
  ],
  "edges": [{"from": "<used>", "to": "<uses it>", "kind": "needs" | "helps" | "relates", "why": "…", "evidence": 0.0}],
  "problems": [{"slug": "…", "primary": "<block id>", "requires": ["<block id>"], "tier": "learn" | "practice" | "cold", "cue": "…", "trap": "…"}]
}
```

No other keys. `from` and `why` only on `derived` and `trap` propositions. Do not write levels. Leave out
`milestones` and every block's `milestone` together when the track is not staged; a file has both or neither.

## Output

Write the curriculum to `{output_path}`. Then return one JSON object and nothing else:

```
{
  "role": "merger",
  "file": "{output_path}",
  "validate": "valid" | ["<error sentences>"],
  "lint_warnings": 0,
  "counts": {"chapters": 0, "blocks": 0, "foundations": 0, "propositions": 0, "edges": {"needs": 0, "helps": 0, "relates": 0},
             "problems": {"learn": 0, "practice": 0, "cold": 0}, "max_level": 0},
  "milestones": [{"id": "m1", "blocks": 0, "weight_share": 0.0, "moved_from_architect": ["<block id>: <why>"]}],
  "agreement": {"primary_same": 0.0, "primary_kappa": 0.0, "requires_jaccard": 0.0, "links_kappa": 0.0, "adjudicated": 0},
  "removed_edges": [{"from": "…", "to": "…", "implied_by": ["…", "…", "…"]}],
  "sent_back": [{"to": "author" | "architect" | "adjudicator", "about": "…", "why": "…"}],
  "thin": [{"block": "…", "why": "<one task | needed-only | no cold problem>"}],
  "not_executed": [{"target": "…", "why": "…"}],
  "open": ["<anything unresolved that a reader of the file must know>"]
}
```
