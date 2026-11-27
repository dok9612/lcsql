# Principles

What every curriculum built with this template has to obey. Sources: Eero Alvar's "How I Learn Difficult Things"
and "Agent Harness for Learning Things" (the method behind [LearnHarness](https://github.com/amosblomqvist/learnharness)),
and the owner's block refinement of it.

## The claims

1. **Understanding is structure.** Two learners can give the same answers; the one who holds a few generating
   ideas and derives the rest understands, the one who holds each answer separately has memorised. What is worth
   building is the edges, not the pile of nodes.
2. **Start from what is unconditionally true.** A fact is only locked in when nothing more fundamental can later
   contradict it. So a curriculum starts from statements that hold with no caveat: definitions that really define,
   and universal statements ("every X is Y", "no X is Y"). Not because the bottom is the logical place to start,
   but because these are the easiest things to accept.
3. **Every step is motivated.** An arbitrary fact cannot be held. Each new idea arrives as the answer to a problem
   the learner already feels: what breaks without it, why anyone would try this move.
4. **One reasoning step at a time.** A new proposition attaches to held ones by a single step, small enough to
   land as obvious. A gap then shows the moment it is stepped on, and it is exactly located.
5. **The click is compression.** Learning grows what the structure covers; understanding shrinks what must be held
   to generate it. A good curriculum makes many problems fall out of few propositions.
6. **Learn at the edge.** A new idea needs something to attach to. Too far past the edge there is nothing to
   connect to; inside it there is nothing new.
7. **Understanding and use are different.** Following a derivation does not make it come to mind in front of a
   problem. Recall runs on cues: features of a situation that bring an idea up. Practice exists to widen and
   strengthen the cues, with problems that demand the idea without naming it.
8. **The system needs the learner's process, not only the verdict.** Two people get the same wrong answer for
   different reasons. A failure has to be traced to the idea that actually gave way.
9. **The system owns the logistics.** What to do next, in what order, from what source, and where a failure came
   from are the system's work. The learner's effort goes into the material.

## The block refinement

A curriculum is drawn at two resolutions.

- **Propositions and chains** (the fine level): single claims, and the premises that jointly imply each one. An
  arrow runs from a premise to its conclusion: the direction of reasoning.
- **Blocks** (the coarse level): a block is a rectangle that encloses one concept: a small set of propositions
  that work together and can be used on their own, plus the problems that exercise it. A block is the unit the
  learner navigates by, practises, and is coloured by.

Blocks are not a tree. They form a web: each block feeds several others and is fed by several, like units in a
network. Three kinds of link carry that:

- `needs`: the learner is stuck in the upper block without the lower one. These links have a direction and no
  cycles; they give every block a depth, and they are the only links that order learning.
- `helps`: the upper block is easier with the lower one, but reachable without it.
- `relates`: two blocks share machinery or are commonly confused. No order.

Where to start is easy and is always the same: the blocks with nothing under them. Where to go next is the hard
part, and it is what the map is for: the open edge is every block whose `needs` are all held.

## What follows for a curriculum file

| Principle | Requirement on the file |
|---|---|
| 1, 5 | Few propositions per block (3 to 7). Every `derived` proposition names its premises. A block whose propositions are all axioms is a list, not a concept: derive what can be derived. |
| 2 | Level-0 blocks are `foundation` blocks whose propositions are axioms and definitions with no hedge words ("usually", "often", "in most cases"). If a statement needs a caveat, split it until each part is unconditional. |
| 3 | Every block has a `motivation`: one concrete task that cannot be done with the blocks under it. |
| 4 | A `derived` proposition follows from its `from` list in one step, written in `why`. If the step needs an unstated fact, that fact is a missing proposition. |
| 6 | Every `needs` edge says what exactly is used (`why`). No edge "for completeness". |
| 7 | Every block has `cues` phrased as features of a task statement, never as the name of the technique. Its problem set has `learn` problems (plain cue), `practice` problems (varied, combined) and `cold` problems (held back, unseen). |
| 8 | Every block lists the `symptoms` that point at it, and its `trap` propositions state the tempting wrong belief as its correction. |
| 9 | Every problem has exactly one primary block and lists the others it requires. |
