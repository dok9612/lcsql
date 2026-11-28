# Curriculum template

You are given a **context** (documents, a problem list, notes, a syllabus) and a **goal**. You turn them into one
**curriculum file**: a graph of knowledge blocks, each holding a few propositions wired by reasoning arrows and a
set of problems that exercise it. An app loads that file, draws it as a map, colours each block by how the learner
does on its problems, and when an attempt fails, traces the failure down the arrows to the earlier block that most
plausibly gave way.

This file is everything you need. Read it whole before you start. It is written for any capable model: follow it in
one conversation (single mode, section 4.1), or as the coordinator of several agents (swarm mode, section 4.2).

Contents: 0 why the file has this shape · 1 inputs · 2 the output format · 3 the procedure, nine stages (milestones
are defined in stage 1 and blocks are assigned to them in stage 4) ·
4 the two modes · 5 quality bars · 6 anti-patterns · 7 after the file exists (using it, revising it, linking each
problem to the propositions it turns on).

---

## 0. Why the file has this shape

Every rule below follows from nine claims about learning. When a case comes up that no rule covers, decide it by
these.

| # | Claim | What it forces in the file |
|---|---|---|
| 1 | **Understanding is structure.** Someone who holds a few generating ideas and derives the rest understands; someone who holds each answer separately has memorised. The edges are the thing worth building. | Propositions are wired: every `derived` proposition names its premises. |
| 2 | **Start from what is unconditionally true.** A fact is only locked in when nothing more basic can contradict it later. | The bottom blocks hold definitions that really define and universal statements, with no hedge. |
| 3 | **Every step is motivated.** An arbitrary fact cannot be held. | Each block has a `motivation`: a concrete task that cannot be done with what lies under it. |
| 4 | **One reasoning step at a time.** A step small enough to land as obvious also shows a gap the moment it is stepped on, and locates it. | A `derived` proposition follows from its `from` list in one step, written in `why`. |
| 5 | **The click is compression.** Understanding shrinks what must be held to generate the rest. | Few propositions per block (3 to 7), from which many problems fall out. |
| 6 | **Learn at the edge.** A new idea needs something held to attach to. | `needs` links exist only where the learner is stuck without the lower block, and say what exactly is used. |
| 7 | **Understanding and use are different.** Recall runs on cues: features of a situation that bring an idea up. | Each block has `cues` that are features of a task, never the technique's name; its problems come in tiers. |
| 8 | **The system needs the process, not only the verdict.** Two people get the same wrong answer for different reasons. | Blocks list `symptoms`; `trap` propositions state the tempting wrong belief as its correction. |
| 9 | **The system owns the logistics.** What to do next and where a failure came from are not the learner's work. | Every problem has exactly one primary block and lists the others it requires. |

The curriculum is drawn at two resolutions. **Propositions and chains** are the fine level: single claims, and
arrows from the premises that jointly imply each one. **Blocks** are the coarse level: a block is a rectangle
around one concept, a small set of propositions that work together and can be used on their own, plus the problems
that exercise it. The learner navigates by blocks; a failure is located in propositions.

Blocks form a web, not a tree. Three kinds of link carry it:

- `needs`: the learner is stuck in the upper block without the lower one. Directed, no cycles. These are the only
  links that order learning; they give every block a **level** (0 with nothing under it, else 1 + the deepest
  block it needs). Level 0 is the bottom of the map.
- `helps`: the upper block is easier with the lower one, but reachable without it.
- `relates`: two blocks share machinery or are commonly confused. No order.

The map is also **staged**. A goal that takes months gives the learner no answer to "how far am I, and what is
the least I need for what I face next week?". **Milestones** are the answer: a short ordered list of capability
levels on the way to the goal, each with a `bar` the learner can test themselves against. Every block belongs to
exactly one milestone: the earliest one whose bar cannot be met without it. A milestone is reached when every
block of it and of every earlier milestone is solid. Milestones cut the map across chapters, by what matters most
toward the goal; they never follow chapter order (section 6, anti-pattern 11).

Words used below: **track** (one curriculum), **task** or **problem** (one thing the learner attempts and passes or
fails), **crux** (the single idea a task's solution turns on), **primary block** (the block at a task's crux),
**requires** (the other blocks its solution uses), **tier** (`learn`, `practice`, `cold`), **symptom** (a failure
signature from a fixed vocabulary), **floor** (what the learner is assumed to hold already), **milestone** (a
capability level on the way to the goal, and the set of blocks first needed for it).

---

## 1. Inputs

**The context.** Whatever the curriculum is compiled from: a problem list with or without solutions, a textbook or
its table of contents, lecture notes, an exam syllabus, past papers. Read all of it. Its table of contents is
evidence about the topic, not the shape of your output (section 6, anti-pattern 6).

**The goal.** What the learner will be able to do, concrete enough to test. A usable goal has four parts:

1. a verb the learner performs: solve, derive, decide, explain, build (not "know", "understand", "be familiar with");
2. the kind of situation: which tasks, from which bank or which kind of real case;
3. the standard: correct on unseen tasks, with reasons, within what limits;
4. what is out of scope.

The test: *could two examiners, given this sentence and a learner's work, agree on whether the goal was met?*
"Learn SQL" fails it. "Solve any LeetCode Database problem by deriving the query, and explain its grain, joins,
NULLs and ties" passes. To sharpen a vague goal, look at what the context can test: the tasks it contains define
what "able to" can mean here. If the user is there to ask, ask the four parts in one message. If not, choose the
reading the context supports best and record the choice (see `track.context` below).

**What the learner already holds (optional).** This sets the floor. Ideas below the floor are not blocks; they are
named in `track.context` as assumed. If it is not given, take the floor the goal's audience implies and say so.
Never re-teach what is held: the curriculum is the smallest structure that reaches the goal from the floor.

---

## 2. The output

One JSON file, `curricula/<track id>/curriculum.json`, UTF-8, no comments. The authoritative definition is
`template/curriculum.schema.json` (JSON Schema 2020-12); where this section and the schema disagree, the schema
wins. No key outside the ones listed here is allowed anywhere.

### 2.1 Fields

**Top level**

| Field | Req. | Meaning |
|---|---|---|
| `format` | yes | The number `1`. |
| `track` | yes | Object, below. |
| `chapters` | yes | List of `{ "id", "name" }`. Display groups for blocks; they carry no dependency. |
| `milestones` | no (fill it) | List of milestones, below, in the order they are reached. Leave the key out only for a track too small to stage (under about 8 blocks). |
| `blocks` | yes | List of blocks, at least one. File order is display order. |
| `edges` | yes | List of block-level links. |
| `problems` | no | List of problem labels. Leave the key out only if there is no task bank at all. |

**`track`**

| Field | Req. | Meaning |
|---|---|---|
| `id` | yes | Lowercase id, `^[a-z][a-z0-9_-]{0,23}$`: `sql`, `tvm`. Also the directory name. |
| `name` | yes | Display name. |
| `goal` | yes | The goal sentence of stage 1. |
| `context` | no (fill it) | What the file was compiled from: sources, counts, date, the assumed floor, how weights were computed, agreement numbers, assumptions you made. |
| `lang` | no | The language answers are written in: `postgresql`, `mysql`, `python3`, or `text` for answers in words and numbers. |
| `symptoms` | no (fill it) | The track's failure vocabulary: `{ "<tag>": "<what the learner sees>" }`. Tags match `^[a-z][a-z0-9_]*$`. |

