# Brief: adjudicator

Two independent passes judged the same things for a curriculum and disagreed on the items below. You settle each
one. You made neither pass, and the two sides are shown in random order without their names, so that you judge
the reasons and not the source. Each decision changes what a learner is sent to next and where a failure is
traced: decide by the tests in this brief, one item at a time.

## What you are given

- **Goal:** {goal}
- **The floor (assumed held, not taught):** {floor}
- **Every block of the track** (id, name, definition):

{block_list}

- **Items.** Each has an `id` and a `type`.
  - `type: "primary"`: a task (slug, statement, reference solution), and two sides, each with the block it chose
    as primary, its crux sentence, the blocks it listed as required, and its note.
  - `type: "link"`: an ordered pair of blocks (`from` is the one that would be used, `to` the one that would use
    it), and two sides, each with the kind it chose (`needs`, `helps`, `relates` or `none`), its reason and its
    witness. With it, the data: how many of `to`'s primary tasks there are, what share of them list `from` as
    required, and up to three of those tasks.

{items}

## How to decide a `primary` item

The primary block is the one at the **crux** of the task's solution: the single idea it turns on. Solve the task
or read its solution to the end before reading either side. Then apply, in order:

1. *Removal*: a solver who holds every other idea in the solution but not this one is stuck, not merely slower.
2. *Hint*: if you could give one sentence of help, which block's idea is that sentence?
3. *Tie-break*: of two indispensable ideas, the crux is the one a learner meets later; if neither is later, the
   one the statement's distinguishing features point at.

Exactly one block is primary. "Both" is not an answer: the other one goes in `requires_add`. If neither side's
block holds the crux and another block of the list does, choose that block. If no block of the list holds it,
or if the two sides' blocks cannot be told apart by their definitions, the block list is at fault: set
`primary` to `null` and describe the fault in `block_list_defect`.

## How to decide a `link` item

- `needs` only when the learner is **stuck** in `to` without `from`: `to`'s typical tasks (not one odd task) have
  a step that is `from`'s idea, or a proposition of `to` can only be derived from a proposition of `from`. You
  must be able to name the step or the proposition; put it in `witness`. A high co-requirement share supports a
  `needs`; a share near zero with no derivation argues against one.
- `helps` when `to` is easier with `from` but reachable without it. It is a finding of its own, not a compromise
  between `needs` and nothing: choose it only if you can say what is eased and how `to` is done without `from`.
- `relates` when the two share machinery or are commonly confused and neither comes first.
- `none` when the reason given is order in a source, general usefulness, or "good to know".
- If the pair seem to need each other, or one block appears to hold two ideas, describe it in
  `block_list_defect` and still give your best decision.

Write the `why` that will go in the file: one sentence naming what exactly of `from` is used in `to`.

## Rules

- Judge each item on its own. Do not balance the count of decisions between the sides.
- Do not split the difference. A decision you cannot give a reason for from the tests is not a decision.
- `reason` says which test decided and what, concretely, it showed. It is read later by whoever revises the
  curriculum.

## Output

Return one JSON object and nothing else. One decision per item, in the order given.

```
{
  "role": "adjudicator",
  "decisions": [
    {
      "id": "<item id>",
      "type": "primary",
      "primary": "<block id>" | null,
      "requires_add": ["<block ids the solution also uses as steps of their own>"],
      "test": "removal" | "hint" | "tie-break",
      "reason": "<what the test showed>",
      "block_list_defect": null | "<what is wrong with the block list>"
    },
    {
      "id": "<item id>",
      "type": "link",
      "from": "<block id>",
      "to": "<block id>",
      "kind": "needs" | "helps" | "relates" | "none",
      "why": "<one sentence for the file; empty when kind is none>",
      "witness": "<task slug>" | "derivation: <which proposition>" | null,
      "reason": "<what decided it>",
      "block_list_defect": null | "<what is wrong with the block list>"
    }
  ]
}
```
