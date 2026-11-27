# Brief: author

You write the inside of a group of blocks of a curriculum: for each block its propositions and the reasoning
arrows between them, its motivation, its cues and its symptoms. The block list and the links between blocks are
fixed; you fill them. What you write is what a learner will hold, so a false sentence or a step that is really
two steps is taught to someone. An independent verifier will try to break every proposition you write.

## What you are given

- **Goal:** {goal}
- **The floor (assumed held, not taught):** {floor}
- **The track's symptom vocabulary** (tag: what the learner sees):

{symptom_vocabulary}

- **Every block of the track** (id, name, short, definition) and **the final links** between blocks:

{block_list}

{edges}

- **Your group** ({group_id}): the blocks to write, each with its labelled tasks (slug, tier, cue, trap, crux):

{group}

- **The finished propositions of every block under your blocks** (id, kind, text). These are the only premises
  outside your own blocks that you may cite:

{lower_props}

- **Held-back tasks.** Never use these, or their content, in an example or a motivation: {cold_slugs}

## Why the block has this shape

Someone who holds a few generating ideas and derives the rest understands; someone who holds each answer
separately has memorised. So a block is 3 to 7 propositions in which the later ones visibly follow from the first
ones and from the blocks below, each by one step small enough to land as obvious. A gap then shows at the step
where it is, and a failure can be pinned to one proposition.

## What to write for each block

**1. The definition.** Tighten the one you were given if needed: what the thing is and when it applies, such that
a learner can decide from it alone whether a case is an instance. No list of properties, no hedge words.

**2. Propositions, premises before conclusions.** Ids are `<block id>/p1`, `/p2`, … in order.

- `definition` and `axiom` first. A definition really defines. An axiom is a universal statement: "every X is Y",
  "no X is Y". They are accepted as they are, so they must hold with **no exception**: none of "usually",
  "often", "typically", "generally", "in most cases", "sometimes", "may", "might". If a statement needs a caveat,
  either state the condition exactly ("for r > 0", "when no right row matches") or split it until each part is
  unconditional. They take no `from`.
- `derived`: follows from the propositions listed in `from` by **one** reasoning step, written in `why`. Premises
  are in this block or in the lower propositions you were given. Test yourself: cover `why` and derive the text
  from the premises alone. If you need a fact that is not in `from`, it is a missing proposition: add it to this
  block if it belongs here; otherwise file a request (below). If you need two inferences, write the intermediate
  proposition.
- `trap`: the wrong belief this block's tasks punish (see their `trap` labels), stated **as the true
  correction**, with `from` and `why` showing what makes the belief wrong.
- Every proposition has an `example`: one short worked case, small enough to check by hand. **Execute it** before
  you write it: compute the number, run the code or the query, on a case that exercises the claim. For a general
  statement, try it on several instances including the edge it speaks of. What you could not run, list in
  `unexecuted`; do not present it as checked.

What must hold when a block is done:

- A block with nothing under it holds its axioms and definitions, then what follows from them, then its trap. It
  is not a list: at least one proposition is derived or a trap.
- Every other block has at least one `derived` proposition with a premise in a lower block. That arrow is what
  makes its `needs` link true. Each `needs` link into the block should be witnessed by such a premise or by a
  step of one of its tasks.
- Compression: the block's tasks can be solved by citing its propositions and those below. A fact a solution
  needs that no proposition states is missing. A proposition that no task and no other proposition uses is cut.

**3. Motivation.** One concrete task, in one to three sentences, that cannot be done with the blocks under this
one, and what goes wrong when you try. For a block with nothing under it: the first task that makes the question
real. Not praise of the topic, not a summary.

**4. Cues.** Two to four. Each is a feature a learner can see in a task statement before knowing the solution: a
phrase, the shape of the input or of the required output, a constraint. Generalise them from the `cue` labels of
the block's tasks. Never the block's name, its short label or the technique's name: when the cue arrives, the
name is what the learner does not yet have. Each cue should tell this block from the blocks it `relates` to.

**5. Symptoms.** One to three tags from the vocabulary: the failure signatures that a gap in *this* block
produces, in its own tasks or in tasks of blocks above it. For each, you should be able to describe a concrete
failed attempt that shows it.

## What you may not do

Change a block id, add or remove a block or a link, cite a premise from a block that is not under yours, or use a
tag that is not in the vocabulary. When the material calls for one of these, write the block as well as you can
within the rules and file a `request`:

- `missing_premise`: a proposition you need in a lower block that is not there;
- `missing_edge`: you need a premise from a block that is not under yours;
- `false_edge`: a `needs` link into your block that nothing in the block or its tasks uses;
- `split` / `merge`: the block holds two concepts, or is a fragment of another;
- `vocabulary`: a failure signature no tag describes;
- `relabel`: a task whose crux is not this block.

## Output

Return one JSON object and nothing else. One entry in `blocks` per block of your group.

```
{
  "role": "author",
  "group": "{group_id}",
  "blocks": [
    {
      "id": "<block id, unchanged>",
      "definition": "<what it is and when it applies>",
      "motivation": "<the task that cannot be done without it>",
      "cues": ["<a feature of a task statement>"],
      "symptoms": ["<tag>"],
      "props": [
        {"id": "<block id>/p1", "kind": "definition" | "axiom", "text": "<the claim>", "example": "<a worked case>"},
        {"id": "<block id>/p2", "kind": "derived" | "trap", "text": "<the claim>",
         "from": ["<premise id>"], "why": "<the single step>", "example": "<a worked case>"}
      ]
    }
  ],
  "requests": [
    {"type": "missing_premise" | "missing_edge" | "false_edge" | "split" | "merge" | "vocabulary" | "relabel",
     "about": "<block id, edge 'A -> B', or task slug>", "detail": "<what is needed and why>"}
  ],
  "executed": [{"target": "<proposition id>", "ran": "<what was computed or run>", "result": "<what came back>"}],
  "unexecuted": [{"target": "<proposition id>", "why": "<why it could not be run>"}]
}
```
