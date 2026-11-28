---
name: curriculum
description: Build or revise a block curriculum for this app (curricula/<track>/curriculum.json) from a context and a goal, by following template/TEMPLATE.md, then validate, lint and load it. Use when the user types /curriculum, or asks to turn a problem list, a syllabus, notes or a book into a curriculum, a block map or a learning track.
argument-hint: "<context path or description> :: <goal>"
---

# /curriculum

The user typed: $ARGUMENTS

Left of `::` is the **context** (a path, several paths, or a description of where the material is). Right of it
is the **goal**. If either side is missing, ask for it before doing anything else.

## The method

Read `template/TEMPLATE.md` in full, now, before anything else. It is the whole method: the inputs, the file
format, nine stages each with an exit condition (milestones are defined in stage 1 and blocks assigned to them
in stage 4), the two modes, the quality bars, and the last step, linking each problem to the propositions it
turns on (section 7.3). This skill only says how to run
it in this repository. Do not work from memory of it, and do not skip a stage's exit condition.
`template/example/curriculum.json` is a finished file to compare against; `docs/PRINCIPLES.md` is the reasoning
behind the rules.

## Running it here

1. **Inputs.** Read every file of the context. Run the template's two-examiner test on the goal; if it fails, ask
   the user for the four parts of a goal (template section 1) in one message. Choose the track id (lowercase,
   short). If `curricula/<track>/curriculum.json` already exists, this is a revision, not a fresh build: read it,
   run the linter on it, keep every block id whose concept is unchanged, fill what is missing and re-check what is
   there (template section 7.2). Tell the user which of the two you are doing.
2. **Mode.** Count the tasks. Up to about 60 tasks and about 20 expected blocks: single mode (template 4.1).
   More: swarm mode (template 4.2), with you as coordinator.
3. **Swarm mechanics.** Each agent is one Agent tool call whose prompt is one brief from `template/prompts/`
   (`surveyor`, `block-architect`, `linker`, `adjudicator`, `author`, `verifier`, `merger`) with every
   `{placeholder}` filled, and nothing else. `max_parallel` is 4 unless the user gives another number. Run the
   first shard of each step alone and read its output before fanning out. Keep every agent's JSON output as a
   file in your scratchpad directory and merge with a script; re-run a shard whose output is not valid JSON in
   the brief's shape. You do the block list and the final merge yourself. If the plan needs more than about 20
   agent runs, tell the user the number and wait for a yes.
4. **This repository's facts.**
   - Tracks `sql` and `dsa`: the symptom vocabulary is fixed by `docs/CONTRACT.md` section 6, because the judge
     emits those tags. Copy it unchanged into `track.symptoms`. `lang` is `postgresql` for `sql` (`docs/CONTRACT.md`
     section 9) and `python3` for `dsa`.
   - Their problems are in `data/blocks.db`, table `problem` (`slug`, `track`, `title`, `diff`, `content`). Read
     it read-only (`sqlite3 -readonly data/blocks.db`). Never write to it except through the load command below.
   - Tracks `sql` and `dsa` use the same four milestones, fixed by `docs/CONTRACT.md` section 8: `m1`
     Fundamentals, `m2` Screening, `m3` Fair chance, `m4` Confident (FAANG / Anthropic level). Keep those ids and
     names; write each `bar` for the track's goal. Another track gets milestones of its own (template stage 1).
     Once blocks have weights, `uv run python scripts/assign_milestones.py <track>` prints a first proposal of
     which block goes where (`--verbose` for one line per block, `--write` to store it); it is a draft computed
     from weight, effort and `needs`: correct it against the bars, by importance toward the goal and prerequisite
     closure, never by chapter order.
   - Problem statements stay out of the file: refer to problems by slug, and let a `cue` quote a few words at
     most.
   - Execute claims for real (stage 8c): Python with `uv run python`; SQL on an engine that speaks the track's
     dialect, on a small table that exercises the claim. Keep the record as a script next to the curriculum, as
     `template/example/verify.py` does.
5. **Write, check, load.**

   ```
   uv run python -m blocks validate curricula/<track>/curriculum.json
   uv run python -m blocks.curriculum lint curricula/<track>/curriculum.json
   uv run python -m blocks load <track>
   ```

   Do not load until the first prints `valid` and the second `0 warnings`. `load` replaces the track's curriculum
   in the app's database and keeps the learner's attempts (it re-grades and replays them against the new blocks);
   if a revision retired block ids that have history, say so and get a yes before loading.
6. **Link** each problem to the propositions it turns on (template section 7.3), once the file is final:

   ```
   uv run python -m blocks link <track> --dry-run     # the questions and their size; asks nothing
   uv run python -m blocks link <track>               # writes problems[].props; --block <id> redoes one block
   uv run python -m blocks.curriculum lint curricula/<track>/curriculum.json
   uv run python -m blocks load <track>
   ```

   `link` calls a model (the Claude Code CLI, `sonnet`, 6 at a time) once per block and slice of 40 problems, and
   caches every answer under `data/work/links/<track>/`, so a re-run after a revision asks only for the blocks that
   changed. Tell the user the number of questions from the dry run and wait for a yes before the real run. After
   it, the lint's `trap-unsprung` and `problem-unlinked` warnings are the to-do list: link the problem that springs
   the trap, or drop the trap; link or move the problem.
7. **Report** to the user: counts (blocks, propositions, edges by kind, problems by tier, links), the deepest level,
   the blocks and weight share per milestone and which blocks you placed against the script's proposal, the
   agreement numbers if two passes were run, which blocks are thin, which claims were not executed, the traps no
   problem springs, and every assumption you made in place of asking.
