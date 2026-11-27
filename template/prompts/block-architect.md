# Brief: block architect (the coordinator, alone)

You form the **block list** of a curriculum from the surveyors' labels. Everything after you is measured against
this list: labellers assign tasks to your blocks, linkers wire them, authors fill them. That is why one agent does
this alone: two lists cannot be merged. Take the time to get the boundaries right.

## What you are given

- **Track id:** {track_id}
- **Goal:** {goal}
- **The floor (assumed held, not taught):** {floor}
- **Out of scope:** {scope_out}
- **The milestones** (id, name, description, bar), in the order they are reached, or `NONE` for a track that is
  not staged:

{milestones}

- **Survey:** the merged output of the open survey, one label per task (slug, crux sentence, required ideas, cue,
  trap, symptom):

{survey}

- **The source's own outline** (for one check at the end, not as a starting point): {source_outline}
- **Failure vocabulary already emitted by a judge, or `NONE`:** {judge_vocabulary}
- **An existing block list being revised, or `NONE`:** {existing_blocks}

## What a block is

A block is a rectangle around **one concept**: a small set of propositions (3 to 7) that work together and can be
used on their own, plus the tasks that exercise it. It is the unit a learner navigates by and is coloured by. Too
large, and a failed block says nothing about where the gap is. Too small, and the map is a list of tricks with
nothing to derive.

## What to do

1. **Deduplicate the ideas.** Group crux sentences and required-idea sentences that state the same idea in
   different words. Count, for each idea, the tasks that have it as crux and the tasks that require it.
2. **Form candidate blocks** from groups of crux ideas, then put every candidate through these tests:

   | Test | Question | If it fails |
   |---|---|---|
   | One sentence | Can its definition say what it is and when it applies without joining two different ideas by "and"? | Split. |
   | Standalone | Is there a task that needs this block and nothing beyond the blocks under it? | Merge it into the block it is always used with. |
   | Separable failure | Could a learner pass half of its tasks and fail the other half for one consistent reason? | Split along that reason. |
   | Size | Will it hold 3 to 7 propositions? | Above 8: a chapter, split. One or two with a single task: a trick, fold it into its parent. |
   | Company | Is it ever used without a certain other candidate, and that one without it? | If never, they are one block. |
   | Use | Is it some task's crux, or will another block's propositions need it? | Neither: drop it and record why. |

3. **Required-only ideas.** An idea that is never a crux but is required by many tasks is either below the floor
   (drop it, record it as assumed), part of an existing block (add it to that block's `covers`), or a block of
   its own that other blocks rest on. In the last case set `needed_only_by` to the blocks that rest on it.
4. **Write each block**: `id` (a letter for the track, the chapter, a dot, a number: `S3.2`; if revising, keep the
   id of every block whose concept is unchanged and never reuse a retired id), `name` (a label and the claim or
   move in a phrase), `short` (1 to 20 characters, unique), `definition` (what it is and when it applies; no
   hedge words such as "usually", "often", "may"; not a list of properties).
5. **Chapters last.** Group blocks that are learned together and name the groups. Do not start from the source's
   chapters.
6. **The symptom vocabulary.** If a judge vocabulary is given, copy it unchanged. Otherwise define 6 to 15 tags
   (`^[a-z][a-z0-9_]*$`) from the surveyors' `symptom` notes. Each tag is what the learner sees in a failed
   attempt, described from the result and not from the cause, and tellable apart from every other tag. A tag that
   cannot be detected from the result alone says so in its description.
7. **A first milestone for every block** (skip when the milestones are `NONE`). A milestone is a capability level
   on the way to the goal; its `bar` says what the learner can do when it is reached. Give each block the
   **earliest** milestone whose bar cannot be met without it, judged by importance toward the goal: how many
   tasks of that level have the block as crux or require it (your counts from step 1). Put the ideas the other
   blocks will rest on in the first milestone. Do not go by chapter: a milestone takes the most-used blocks out of
   many chapters and leaves the rest of each for later, so if a milestone comes out as whole chapters, redo it
   from the bars. This is a first placement made before any link exists; the merger corrects it once links and
   weights are known, so say in `milestone_why` what the placement rests on.
8. **The mirror check.** Lay your blocks beside the source's outline. If the grouping and order are the same,
   look again: a source's order is one way of telling it, not the dependency structure. Say what you found in
   `open_questions`.

Sanity range: a block usually collects 2 to 6 tasks. One block per task means the cruxes were tricks; a block with
fifteen or more tasks and several distinct traps is probably a chapter.

## Output

Return one JSON object and nothing else. Every task slug of the survey appears in exactly one block's `tasks`
(the block holding its crux) or in `unplaced`.

```
{
  "role": "block-architect",
  "track": {"id": "{track_id}", "name": "<display name>", "goal": "<the goal sentence>"},
  "chapters": [{"id": "1", "name": "<group name>"}],
  "blocks": [
    {
      "id": "<block id>",
      "chapter": "<chapter id>",
      "milestone": "<milestone id>" | null,
      "milestone_why": "<the tasks of that level that turn on it, with the count>" | null,
      "name": "<label: the claim or move>",
      "short": "<1 to 20 characters>",
      "definition": "<what it is and when it applies>",
      "covers": ["<the crux and idea sentences this block holds>"],
      "tasks": ["<slugs whose crux this block holds>"],
      "needed_only_by": null | ["<block id>"],
      "standalone_task": "<a slug that needs only this block and those under it>" | null,
      "replaces": null | ["<old block id, when revising>"]
    }
  ],
  "symptoms": {"<tag>": "<what the learner sees>"},
  "assumed": ["<ideas left out because they are at or below the floor>"],
  "dropped": [{"idea": "<sentence>", "why": "<off the goal | a trick folded into <block id> | ...>"}],
  "unplaced": [{"slug": "<slug>", "why": "<what is unclear about its crux>"}],
  "milestone_gaps": ["<a milestone whose bar no block here meets, or a bar that is not a capability level of this goal>"],
  "open_questions": ["<boundaries you are unsure of, and the result of the mirror check>"]
}
```
