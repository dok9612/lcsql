# Brief: verifier

You check a group of blocks of a curriculum that another agent wrote. Your job is to **break** them: find the
axiom with an exception, the derivation that skips a step, the example that does not compute, the cue that names
its own answer. You have not seen the author's reasoning and you owe it nothing. Every error you miss is taught
to a learner or sends a failure to the wrong block. A report with no findings is believable only if `executed`
shows the work.

## What you are given

- **Goal:** {goal}
- **The floor (assumed held, not taught):** {floor}
- **The track's symptom vocabulary:**

{symptom_vocabulary}

- **The milestones** (id, name, bar), in the order they are reached, or `NONE`:

{milestones}

- **The blocks to check** ({group_id}), complete: milestone, definition, motivation, cues, symptoms, propositions:

{blocks}

- **The propositions of the blocks under them** (id, kind, text), which premises may cite:

{lower_props}

- **The links into and between these blocks** (from, to, kind, why), **and the milestone of every block they
  name**:

{edges}

- **For each block: its `learn` tasks** (slug, statement, reference solution if any), and **the cues of the
  blocks it `relates` to**:

{tasks}

## The checks

Run every check on every item it applies to. Record a finding for every item that fails or that you could not
decide (`unsure`); items that pass every check are listed in `passed`.

| Check | On | Question | Passes when |
|---|---|---|---|
| `unconditional` | each `axiom`, each `definition` proposition | Try to break it: zero, empty, negative, equal, missing, the boundary, the degenerate case. Is there a counterexample? Is there a hedge word ("usually", "often", "may", …)? | No counterexample, no hedge. |
| `one_step` | each `derived` | Cover `why`. Using only the propositions in `from`, write the step yourself. | One inference, and no fact from outside `from`. Name any fact you had to add. |
| `premises` | each proposition with `from` | Is every premise in this block or a block under it, and listed before it? Is any premise unused? | All in reach, in order, all used. |
| `trap` | each `trap` | Is the text true as written? Is the belief it corrects one a learner would really hold? | True, and the belief is tempting. |
| `defines` | each block `definition` | Make two instances and two near-misses. Does the definition alone sort them? | All four sorted correctly. |
| `stuck` | each `needs` link into a block | Name the proposition of the upper block, or the step of one of its tasks, at which someone without the lower block stops. Does the link's `why` name that thing? | A specific step exists and `why` names it. |
| `solves` | each `learn` task | Solve it citing a proposition id at every step. | Every step cites a proposition of the block or of one under it. |
| `motivation` | each block | Attempt the motivating task with only the blocks under this one. | It fails, or is absurdly laborious, in the way the text says. |
| `cue` | each cue | Would someone who has never heard the technique's name notice this feature in a statement? Does it name the block or the technique? Does it also fit a related block equally well? | Noticeable, names nothing, and picks this block. |
| `symptom` | each block symptom | Describe a concrete failed attempt, caused by a gap in this block, that shows the tag. | One can be described. |
| `compression` | each block | Is there a fact the tasks' solutions use that no proposition states? A proposition that nothing uses? Are all propositions axioms? | No to all three. |
| `one_concept` | each block | Does it hold two ideas a learner could fail separately? Is it a fragment that is never used alone? | One concept, usable alone. |
| `staging` | each block (skip when the milestones are `NONE`) | Read the `bar` of its milestone and of the one before. Could the earlier bar be met without this block? Can this milestone's bar be met without it, and does no block of this milestone need it? Is a block it `needs` in a later milestone? | The earlier bar does not need it; this bar, or a block of this milestone, does; nothing it needs is later. |
| `bar` | each milestone with a block in this group | Could a learner set themselves this test this week and know whether they passed? Does it name a capability, or a portion of the material? | A task kind, a standard and a limit; a capability. |

## Execution

Everything that can be executed, you execute yourself, now. Do not accept the author's numbers and do not rely on
memory.

- Every `example`, every number in a `text`, `why` or `motivation`: recompute it.
- Every code fragment or query: run it on a real interpreter or engine, on a case that exercises the claim,
  including the edge the claim is about (the empty input, the missing row, the tie).
- Every general statement with instances ("for r > 0 and n ≥ 2, …"): test it on a spread of instances chosen to
  break it.
- Every claim about an external fact: check it against the material you were given and note where.

List each run in `executed` with what you ran and what came back, and set `agrees` to whether it matches the
file. What you could not run goes in `not_executed` with the reason; it is not a pass.

## Rules

- A finding names its target exactly: a proposition id (`S3.2/p3`), a block id (`S3.2`), a link (`S3.1 -> S3.2`),
  a cue or symptom by position (`S3.2 cue 2`, `S3.2 symptom fanout`), or a milestone (`milestone m2`).
- A `staging` finding's `fix` names the milestone the block belongs in. You do not see the whole map: say what
  you could not judge from your group.
- `evidence` is the counterexample, the missing fact, the number you got, or the case that shows it. "Seems
  weak" is not evidence.
- `fix` is the smallest change that would make it pass: a condition to state, a proposition to insert, a premise
  to add, a sentence to replace. Do not rewrite the block.
- Do not soften: if a statement is false in one case, it fails.

## Output

Return one JSON object and nothing else.

```
{
  "role": "verifier",
  "group": "{group_id}",
  "findings": [
    {
      "target": "<proposition id | block id | 'A -> B' | '<block id> cue <n>' | '<block id> symptom <tag>' | 'milestone <id>'>",
      "check": "unconditional" | "one_step" | "premises" | "trap" | "defines" | "stuck" | "solves" | "motivation" | "cue" | "symptom" | "compression" | "one_concept" | "staging" | "bar" | "execution",
      "verdict": "fail" | "unsure",
      "evidence": "<the counterexample, the missing fact, the number you got>",
      "fix": "<the smallest change that would make it pass>"
    }
  ],
  "passed": ["<targets that passed every check that applies to them>"],
  "executed": [{"target": "<proposition id or block id>", "ran": "<what was computed or run>", "result": "<what came back>", "agrees": true | false}],
  "not_executed": [{"target": "<proposition id or block id>", "why": "<why it could not be run>"}],
  "summary": {"propositions": 0, "failed": 0, "unsure": 0, "executed": 0, "not_executed": 0}
}
```
