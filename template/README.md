# The curriculum template

Instructions that let an AI (Claude, ChatGPT, or a swarm of agents) turn **a context and a goal** into a
**curriculum file**: a graph of knowledge blocks, each with a few propositions wired by reasoning arrows and a
problem set, staged into milestones (capability levels on the way to the goal). The app in this repository loads the file, draws it as a map, colours blocks by the learner's
results and traces a failure back to the earlier block it most plausibly comes from. The rules the template
enforces are in `docs/PRINCIPLES.md`.

## Files

| File | What it is |
|---|---|
| `TEMPLATE.md` | The template. Self-contained: inputs, the file format, nine stages with exit conditions (milestones are defined with the goal in stage 1 and blocks are assigned to them in stage 4), the two modes, quality bars, anti-patterns, how to revise, and how to link each problem to the propositions it turns on (7.3). |
| `curriculum.schema.json` | The file format (JSON Schema). Authoritative. |
| `prompts/` | One brief per swarm role, with `{placeholders}` and an exact JSON output shape: `surveyor`, `block-architect`, `linker`, `adjudicator`, `author`, `verifier`, `merger`. |
| `example/curriculum.json` | A finished curriculum on a non-programming topic (time value of money: 11 blocks, 57 propositions, 6 levels, 4 milestones). Valid, zero lint warnings. |
| `example/verify.py` | The execution record for the example: every number and general claim in it, recomputed. |
| `../.claude/skills/curriculum/SKILL.md` | The Claude Code skill that runs the template in this repository. |
| `../blocks/curriculum.py` | `validate`, `lint`, `evidence`, `load`. |
| `../blocks/linker.py` | `blocks link <track>`: the propositions each problem turns on, asked of a model block by block, cached. |
| `../scripts/assign_milestones.py` | A first proposal for which block goes in which milestone, from weight, effort and `needs`. A draft to correct by judgement. |

## Two ways to run it

**In Claude Code, in this repository:**

```
/curriculum <context path or description> :: <goal>
```

It reads the template, picks single or swarm mode by the number of tasks, writes
`curricula/<track>/curriculum.json`, validates, lints and loads it.

**Anywhere else** (ChatGPT, another agent framework): paste `TEMPLATE.md`, then the context and the goal. The
reply is the JSON file. Save it as `curricula/<track>/curriculum.json` and run the checks below. For a large
context, run the swarm by hand: one fresh conversation per brief in `prompts/`, as section 4.2 of the template
lays out.

## The format in one table

| Part | Holds | Key fields |
|---|---|---|
| `track` | the curriculum's identity | `id`, `name`, `goal`, `context`, `lang`, `symptoms` (tag → what the learner sees) |
| `chapters` | display groups | `id`, `name` |
| `milestones` | capability levels on the way to the goal, in order | `id`, `name`, `description`, `bar` (what the learner can do when it is reached) |
| `blocks` | one concept each | `id`, `chapter`, `milestone` (the earliest milestone that needs it), `name`, `short` (≤ 20 chars), `kind` (`foundation` / `derived`), `definition`, `motivation`, `cues`, `symptoms`, `effort` 1–5, `weight` 0–1, `props` |
| `props` (in a block) | single claims | `id` (`<block>/p<k>`), `kind` (`axiom` / `definition` / `derived` / `trap`), `text`, `from` (premise ids), `why` (the one step), `example` |
| `edges` | block links, from the block used to the block using it | `from`, `to`, `kind` (`needs` / `helps` / `relates`), `why`, `weight`, `evidence` |
| `problems` | one label per task | `slug`, `primary` (one block), `requires`, `tier` (`learn` / `practice` / `cold`), `cue`, `trap`, `props` (the propositions it turns on, written last: `TEMPLATE.md` 7.3) |

## The checks

```
uv run python -m blocks validate <file>           # errors: the file cannot be loaded
uv run python -m blocks.curriculum lint <file>    # warnings: loadable, but unfinished or weak (--summary, --strict)
uv run python -m blocks.curriculum evidence <file> --write   # measure every needs / helps edge from the labels
uv run python scripts/assign_milestones.py <track> [--file <file>] [--cuts 0.30,0.62,0.87] [--verbose] [--write]
                                                  # propose a milestone for every block; then adjust by judgement
uv run python -m blocks link <track> [--dry-run] [--block S2.1]
                                                  # once the file is final: ask the AI which propositions each
                                                  # problem turns on; writes problems[].props (cached in data/work/links/)
uv run python -m blocks load <track>              # replace the track in the app (re-grades and replays the history)
uv run pytest tests/test_curriculum.py tests/test_links.py -q
```

- **validate** rejects what would break the app: unknown keys, dangling references, a cycle in `needs`, a
  foundation with something under it, a premise out of reach, circular reasoning, a block without a milestone
  in a file that has milestones, a block that needs a block of a later milestone, a problem linked to a proposition
  outside its primary and required blocks.
- **lint** reports what breaks a quality rule that needs no judgement: hedge words in axioms and definitions; a
  block with no motivation, cues or symptoms, with fewer than 2 or more than 8 propositions, with only axioms, or
  with nothing derived; a cue that names its block; a `needs` edge implied by a longer path; a block with no
  primary or no `learn` problem; a duplicated `short`; a milestone with no bar, no block or no `learn`
  problem; a last milestone holding more than half of the blocks; a foundation outside the first milestone; once
  problems are linked, a trap no problem springs (`trap-unsprung`) and a problem linked to nothing
  (`problem-unlinked`).
- **Stage 8 of the template** holds the checks neither can make: is each axiom unconditional, is each step one
  step, does each `needs` pass the stuck test, was each claim executed, can a learner test themselves against
  each milestone's bar, and does each milestone hold the blocks its bar needs and not simply some chapters.

## Milestones

A track is staged into a few capability levels, each with a `bar`. Every block belongs to the earliest milestone
that needs it, and everything it `needs` is in the same or an earlier one; a milestone is reached when every block
of it and of the earlier ones is done (solid, or its path problems solved on your own: `docs/CONTRACT.md` section
14). The `sql` and `dsa` tracks use the same four (`docs/CONTRACT.md`
section 8): `m1` Fundamentals, `m2` Screening, `m3` Fair chance, `m4` Confident. A file without `milestones`
stays valid, and its track is simply not staged.

A file bootstrapped mechanically (structure only, as `curricula/sql/curriculum.json` was) validates and then
lints with several warnings per block. That is the to-do list for authoring it.
