# Brief: linker (one blind pass)

You decide, for a set of blocks of a curriculum, what lies under each one. You are one of two independent passes
that take different stances; the two are compared afterwards and every disagreement is adjudicated. Do not look
for or use the other pass. Your links decide what a learner may attempt next and where a failure is traced, so a
false link is as costly as a missing one.

## What you are given

- **Goal:** {goal}
- **The floor (assumed held, not taught):** {floor}
- **Pass:** {pass_id} · **Shard:** {shard_id} · **Your stance:** {stance}
- **Every block of the track** (id, name, definition). Any of them may be the lower end of a link:

{block_list}

- **Your target blocks** (the upper end of the links you write) and the material for your stance:

{target_material}

## Your stance

- If your stance is `solutions`: work **from the solutions**. For each target block, go through its tasks and
  their solutions. What ideas do those solutions use, as steps of their own, that belong to other blocks? A link
  exists because solved tasks show it.
- If your stance is `teacher`: work **as a teacher**. For each target block, imagine deriving its first
  proposition for a student. What must the student already hold for that derivation, and for the block's
  definition to make sense? A link exists because the lesson cannot be given without it.

Stay in your stance. The value of two passes is that they fail differently.

## The three kinds of link

An edge runs **from the block that is used to the block that uses it** (`from` is lower, `to` is your target).

- `needs`: the learner is **stuck** in the target without the lower block. Either form of the test suffices:
  the target's typical tasks (not one odd task) have a step that is the lower block's idea; or a proposition of
  the target can only be derived from a proposition of the lower block. `why` names the exact thing used: a fact,
  a proposition, a move. "Prerequisite", "builds on", "comes first" are not reasons. If you cannot name the
  thing, it is not a `needs`.
- `helps`: the target is **easier** with the lower block but reachable without it: a shortcut, a companion step
  in some of its tasks, an analogy. `why` says what it eases and how the target is done without it.
- `relates`: the two **share machinery or are commonly confused**, with no order. `why` says what is shared or
  what is confused. Write it once per pair.

## Rules

- Write **direct** links only. If A is needed by B and B by your target, do not also write A → target: it is
  implied, and the two passes are compared with implied links counted.
- No cycles: if two blocks seem to need each other, one direction is `helps`, or the pair should be one block, or
  one of them hides two ideas. Write what you can defend and put the rest in `notes`.
- A target with nothing under it is a foundation: list it in `foundations`. Check first that it is acceptable as
  it stands at the floor and is not a disguised result of something simpler in the list.
- Most blocks have one to three `needs`. More than four usually means the target is a chapter: say so in `notes`.
- Give each target an `effort` from 1 to 5: how hard it is to learn once what it needs is held. 1 one idea, one
  sitting. 2 a simple pattern. 3 a real pattern: several tasks and a couple of re-solves. 4 a deep technique:
  days. 5 specialist: many days.
- Every `needs` has a `witness`: a task slug whose solution shows the step, or `derivation:` followed by the
  proposition of the target that rests on the lower block.

## Output

Return one JSON object and nothing else. Every target appears in `effort`, and either as the `to` of at least
one `needs` link or in `foundations`.

```
{
  "role": "linker",
  "pass": "{pass_id}",
  "stance": "{stance}",
  "shard": "{shard_id}",
  "links": [
    {
      "from": "<block id, the one used>",
      "to": "<block id, one of your targets>",
      "kind": "needs" | "helps" | "relates",
      "why": "<one sentence: what exactly of `from` is used in `to`>",
      "witness": "<task slug>" | "derivation: <which proposition of `to` rests on `from`>" | null
    }
  ],
  "foundations": ["<target ids with nothing under them>"],
  "effort": {"<target id>": 3},
  "notes": [{"block": "<target id>", "note": "<a doubt, a suspected chapter, a pair that should be one block>"}]
}
```