**A milestone** (one entry of `milestones`)

| Field | Req. | Meaning |
|---|---|---|
| `id` | yes | Lowercase id, `^[a-z][a-z0-9_-]{0,23}$`. Convention: `m1`, `m2`, … in order. |
| `name` | yes | One or two words for the capability level: "Fundamentals", "Screening". |
| `description` | no (fill it) | What this stage is, in a sentence: what it is for and what falls out of it. |
| `bar` | no (fill it) | What the learner can do when it is reached, concretely enough to test themselves against: a kind of task, a standard, a limit. See stage 1 and section 5. |

**A block** (one entry of `blocks`)

| Field | Req. | Meaning |
|---|---|---|
| `id` | yes | Local id, `^[A-Za-z][A-Za-z0-9.]*$`. Convention: a letter for the track, the chapter, a dot, a number: `S3.2`. Stable for the life of the track. |
| `chapter` | yes | The `id` of one entry in `chapters`. |
| `milestone` | when the file has `milestones` | The `id` of one entry in `milestones`: the earliest milestone at which this block is needed. Every block it `needs` is in the same or an earlier milestone. See stage 4. |
| `name` | yes | A label and the claim or move in a phrase: "Discounting: the present value of a later amount". |
| `short` | yes | 1 to 20 characters, the label on the rectangle. Unique in the track. |
| `kind` | yes | `foundation`: nothing in the curriculum is under it; its starting propositions are accepted as they are. `derived`: everything else. |
| `definition` | yes | A real definition: what it is and when it applies. Not a list of properties. |
| `motivation` | no (fill it) | The concrete task that makes someone invent this. |
| `cues` | no (fill it) | List of strings: features of a task statement that should bring this block to mind. |
| `symptoms` | no (fill it) | List of tags from `track.symptoms`: the failure signatures that point at this block. |
| `effort` | no (fill it) | Integer 1 to 5: how hard it is to learn once what it needs is held. 1 one idea, one sitting. 2 a simple pattern. 3 a real pattern: several problems and a couple of re-solves. 4 a deep technique: days. 5 specialist: many days. |
| `weight` | no (fill it) | Number 0 to 1: how much of the goal rests directly on this block. See stage 7. |
| `props` | no (fill it) | List of propositions, premises before conclusions. |

**A proposition** (one entry of `props`)

| Field | Req. | Meaning |
|---|---|---|
| `id` | yes | `<block id>/p<k>`: `S3.2/p1`. Must start with its own block's id. |
| `kind` | yes | `axiom` or `definition`: unconditionally true, accepted as is. `derived`: follows from `from` in one step. `trap`: a tempting wrong belief, stated as the true correction. |
| `text` | yes | The claim, one sentence where possible. |
| `from` | for `derived` | Premise proposition ids that jointly imply this one. Each is in this block or in a block under it. Not allowed on `axiom` and `definition`. |
| `why` | when `from` is present | The single reasoning step from the premises. |
| `example` | no (fill it) | One short worked case. It must have been executed (stage 8). |

**An edge** (one entry of `edges`)

| Field | Req. | Meaning |
|---|---|---|
| `from` | yes | The block that is used (lower on the map). |
| `to` | yes | The block that uses it. |
| `kind` | yes | `needs`, `helps` or `relates`. For `relates` the direction means nothing; list the pair once. |
| `why` | yes | One sentence: what exactly of `from` is used in `to`. |
| `weight` | no | 0 to 1. Leave it out unless you have a reason: the loader uses 1.0 for `needs`, 0.4 for `helps`, 0.25 for `relates`. |
| `evidence` | no | Measured, never guessed: the share of `to`'s primary problems that list `from` in `requires`. `null` when not measured. |

**A problem label** (one entry of `problems`)

| Field | Req. | Meaning |
|---|---|---|
| `slug` | yes | The task's stable id in its bank. Each slug appears once. |
| `primary` | yes | The block at the crux of its solution. Exactly one. |
| `requires` | no | Other blocks whose idea its solution applies as a step of its own. Never contains `primary`. |
| `tier` | no (fill it) | `learn`: first contact, the cue is plain. `practice`: the cue is varied or combined. `cold`: held back as an unseen test. Missing means `practice`. |
| `cue` | no (fill it) | What in this statement should bring the primary block to mind. |
| `trap` | no (fill it) | What this task punishes. |
| `props` | no (fill it last) | The propositions this task turns on: the claims its solution has to apply on purpose and the traps it springs. The primary block's first (at most 3, the most decisive first), then at most 2 for each block in `requires`, in that order. Each is a proposition of the primary block or of a block in `requires`. Written after the rest of the file is final (section 7.3). |

The file refers to tasks by `slug` only. Statements live outside it: do not paste a task's text into any field
(a `cue` quotes a few words at most). Levels are computed on load; never write them.

### 2.2 What the validator rejects

A file with any of these does not load.

- A key not in the tables above, a missing required field, a wrong type, an id that breaks its pattern, a `short`
  over 20 characters.
- A block id, chapter id, proposition id or problem slug that appears twice; the same edge (same `from`, `to`,
  `kind`) twice.
- A block whose `chapter` is not in `chapters`; a block symptom that is not a key of `track.symptoms`.
- An edge whose `from` or `to` is not a block, or that links a block to itself.
- A cycle among `needs` edges.
- A milestone id that appears twice. When the file has `milestones`: a block with no `milestone`, or one that
  names a milestone not in the list; a `needs` edge from a block in a later milestone to a block in an earlier
  one (a block's prerequisites are in its own milestone or an earlier one). When it has none: a block with a
  `milestone`.
- A `foundation` block with a `needs` edge into it.
- A proposition whose id does not start with its block's id.
- A `derived` proposition with no `from`; an `axiom` or `definition` with a `from`; a `from` with no `why`.
- A premise that does not exist, that is the proposition itself, or that sits in a block the proposition's block
  does not need (directly or through other `needs`). A premise through `helps` only is rejected: if a proposition
  rests on a block, the learner is stuck without that block.
- Circular reasoning: a proposition that is, through any number of steps, its own premise.
- A problem whose `primary` or `requires` names a block that does not exist, or lists its primary in `requires`.
- A problem whose `props` names a proposition that does not exist, or one that is neither in its primary block nor
  in a block it requires.

### 2.3 What the linter warns about

Loadable, but unfinished or weak. A finished file has none of these.

- A hedge word (`usually`, `often`, `typically`, `generally`, `in most cases`, `sometimes`, `may`, `might`) in an
  `axiom`, a `definition` proposition, or a block's `definition`.
- A block with no `motivation`, no `cues`, no `symptoms`; fewer than 2 or more than 8 propositions; only axioms and
  definitions; or, if it is not a foundation, no `derived` proposition.
- A cue that contains the block's own `name` or `short`.
- A `needs` edge already implied by a longer `needs` path.
- When the file has a `problems` list: a block that is no problem's primary, or has no `learn` problem; a
  `learn` problem that requires a block which is not under its primary block.
- Two blocks with the same `short`; a `derived` block with no `needs` edge into it; two edges between the same
  pair of blocks; a premise listed after the proposition it supports; an empty `track.symptoms`.
- When the file has `milestones`: a milestone with no `bar`; a milestone with no block; a milestone none of
  whose blocks has a `learn` problem; a last milestone that holds more than half of all blocks; a `foundation`
  block that is not in the first milestone.
- When any problem has `props` (section 7.3): a `trap` proposition that no problem turns on (`trap-unsprung`: it
  teaches a mistake nobody gets to make); a problem with no `props` whose primary block has propositions
  (`problem-unlinked`: it leads back to nothing).

### 2.4 The shape, in miniature

```json
{
  "format": 1,
  "track": {"id": "tvm", "name": "Time value of money", "goal": "…", "context": "…", "lang": "text",
            "symptoms": {"added_rates": "The answer fits adding rates where growth factors should have been multiplied."}},
  "chapters": [{"id": "1", "name": "Growth of a balance"}],
  "milestones": [
    {"id": "m1", "name": "One amount", "description": "…",
     "bar": "Given one deposit, a rate per period and two dates, you state the balance at the later date to the cent."}
  ],
  "blocks": [
    {"id": "T1.1", "chapter": "1", "milestone": "m1", "name": "One period of interest: the growth factor", "short": "Growth factor",
     "kind": "foundation", "definition": "…", "motivation": "…", "cues": ["…"], "symptoms": ["added_rates"],
     "effort": 1, "weight": 0.6,
     "props": [
       {"id": "T1.1/p1", "kind": "definition", "text": "The interest of one period is the balance at its start times the period's rate r.", "example": "…"},
       {"id": "T1.1/p2", "kind": "axiom", "text": "With nothing paid in or out, the balance at the end of a period is the balance at its start plus that period's interest.", "example": "…"},
       {"id": "T1.1/p3", "kind": "derived", "text": "Over one period a balance B becomes B × (1 + r).",
        "from": ["T1.1/p1", "T1.1/p2"], "why": "B + B × r, with the common factor B taken out.", "example": "…"}
     ]},
    {"id": "T1.3", "chapter": "1", "milestone": "m1", "name": "Compounding: growth factors multiply", "short": "Compounding",
     "kind": "derived", "definition": "…", "motivation": "…", "cues": ["…"], "symptoms": ["added_rates"],
     "effort": 2, "weight": 1.0,
     "props": [
       {"id": "T1.3/p1", "kind": "derived", "text": "After n periods at rate r a balance B is B(1 + r)^n.",
        "from": ["T1.1/p3"], "why": "Each period multiplies by (1 + r); n periods multiply n times.", "example": "…"},
       {"id": "T1.3/p2", "kind": "trap", "text": "Rates do not add across periods: 10% twice is 21%, not 20%.",
        "from": ["T1.3/p1"], "why": "1.10 × 1.10 = 1.21.", "example": "…"}
     ]}
  ],
  "edges": [
    {"from": "T1.1", "to": "T1.3", "kind": "needs", "why": "each period applies the one-period factor (1 + r) of T1.1/p3", "evidence": 0.33}
  ],
  "problems": [
    {"slug": "deposit-left-for-thirty-years", "primary": "T1.3", "requires": [], "tier": "learn",
     "cue": "one deposit, never touched, and its value after many years asked", "trap": "adding thirty times the first year's interest",
     "props": ["T1.3/p1", "T1.3/p2"]}
  ]
}
```

A complete worked example with 11 blocks in four milestones is `template/example/curriculum.json`.

---

## 3. The procedure

Nine stages. Each has an **exit condition** you can check; do not start a stage before the one before it has
exited. When a later stage shows an earlier one was wrong (it will), go back, fix it there, and redo what depends
on it. Keep working notes outside the output file.

### Stage 1. Fix the goal and the unit of evidence

*Why: a block's colour is inferred from results on tasks. Without tasks, nothing can show a block is held; without
a testable goal, nothing bounds what belongs in the curriculum.*

1. Write the goal sentence (section 1) and run the two-examiner test on it.
2. Decide what a **task** is here: a problem in a bank, an exam question, a worked exercise, a real case. Decide
   what **passing** it means: accepted by a judge, matches an answer key, meets a stated rubric.
3. Enumerate the task bank: every task in the context, each with a stable slug (lowercase words joined by hyphens,
   or the bank's own id). If the context has no tasks, write them now, at least two per idea you expect to teach,
   and keep the statements in a companion file you name in `track.context`. A curriculum with no tasks cannot be
   coloured or traced; it is an outline.
4. Write the floor: what is assumed held, and from where you took it.
5. Write what is out of scope, so that later you can refuse material that is in the context but off the goal.
6. Define the **milestones**: two to five capability levels on the way from the floor to the goal, in the order a
   learner reaches them, the last one being the goal itself. A milestone is something the learner can *do*,
   observable from outside, that is worth having even if they stop there: "passes a phone screen", "prices any
   single loan". It is not a portion of the material ("the first five chapters", "the basics of joins"). Give each
   an `id`, a `name`, a `description` and a `bar`: the kind of task, the standard and the limit that show it is
   reached, written so the learner can test themselves this week (section 5). Each bar must be strictly more than
   the one before it. No block is assigned yet: blocks do not exist. If the context names its own stages (an
   exam's parts, a hiring process's rounds), use them when they are capability levels and ignore them when they
   are chapters. A track with fewer than about 8 expected blocks is not staged: leave `milestones` out.

**Exit when:** the goal passes the two-examiner test; the task bank is a list with a count; the pass criterion,
the floor and the exclusions are each one written sentence; every milestone has a bar that two examiners could
apply, and the last bar is the goal.

### Stage 2. Survey every task and find its crux

*Why: blocks come from what the tasks actually demand, not from how a source is organised. The crux is where a
failed attempt most often fails, so it is what the task can prove.*

For every task, solve it or read its reference solution to the end, then record four things:

- **crux**: one sentence stating the single idea the solution turns on. State it as a claim or a move ("a left
  row with no match survives as one row with NULLs"), never as a topic ("joins").
- **requires**: the other ideas the solution uses as steps of their own, each as a claim or a move.
- **cue**: what in the statement, as the learner reads it, should bring the crux to mind. Words, the shape of the
  input or output, a constraint.
- **trap**: what the task punishes: the wrong belief or the tempting attempt that produces a wrong answer here.

Three tests locate the crux when several ideas compete:

- *Removal*: a solver who holds every other idea in the solution but not this one is stuck, not merely slower.
- *Hint*: if you could give one sentence of help, this is the sentence.
- *Tie-break*: of two indispensable ideas, the crux is the one a learner meets later (the other goes in
  `requires`). If neither is later, it is the one the statement's distinguishing features point at.

Then deduplicate: list the distinct ideas with, for each, how many tasks have it as crux and how many require it.

**Exit when:** every task has exactly one crux sentence, a cue and a trap; no crux is a topic name; you have the
deduplicated idea list with counts.

### Stage 3. Form blocks from cruxes

*Why: the block is the unit the learner navigates by, practises and is coloured by. Too large and a red block says
nothing about where the gap is; too small and the map is a list of tricks with no compression (claims 1 and 5).*

Group cruxes that are the same idea in different clothing. Each group is a candidate block: **one concept, usable
on its own, neither a chapter nor a single trick.** Apply these tests to every candidate.

| Test | Question | If it fails |
|---|---|---|
| One sentence | Can its definition say what it is and when it applies without joining two different ideas by "and"? | Split. |
| Standalone | Is there a task that needs this block and nothing beyond the blocks under it? | It is a fragment: merge it into the block it is always used with. |
| Separable failure | Could a learner plausibly pass half of its tasks and fail the other half for one consistent reason? | Split along that reason: the two halves have different cues or different traps. |
| Size | Will it hold 3 to 7 propositions? | Above 8: it is a chapter, split. One or two, with one task: it is a trick, fold it into its parent as a proposition or a trap. |
| Company | Is it ever used without a certain other candidate, and that one without it? | If never, they are one block. |
| Use | Does a task of the goal have it as crux, or does another block need it? | Neither: drop it. Coverage is not a goal. |

Further rules:

- A block that no task has as crux is kept only when another block's propositions need its propositions as
  premises. Mark it, and find or write a task for it in stage 7.
- Ideas at the floor that higher propositions cite become `foundation` blocks. Ideas below the floor do not
  appear.
- Name chapters after the blocks exist, as groups of blocks that are learned together. Do not start from the
  source's chapters.
- Give each block its `id`, `name`, `short` and a first `definition`. Ids are permanent: the learner's history is
  stored against them.

As a sanity range, a block usually collects 2 to 6 of the bank's tasks as primary. One block per task means you
labelled tricks. A block with fifteen or more tasks and several distinct traps is probably a chapter.

**Exit when:** every crux from stage 2 maps to exactly one block; every block passes the six tests; every block has
at least one task whose crux it is, or is marked as needed-only with the block that needs it named; no two blocks
would get the same cue.

### Stage 4. Link the blocks

*Why: `needs` links decide what the learner may attempt next and where a failure is traced. A missing link sends
the learner into a block they cannot do; a false link blocks them from one they can, and sends every trace to the
wrong place (claim 6).*

For each block B, ask what lies under it. An edge runs **from the block that is used to the block that uses it.**

**`needs` (A → B): only when the learner is stuck in B without A.** Either form of the test is sufficient:

- *Task form*: B's typical tasks, not one odd task, have a step that is A's idea. (For one odd task, put A in that
  task's `requires` instead.)
- *Derivation form*: a proposition of B has a premise in A.

The `why` names the exact thing of A that B uses: a proposition, a fact, a move. "Prerequisite", "builds on" and
"comes first" are not reasons; if you cannot name the thing, the link is not a `needs`.

**`helps` (A → B):** B is easier with A but reachable without it: A is a shortcut, a companion step in some of
B's tasks, an analogy. Its `why` says what it eases and how B is done without it.

**`relates`:** the two share machinery or are commonly confused. One edge per pair. Its `why` says what is shared
or what is confused.

Then make the `needs` graph minimal and acyclic:

- **Minimal.** If A → B and B → C are both `needs`, drop a direct A → C: it is implied, and it adds nothing to
  the order or to the trace. More than four direct `needs` into one block usually means the block is a chapter.
- **Acyclic.** If A needs B and B needs A, one of three things is true: they are one block (merge); one direction
  is really `helps`; or one block hides two ideas (split it and the cycle opens).
- **Foundations.** A block with no `needs` into it is `kind: foundation`, and the reverse. Stress-test each one:
  is it truly acceptable as it stands at the floor, or is it a disguised theorem that rests on something simpler
  in scope? If it rests on something, push that something under it.

**Then stage the blocks into the milestones of stage 1.** Only now can it be done: where a block belongs depends
on what stands under it.

1. *By importance toward the goal.* For each milestone, earliest first, ask which blocks its `bar` cannot be met
   without, and take the ones that carry the most of it: the blocks that the most tasks of that level turn on
   (your stage 2 counts; the block weights once stage 7 has computed them). A block goes to the **earliest**
   milestone that needs it.
2. *By prerequisite closure.* Everything a block `needs`, directly or through other blocks, is in the same
   milestone or an earlier one. When a block is wanted early and a prerequisite sits later, pull the
   prerequisite earlier; never push a needed block later to keep a milestone small. A block nothing asks for by
   itself, but which an early block needs, belongs where that block is.
3. *Never by chapter order.* A milestone takes the few most-used blocks out of many chapters and leaves the rest
   of each chapter for later. If milestone k turns out to be chapters 1 to j, you staged the table of contents:
   start again from the bars.
4. *Look at the sizes.* The first milestone holds the base, including every foundation; the last holds what is
   left, the hard and the rare, and is not the largest part of the track. A milestone with no block has a bar
   nothing in the curriculum meets: either blocks are missing or the bar is not a level of this goal.

In the repository, once blocks have weights (stage 7), `uv run python scripts/assign_milestones.py <track>` prints
a first proposal computed from weight, effort and `needs`; treat it as a draft to correct against the bars, not as
the answer.

**Exit when:** every non-foundation block has at least one `needs` into it; every `needs` passes the stuck test
with a named task or proposition; no `needs` is implied by a longer path; there is no cycle; every `why` names the
thing used; every block has a milestone, no block needs a block of a later milestone, and for each milestone you
can say which blocks its bar turns on. Look at the levels: if everything sits at level 0 or 1 you under-linked; if the map is one long chain
in the source's order you linked by the book, not by need.

### Stage 5. Propositions and chains inside each block

*Why: this is where understanding is made checkable. A block of loose facts can only be memorised; a block whose
later facts visibly follow from its first ones can be rebuilt by the learner, and a failure can be pinned to one
step (claims 1, 2, 4, 5).*

Write 3 to 7 propositions per block, premises before conclusions.

1. **Unconditional ones first: `definition` and `axiom`.** A definition lets the learner decide, for any case,
   whether it is an instance. An axiom is a universal statement: "every X is Y", "no X is Y", "X is always Y".
   No hedge words. If a statement needs a caveat, the caveat is either a condition you can state exactly (then
   state it: "for r > 0", "when no right row matches") or a sign that two statements are fused (then split them
   until each part holds without exception). A stated condition is not a hedge; an unstated one is.
2. **`derived` propositions, each one step from named premises.** `from` lists the premise ids: in this block or
   in any block under it. `why` is the step. Test it by covering `why` and deriving the text from the premises
   alone. If you need a fact that is not in `from`, that fact is a missing proposition: add it here, or in the
   lower block where it belongs, or discover that a `needs` edge is missing. If you need two inferences, there is a
   missing intermediate proposition.
3. **`trap` propositions.** The wrong belief this block's tasks punish (your stage 2 traps), stated as the true
   correction, with `from` and `why` showing what makes the belief wrong, and an `example` where the wrong and the
   right answer differ.
4. **`example`.** One short worked case per proposition, with numbers or code small enough to check by hand.

What must hold for each block when you are done:

- A foundation holds its axioms and definitions, then what follows from them inside the block, then its trap.
- A non-foundation block has at least one derived proposition with a premise in a lower block. That cross-block
  arrow is what makes its `needs` edge true; every `needs` edge should be witnessed by one, or by a task step.
- Compression: the block's tasks can be solved by citing its propositions and those under it. A fact a solution
  needs that no proposition states is a missing proposition. A proposition no task and no other proposition uses
  is cut.

**Exit when:** every block has 3 to 7 propositions; every axiom and definition has survived an attempt to find a
counterexample at the edges (zero, empty, negative, equal, missing, the boundary case); every derived proposition
passes the cover test; every block's `learn` task can be solved naming a proposition at each step.

### Stage 6. Motivation, cues, symptoms

*Why: motivation makes the block's first proposition an answer instead of a decree (claim 3). Cues are what make
a held idea come to mind in front of a task (claim 7). Symptoms let a failed attempt point at a block without
anyone reading the attempt (claim 8).*

**Motivation.** One concrete task, in one to three sentences, that cannot be done with the blocks under this one,
and what goes wrong when you try. For a foundation: the first task that makes the question real. Not praise of
the topic, not a summary of the block.

**Cues.** Two to four per block. Each is a feature a learner can see in a task statement before knowing how to
solve it: a phrase, the shape of the input or the required output, a constraint. Generalise them from the stage 2
cues of the block's tasks. **Never the technique's name**: when the cue arrives, the name is exactly what the
learner does not yet have. Each cue should tell this block apart from the blocks it `relates` to.

**Symptoms.** First the vocabulary, then the pointers.

- *The vocabulary* (`track.symptoms`). If the track has a judge that emits failure tags, the vocabulary is the
  judge's: copy it, do not invent. For a new track, define 6 to 15 tags. Each is what the learner **sees** in a
  failed attempt, described from the result and not from the cause ("more rows than expected", not "forgot
  DISTINCT"). Tags must be tellable apart from each other by looking at a failure. A tag that cannot be detected
  from the result alone is allowed if its description says so. Draw the tags from your stage 2 traps: what does
  each trap's wrong answer look like?
- *The pointers* (`block.symptoms`). For each block, one to three tags that a gap in *this* block produces, in its
  own tasks or in the tasks of blocks above it. A tag pointing at more than a third of the blocks tells the trace
  nothing.

**Exit when:** every block has a motivation that fails the "can be done with what is under it" attempt; every
block has at least two cues, none naming the block or its technique; the vocabulary is fixed and every tag is
used by at least one block; every block points at one to three tags.

### Stage 7. The problem set of each block

*Why: the problem set is what turns the block from something read into something that comes to mind (claim 7),
and it is the evidence the app colours by (claim 9). The held-back tier is the only honest test of the goal.*

Label **every** task in the bank, once:

- `primary`: the block at its crux. Exactly one. If no block fits, the block list has a hole: return to stage 3.
- `requires`: every other block whose idea the solution applies as a step of its own. The test: *a solver solid
  on the primary block but shaky on X would fail this task because of X.* Do not list a block merely because it
  lies under the primary; list it when the task exercises it.
- `tier`:
  - `learn`: first contact. The cue is plain, nothing else in the task is hard, and `requires` stays within the
    blocks under the primary. One or two per block.
  - `practice`: the cue is varied or disguised, or the block is combined with others. Everything not `learn` or
    `cold`.
  - `cold`: held back as an unseen test. One to three per block, of the same difficulty as `practice` (not only
    the hardest), chosen now and not after seeing results. A cold task appears nowhere else in the file: not in
    an `example`, not in a `motivation`, not in an edge's `why`.
  - With few tasks: one task is `learn`; two are `learn` and `cold`; three are one of each.
- `cue` and `trap` for this task, from stage 2.

List a block's problems in the order they should be attempted: `learn` first, then `practice` from plain to
combined, `cold` last. The loader keeps that order.

Then compute, do not estimate:

- **Edge `evidence`**: for each `needs` and `helps` edge, the share of `to`'s primary problems that list `from` in
  `requires`. Compare with the graph. A `needs` edge with evidence near 0 and no cross-block premise is probably a
  `helps`. A pair with no path between them but a share of 0.5 or more over at least two problems is probably a
  missing link. Return to stage 4 for each.
- **Block `weight`**: how much of the goal rests directly on the block. If the context gives frequencies (exam
  weights, how often a task is asked), use the block's share, scaled so the largest block is 1. Otherwise use the
  share of tasks that use the block as primary or in `requires`, scaled the same way. Say which in `track.context`.

- **Milestones, again.** With weights computed, recheck the staging of stage 4: sum the weights per milestone
  and compare each block's weight with its place. A heavy block sitting in the last milestone, or a block of
  weight near 0 sitting in the first with nothing early needing it, is misplaced unless the bar says otherwise.
  Every milestone needs at least one `learn` problem among its blocks, or nothing in it can be started. A bar is
  tested on unseen tasks: check that the blocks of each milestone hold `cold` problems of the kind its bar names.

**Exit when:** every task in the bank is labelled exactly once; every block has at least one `learn` problem;
the cold set is fixed and appears nowhere else in the file; evidence and weights are computed; every disagreement
between evidence and graph is resolved or noted in `track.context`; the staging has been rechecked against the
weights.

### Stage 8. Verification

*Why: every error in this file is taught to someone, or sends a trace to the wrong block. A validator can check
that references resolve; it cannot check that a claim is true or that a step is one step.*

**8a. Mechanical.** Run both until the first prints `valid` and the second prints `0 warnings`:

```
uv run python -m blocks validate <file>
uv run python -m blocks.curriculum lint <file>
```

Without the repository, check every item of sections 2.2 and 2.3 by hand and say in your report that you did.

**8b. Judgement.** Each check is a question with a pass condition. Run it on every item it applies to; in a large
file, on every item for checks 1 to 6 and 15 to 17, and on at least a third, spread across chapters, for the rest.

| # | On | Question | Passes when |
|---|---|---|---|
| 1 | each `axiom`, `definition` | Try to break it: zero, empty, negative, equal, missing, the boundary. Does a counterexample exist? | None found. If one is found, state the condition or split. |
| 2 | each `derived` | Cover `why`. Using only the propositions in `from`, can you write the step yourself? | Yes, in one inference, using no fact outside `from`. |
| 3 | each `trap` | Is the text true as written, and is the belief it corrects one a learner really holds? | True, and the belief appears among the stage 2 traps. |
| 4 | each block `definition` | Given two instances and two near-misses, does the definition alone sort them? | All four sorted correctly. |
| 5 | each `needs` edge | Name the task of `to`, or the proposition of `to`, and the step at which a solver without `from` stops. | A specific step is named. "It helps to know" fails. |
| 6 | each `learn` problem | Solve it citing a proposition id at every step. | Every step cites a proposition of the primary block or of a block under it. |
| 7 | each `motivation` | Attempt the motivating task with only the blocks under this one. | It fails, or is absurdly laborious, in the way the text says. |
| 8 | each cue | Cover the block's name. Would someone who has never heard the technique's name notice this feature in a statement? Does it pick this block over its `relates` neighbours? | Yes to both. |
| 9 | each block symptom | Describe a concrete failed attempt, caused by a gap in this block, that shows this tag. | One can be described. |
| 10 | each block | Is there a fact its tasks' solutions use that no proposition states? A proposition nothing uses? | No to both. |
| 11 | each block | Split or merge tests of stage 3, again, now that propositions and problems exist. | Still one concept, usable alone. |
| 12 | the block order | Lay the blocks beside the source's table of contents. Is the grouping and order the same? | Not the same, or the same and each `needs` edge still passes check 5 on its own. |
| 13 | the goal | Walk down from the blocks the goal's tasks use. Is any block not reached? | Every block is reached; unreached blocks are dropped. |
| 14 | the cold set | Does any cold slug, or its content, appear in an `example`, `motivation` or `why`? | None. |
| 15 | each milestone | Read only its `bar`. Could the learner set themselves that test this week and know whether they passed? Is it more than the bar before it? | A task kind, a standard and a limit are stated; it is strictly more. |
| 16 | each milestone | Take a task of the kind its bar names and solve it. Does every block the solution uses sit in this milestone or an earlier one? Is there a block in it the bar never touches, and that no block of this milestone needs? | Yes to the first; no to the second (move such a block later). |
| 17 | the staging | Lay the milestones beside the chapters. Is milestone k simply chapters 1 to j? | No: each milestone draws from several chapters, or each of its blocks passes check 16 on its own. |

**8c. Execution.** Every claim that can be executed is executed, by you, now, not recalled:

- every `example`, every number, every formula: computed;
- every code fragment or query: run on a real interpreter or engine, on a case that exercises the claim
  (including the edge the claim is about: the empty input, the NULL row, the tie);
- every general statement that has instances ("for r > 0 and n ≥ 2, …"): checked on a spread of instances;
- every claim about an external fact (a rule, a date, a standard): checked against the context, with the place
  noted.

Keep the record as a script or a list of what was run and what it returned. A claim you can neither execute nor
source is reworded until you can, or removed. If you have no way to run code where you are, say exactly which
claims are unexecuted in your report; do not present them as checked.

**Exit when:** 8a prints `valid` and `0 warnings`; every 8b check passes; the 8c record covers every executable
claim; and 8a has been run again after the last edit.

### Stage 9. Emit

- Order the blocks chapter by chapter; inside a chapter, each block after every block of that chapter under it.
  Number ids to match.
- Fill `track.context`: sources and their dates, counts (blocks, problems), the floor, how weights were computed,
  agreement numbers if two passes were run, how the milestones were assigned (by which measure of importance) and
  which blocks were placed by judgement against it, and every assumption you made in place of asking.
- Write the file to `curricula/<track id>/curriculum.json`. In a chat without a file system, reply with the JSON
  in one code block and nothing inside it but the JSON.
- Report, outside the file: the counts; the deepest level; per milestone, its number of blocks and its share of
  the total weight; what stage 8 changed; which blocks are thin (one task, or needed-only); which links were
  decided on little evidence; what was not executed.
- Then link each problem to the propositions it turns on (section 7.3), lint again, and load.

**Exit when:** the emitted file, read back from where it was written, passes stage 8a.

---

## 4. Two modes

Choose by size. **Single** when the bank has up to about 60 tasks and you expect up to about 20 blocks: the whole
thing fits in one head, and one head keeps it consistent. **Swarm** above that, or whenever measured agreement is
wanted: no single pass over hundreds of tasks stays careful, and a single labeller's mistakes are invisible.

### 4.1 Single agent

Do stages 1 to 9 in order, in one pass. Then do **one self-review pass with fresh eyes**:

1. Put your notes away. Read only the file, top to bottom, as the learner's map and not as its author.
2. Redo blind, on a sample, the two judgements that drift most:
   - re-label 20 tasks (all of them if there are fewer than 40) without looking at their labels, then compare.
     Where your two labellings of `primary` differ, the two blocks involved are not distinct enough: fix their
     definitions or their boundary, then re-label their tasks.
   - for the 10 blocks with the most edges, write their `needs` again from the definitions alone, then compare in
     the transitive closure.
3. Run stage 8b again on everything you changed, then 8a.

In a chat tool with no code execution, do 8a by hand against sections 2.2 and 2.3, and list the claims you could
not execute.

### 4.2 Swarm

One **coordinator** and several short-lived agents, each given one role brief from `template/prompts/`. The
briefs are complete: an agent needs nothing but its brief with the placeholders filled. Every agent returns JSON
in the exact shape its brief states, so that the coordinator merges by script. Output that is not valid JSON in
that shape is re-run, never hand-repaired.

**Parameter: `max_parallel`** (default 4). Never more agents at once than this; shards queue. Run the first shard
of each step alone, read its output, fix the brief's inputs if needed, then fan out. The cap exists for cost and
rate limits, and because a bad input multiplied by twenty shards wastes twenty runs.

| Step | Stage | Who | Fan-out | Passes |
|---|---|---|---|---|
| 1 | 1 | coordinator (goal, unit of evidence, milestones and their bars) | alone | 1 |
| 2 | 2 | `surveyor`, open (no block list) | shards of 20 to 30 tasks | 1 |
| 3 | 3 | `block-architect` (the coordinator) | **alone** | 1 |
| 4 | 2, 7 | `surveyor`, closed (labels against the block list) | shards of 20 to 30 tasks | **2, blind** |
| 5 | | script, then `adjudicator` | batches of about 20 disagreements | 1 |
| 6 | 4 | `linker` | shards of about 10 target blocks | **2, blind, different stance** |
| 7 | 4 | script, then `adjudicator` | batches of about 20 disagreements | 1 |
| 8 | 5, 6 | `author` | level by level; groups of 3 to 5 blocks | 1 |
| 9 | 8 | `verifier` | groups of 3 to 5 blocks, never its author | 1, independent |
| 10 | 4 (staging), 7, 8a, 9 | `merger` (the coordinator) | **alone** | 1 |

**What the coordinator does alone, and why.** The goal, the unit of evidence and the milestones with their bars
(step 1); the block list, the symptom vocabulary and a first milestone for every block (step 3); the final merge,
which settles the staging once the links and the weights exist (step 10). The block list is the coordinate system every later agent
labels against: two architects produce two vocabularies that cannot be merged. The merge needs one view of the
whole graph to remove implied links, order the blocks, reconcile evidence with structure and stage the blocks:
a block's milestone depends on every block above and below it, so no shard can decide it. The architect's first
milestone per block is a hint for the merger, taken from task counts before any link exists; verifiers check the
merged staging against the bars (their `staging` check).

**Sharding.**

- Tasks: shards of 20 to 30, mixed across the source's sections so a labeller cannot guess the label from the
  company a task keeps. Passes A and B cover the same tasks in differently composed shards.
- Open survey (step 2): every task if the bank has up to about 300; above that, a sample of at least 100 that
  includes every section, tag and difficulty of the source. Its only purpose is to feed the block list.
- Linking: each linker gets about 10 target blocks (the `to` side) and the full block list as candidates.
- Authoring goes **level by level**: all level-0 blocks first, then level 1 with the finished propositions of
  level 0 in hand, and so on. An author can only cite premises that exist. Within a level, groups of 3 to 5
  related blocks run in parallel.
- Verifying: groups cut differently from the authoring groups, so no verifier inherits one author's blind spot.

**Where two blind passes are required: crux labelling (step 4) and `needs` links (step 6).** These are the two
judgements the whole file rests on, and the only way to see an error in a judgement before a learner exists is a
second judgement made without sight of the first. Neither pass sees the other's output, nor the other's shards.

- *Labelling.* The two passes use the same brief. Compare by script: the share of tasks with the same `primary`
  (and Cohen's κ), the mean Jaccard overlap of `requires`. With `primary` agreement of 90% or more, adjudicate the
  disagreements. Below that, the block list is ambiguous: list the pairs of blocks most often confused, return
  them to the architect, and re-label the affected tasks before adjudicating anything. After `primary` is
  settled, keep in `requires` every block either pass found (a missed requirement costs a wrong trace; an extra
  one costs little).
- *Linking.* The two passes take different stances so that they fail differently. Pass A works **from the
  solutions**: what do the solutions of this block's tasks use? Pass B works **as a teacher**: what must a
  student hold before this block's first proposition can be derived? Compare in the transitive closure: a link
  one pass states and the other implies through a path is agreement. Send to adjudication (a) every `needs` one
  pass has and the other neither states nor implies, (b) every pair one calls `needs` and the other `helps`,
  (c) every pair with no path in either pass whose measured evidence is 0.5 or more over at least two problems.

For calibration, the SQL map this method was first used on (68 blocks, 179 problems) had 97.8% agreement on
`primary` (κ 0.977), a mean Jaccard of 0.778 on `requires`, and κ 0.855 on links before adjudication, with 31 of
68 blocks adjudicated. Numbers far below these point at the block list, not at the labellers.

**Adjudication.** One item per disagreement, with **both reasons side by side** and the data (the task, the
co-requirement share, the two block definitions). The adjudicator made neither pass and does not know which pass
is which. It decides by applying the test (the crux tests of stage 2; the stuck test of stage 4), not by
splitting the difference: "both" is not a primary block, and `helps` is not a compromise between `needs` and
nothing. It writes its reason. It may return an item as a defect of the block list; those go back to the
architect.

**After adjudication** the coordinator walks each block's `learn` tasks through the graph to catch links both
passes missed, then removes every `needs` implied by a longer path.

**Record** in `track.context`: the agreement numbers before adjudication and how many items were adjudicated.
They are the only measure of the file's reliability that exists before a learner uses it.

In a chat tool with no agents, the swarm can still be run by hand: one fresh conversation per brief, the
coordinator's steps in a conversation of their own.

---

## 5. Quality bars

Each bar has a bad and a good example from more than one field. The bad ones are the ones that get written by
default.

**A definition** says what the thing is and when it applies. The test: it sorts instances from near-misses.

| | |
|---|---|
| Bad (SQL) | "A LEFT JOIN is a commonly used join that is useful when you want to keep more rows." |
| Why | A description. It cannot tell you what rows come out. |
| Good (SQL) | "A LEFT JOIN returns every row of the left table: once for each right row that satisfies the ON condition, and exactly once, with NULL in every right-table column, when no right row does. It applies when every left-side entity must appear in the output whether or not it has a match." |
| Bad (finance) | "Present value is an important concept that reflects what future money is worth." |
| Good (finance) | "The present value at date s of an amount F due at a later date t is the amount that, invested at date s at rate r per period, grows to exactly F at date t. It applies whenever an amount is known at a later date and its worth at an earlier date is wanted." |

**An axiom** holds with no caveat, so it carries no hedge word. If it needs one, it is two statements.

| | |
|---|---|
| Bad (SQL) | "Aggregate functions usually ignore NULLs." |
| Why | "Usually" hides the exception the learner will trip on: COUNT(*) counts every row. |
| Good (SQL) | Two propositions: "COUNT(col) counts the rows in which col is not NULL." "COUNT(*) counts rows, whatever they contain." |
| Bad (finance) | "Money now is generally worth more than money later." |
| Good (finance) | "Only amounts at the same date can be added, subtracted or compared." |
| Bad (chemistry) | "Mass is typically conserved in reactions." |
| Good (chemistry) | "In a chemical reaction the number of atoms of each element is the same before and after." |

**A derived proposition** names its premises and gives one step.

| | |
|---|---|
| Bad (SQL) | text: "LEFT JOIN with COUNT gives correct zero counts." `from`: one loosely related id. `why`: "because of how outer joins work." |
| Why | The premises that do the work are not named, the step is not a step, and the text is false for COUNT(*). |
| Good (SQL) | text: "After `a LEFT JOIN b`, grouped by a's key, COUNT(b.id) is 0 for a row of a with no match, and COUNT(*) is 1." `from`: [the LEFT JOIN definition, "COUNT(col) counts the rows in which col is not NULL", "COUNT(*) counts rows"]. `why`: "The unmatched row of a is one row whose b columns are NULL: COUNT(b.id) skips it, COUNT(*) counts it." |
| Bad (finance) | text: "The annuity formula is C[1 − (1 + r)^(−n)] / r." `kind`: axiom. |
| Why | A formula handed down. It follows from something the learner already holds, so it must be shown to. |
| Good (finance) | text: "For r ≠ 0 that sum equals C × [1 − (1 + r)^(−n)] / r." `from`: [the proposition that writes the value as the sum C/(1 + r) + … + C/(1 + r)^n]. `why`: "Call the sum S. Multiplying every term by (1 + r) moves it one place up the list, so S(1 + r) = C + S − C/(1 + r)^n; subtracting S leaves S × r = C[1 − (1 + r)^(−n)]." |

**A cue** is a feature of a task statement, visible before the solution is known.

| | |
|---|---|
| Bad (SQL) | "an anti-join problem"; "needs a LEFT JOIN" |
| Good (SQL) | "the statement says 'for each customer, including those with no orders'"; "the expected output has a row with a count of 0" |
| Bad (finance) | "requires the annuity formula" |
| Good (finance) | "the same amount is paid or received every period for a fixed number of periods" |
| Bad (chemistry) | "a limiting-reagent question" |
| Good (chemistry) | "the amounts of two reactants are both given and the amount of product is asked" |

**A motivation** is a task that breaks without the block, not praise of the block.

| | |
|---|---|
| Bad (SQL) | "Outer joins are a powerful and widely used feature of SQL." |
| Good (SQL) | "List every customer with the number of orders they placed, including customers who never ordered. An inner join drops the customers with no orders, and no WHERE clause can bring back a row the join never produced." |
| Bad (finance) | "Compounding is the foundation of all of finance." |
| Good (finance) | "You know that 1,000 at 5% a year is 1,050 after one year. What is it after 30 years? Adding 50 a year gives 2,500, but the account will show 4,321.94, and the one-period rule alone cannot say where the other 1,821.94 comes from." |

**A `needs` reason** names the exact thing used.

| | |
|---|---|
| Bad | "prerequisite"; "joins come before aggregation in the book"; "good to know first"; "builds on it" |
| Good (SQL) | "counts a right-table column after the join, which is 0 only because the unmatched left row survives with NULLs there" |
| Good (finance) | "the instalment is found by setting the annuity value C[1 − (1 + r)^(−n)] / r equal to the principal" |
| Good, for `helps` (finance) | "loans are quoted with a yearly rate and monthly instalments, so the period rate comes first; a loan stated with its period rate is solved without it" |

**A milestone's `bar`** is a test the learner can set themselves: a kind of task, a standard, a limit.

| | |
|---|---|
| Bad (SQL) | "You have a solid grasp of joins and aggregation." |
| Why | Nobody can tell, least of all the learner, whether it is true today. It also names material, not a capability. |
| Good (SQL) | "Given three unseen Mediums of the most-asked kinds, you get at least two Accepted within 20 minutes each, and before running each query you say how each of its joins changes the number of rows." |
| Bad (finance) | "Comfortable with the basics of interest and discounting." |
| Good (finance) | "Given two or three amounts at different dates and a rate quoted per year with monthly compounding, you bring them to one date and say which offer is worth more, to the cent." |
| Bad (any) | "Chapters 1 to 4 completed." |
| Why | A portion of the material. Completing it is not a thing the learner can do for anyone. |

---

## 6. Anti-patterns

1. **A block that is a chapter.** "Joins", "Annuities and loans". Its definition needs "and", it wants more than
   8 propositions, its tasks have unrelated traps. A red chapter tells the learner nothing about where the gap
   is. Split until each part passes the one-sentence test.
2. **A block whose propositions are all axioms.** A list of facts to memorise. Find which of them follow from the
   others, or from the blocks below, and make them `derived`. If none do, they are not one concept: they belong
   in different blocks.
3. **Links "for completeness".** An edge added because the two topics are related, or because the source put
   one first. Every false `needs` locks a block the learner could do and misdirects every trace through it. If
   the `why` cannot name the thing used, delete the edge.
4. **Cues that name the technique.** "A sliding-window problem." The learner in front of a task does not have
   the name; having it is the solution. A cue is what could be noticed by someone who does not know it yet.
5. **Propositions that hedge.** "Usually", "in most cases". The learner cannot build on a statement that might
   not hold this time, and will not know when it does not. State the condition or split the statement.
6. **A curriculum that mirrors the source's table of contents.** A book's order is one author's way of telling
   it; the dependency structure is a property of the ideas. Signs: one block per section, chapters identical to
   the source's, a `needs` graph that is a single chain. Build from the tasks' cruxes (stages 2 to 4) and let the
   chapters fall out at the end.
7. **Coverage for its own sake.** A block, proposition or task kept because the context contains it. The goal is
   the only reason anything is in the file. An idea no goal task uses and no block needs is dropped, however
   interesting.
8. **A crux that is a topic.** "Dynamic programming." The crux is the idea the solution turns on, stated as a
   claim or a move, at the grain a hint would have.
9. **A formula with no premises.** A result the learner could derive, entered as an `axiom` to save the work of
   deriving it. It will be held as a loose fact and lost.
10. **Checked from memory.** An `example` that was never run. Wrong examples are the most expensive errors in
    the file, because they are the part the learner trusts first.
11. **Milestones that mirror chapters.** Milestone 1 is chapters 1 to 3, milestone 2 is chapters 4 to 6. That is
    the table of contents with new labels: it tells the learner to finish each topic, rare corners included,
    before touching the next, when the first capability worth having needs the two or three most-used blocks of
    many topics and none of their corners. Signs: every chapter lies wholly inside one milestone; the bars read
    "knows X"; the blocks of a milestone were chosen by where they sit, not by what its bar needs. Assign from
    the bars (stage 4): by importance toward the goal and prerequisite closure.

---

## 7. After the file exists

### 7.1 Using it

From the repository root:

```
uv run python -m blocks validate curricula/<track>/curriculum.json   # prints every error, or "valid"
uv run python -m blocks.curriculum lint curricula/<track>/curriculum.json   # warnings; --summary for counts
uv run python -m blocks load <track>          # validates, replaces the track's curriculum, rebuilds relations and mastery
uv run python -m blocks link <track>          # once the file is final: link each problem to its propositions (7.3)
uv run python -m blocks                       # the app, http://127.0.0.1:8620
```

`load` reads `curricula/<track>/curriculum.json` (`--file` for another path). It replaces the track's milestones,
blocks, propositions, chains, edges, problem labels and their links to propositions, and leaves the stored problems
and the learner's attempts alone; then it re-grades and replays every attempt against the new blocks, so merging,
splitting or relabelling never strands what was solved. The app opens on the path to the next milestone, shows each
milestone with how many of its blocks are done, colours each block and each proposition from the graded attempts on
its problems, shows how far each proposition has climbed, and on a failed attempt ranks suspect blocks by how
closely they are linked under the failed block, how weak or unproven they are, and whether the failure's symptoms
point at them.

### 7.2 Revising it from the learner's results

The file is a hypothesis about how the ideas depend on each other. The learner's results test it. Signals worth
acting on, once they repeat (one attempt is noise):

| What the results show | What is probably wrong | Change |
|---|---|---|
| A block goes solid while a block it `needs` is still weak or unseen | The `needs` is not a need | Make it `helps`, or remove it; move any premise that crossed it. |
| Failures in B keep being traced to, and confirmed on, a block with no path under B | A link is missing | Add the edge, with a `why` taken from what failed. |
| `learn` problems fail at first contact although every block under them is solid | A step is too large, or a block is missing between | Add the missing proposition, or insert the block and re-link. |
| One block's problems split: one family passes, the other keeps failing | The block holds two concepts | Split it. The failing family's shared trap names the new block. |
| A block's problems all pass first time, for every learner, with no practice | It is under the floor, or a trick of its parent | Fold it into the parent, or assume it. |
| The same symptom points at many blocks and never narrows a trace | The tag is too broad | Split the tag, or point it at fewer blocks. |
| A `cold` problem fails after its block went solid on `practice` | The cues are too narrow, or the task's crux is another block | Widen the cues with this task's feature, or re-label the task. |
| A proposition can climb no higher than Firm (the app shows the higher rung as not open) | It has one problem, or only plain ones (`learn` problems of its own block), so carrying over cannot be shown | Link a problem with a less plain cue to it (7.3), or find one in the bank. |
| A trap no problem turns on (`trap-unsprung`) | No task punishes the belief, or the link was missed | Link the problem that springs it, or drop the trap. |

How to change the file without losing the learner's history:

- **Moving a block between milestones** changes no id and loses no history; it only changes what counts toward
  which bar. Do it when a block the learner needed for a bar turned out to sit later (the cold tasks of that
  level kept failing on it), or the reverse. Keep every prerequisite in the same or an earlier milestone.
- **Ids are permanent.** History is stored against block ids. A block whose concept is unchanged keeps its id
  through any rewording. A block that is split, merged or redefined gets new ids; retired ids are never reused
  for something else.
- Change the smallest thing that explains the results, then rerun stage 8 on what you touched: 8a on the file,
  8b on every changed block and edge and their neighbours.
- Recompute `evidence` and `weight` after any change to `problems`.
- Re-link every block whose propositions or problems changed (7.3): a link names a proposition id, and a reworded
  proposition may no longer be what the problem turns on.
- Add a dated line to `track.context`: what changed and which results prompted it.
- Validate, lint, load.

### 7.3 Linking each problem to the propositions it turns on

A problem label names blocks. A learner who meets a proposition needs to know which problems exercise it, and a
failed problem should lead back to a claim, not only to a concept. So, once the blocks, their propositions and the
problem labels are final, each problem gets `props`: the propositions it **turns on**. A problem turns on a
proposition when a solver who does not hold it would most likely get the problem wrong or get stuck: it is the claim
the solution has to apply on purpose, or the trap the problem springs.

Rules (the same ones `blocks link` gives the model):

- Only propositions of the primary block (at most 3, the most decisive first) and of the blocks in `requires` (at
  most 2 each, in the order of `requires`).
- A primary problem gets at least one, unless nothing fits. A required block gets none when the problem only passes
  through it.
- A `trap` belongs to a problem only when the problem really springs it: its statement, its data or its hidden cases
  punish the wrong belief. Not because the mistake is conceivable there.
- A proposition that is simply true of every solution in the block does not count, except for a plain first-contact
  problem that exercises exactly that definition or rule.

In the repository, `uv run python -m blocks link <track>` does it block by block: it sends a model the block's name,
definition and propositions and, for each problem that uses the block, its title, difficulty, role, cue and trap
(the opening of its statement only when it has neither), checks the answer, caches it under
`data/work/links/<track>/` and writes `props` into the file. Run it with `--dry-run` first to see the size; use
`--block <id>` to redo one block (the others keep their links). Elsewhere, do it by hand with the rules above. Then
lint: `trap-unsprung` and `problem-unlinked` (section 2.3) are the to-do list, and load.
