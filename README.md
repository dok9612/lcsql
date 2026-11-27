# blocks

A map of what you know, built for LeetCode SQL and DSA. One app, one port, on this laptop only.

A curriculum here is a graph of **blocks**. A block is one concept that works on its own: a few propositions (what
is unconditionally true, then what follows from it) and the problems that exercise it. Blocks are wired to each
other by what uses what. The app draws that graph, colours every block by how you are doing on its problems, lets
you solve the problems in a workspace that runs and submits on LeetCode with your own account, and when an answer
is wrong it traces the failure back to the earlier blocks it most plausibly comes from.

The ideas are Eero Alvar's ("How I Learn Difficult Things", "Agent Harness for Learning Things",
[LearnHarness](https://github.com/amosblomqvist/learnharness)); `docs/PRINCIPLES.md` states them and what they
require of a curriculum.

## Start

```sh
cd ~/Projects/lcsql
uv sync
uv run python -m blocks --open
```

It opens `http://127.0.0.1:8620`. The database (`data/blocks.db`) is already filled; to rebuild it from nothing:

```sh
uv run python -m blocks init        # problems from the lc app's cache, every curriculum in curricula/
uv run python -m blocks history     # your past attempts and solution files from ~/Projects/lc
uv run python -m blocks testbank    # open DSA test cases (60 per problem; --limit 0 for all)
```

## The loop

1. **The map.** Every block is a node: gray is not started, red is failing, amber is in progress, green is in good
   standing. Blocks whose prerequisites are all green are marked *open*: that is your edge, the place to learn next.
   Hover a node to see what it is; click it for its definition, propositions, what it builds on, what it unlocks,
   and its problems. Two views: **Graph** (draggable nodes; arrange by depth, chapter or mastery; colour by
   mastery, generators or chapter; block or proposition level) and **Blocks** (rectangles in rows by depth).
2. **A problem.** Opens in the workspace: statement, editor, examples. `⌘'` runs your code on the examples here,
   **Run on LeetCode** runs it there, `⌘↵` submits. Your code is saved to `workspace/<track>/<num>. <title>.<ext>`.
   SQL is PostgreSQL by default (a switch in the header picks MySQL for a problem; 7 problems exist only in MySQL on
   LeetCode, and the 16 solutions imported from the lc app stay MySQL until you switch them). Local SQL runs execute
   on the app's own PostgreSQL (started on first use, in `data/pg`, port 5442, loopback only). Python runs use the
   examples plus the open test bank.
   On a cold problem (held back as an unseen test) the block's name stays hidden until you reveal it.
3. **A wrong answer.** The result shows your output against the expected one with the differing rows marked, and
   says in plain words what kind of failure it is. Under it: the blocks this most plausibly comes from, with the
   reason for each. **Show on map** lights the path from the failed block down to each suspect. **This was it**
   moves the blame onto the block you pick. **Ask AI to pinpoint** sends only your code, the failure and the
   suspects' propositions.
4. **Ask AI.** The right-hand panel. It gets a compact index of your map (one line per block) plus the block,
   problem or trace you are looking at, never the whole database.

## How a block gets its colour

Every counted attempt leaves evidence on blocks: a pass credits the problem's block and, at half weight, the other
blocks its solution needs; a failure is charged to the suspects of its trace in proportion to their scores.
Evidence halves every 30 days. A block's estimate is `p = (1 + passes) / (2 + passes + failures)` over that
weighted evidence: green at 0.70 or more with a pass on one of its own problems, red below 0.45, amber between,
gray with no evidence. A submit, a manual log and imported history count; a local run counts only when it fails,
and repeated failures on one problem within 30 minutes count once.

## How a failure is traced

No AI is involved in finding the suspects. Relatedness between blocks is computed once per curriculum by
personalized PageRank over the block graph, walking from a block down to what it uses. For a failed attempt each
candidate block scores `relation to the failed block × how weak or unproven it is × whether the failure's symptoms
point at it`. Symptoms are derived mechanically from the wrong output (missing rows, duplicate rows, an inflated
count, NULL where a value is expected, rounding, order, columns, ...), and each block lists the symptoms that
point at it.

## Curricula and the template

`curricula/<track>/curriculum.json` is the whole curriculum of a track. `template/TEMPLATE.md` is the procedure
that produces such a file from a context and a goal; it is written for Claude, ChatGPT or a swarm of agents and
works on any subject (`template/example/` is a worked one on the time value of money).

```sh
/curriculum <context> :: <goal>                              # in Claude Code, in this folder
uv run python -m blocks validate curricula/sql/curriculum.json
uv run python -m blocks.curriculum lint curricula/sql/curriculum.json
uv run python -m blocks load sql                             # replace the track's curriculum, keep your history
uv run python -m blocks recredit dsa                         # replay your attempts against the current blocks
```

Loading a curriculum re-credits your history automatically: every past attempt is replayed, oldest first, against
the blocks its problem now belongs to, so merging, splitting or relabelling blocks never strands what you solved.
`data/screenshots/` shows the whole loop on both tracks.

- **sql** (PostgreSQL): every LeetCode Database problem (323) read and labelled with the block at its crux; 62
  blocks, 450 propositions with 715 premise links, motivations, cues and symptoms. Every example was executed on a
  real PostgreSQL 18 (using nothing newer than PostgreSQL 14) and every claim independently verified (456 checked,
  62 corrected).
- **dsa** (Python): the 1,213 problems interviewers asked or the lc plan lists were read and labelled (crux,
  requirements, cue, trap, complexity); 3,187 problems labelled in all. 152 blocks, 1,048 propositions with 1,459
  premise links; every example executed on Python 3.11 and 3.15, every claim independently verified (93 corrected).

## Milestones

Both tracks are staged into four milestones, each with a bar you can test yourself against:
**m1 Fundamentals** (the base; Easy problems fall out), **m2 Screening** (online assessments and phone screens),
**m3 Fair chance** (an onsite loop at a strong company), **m4 Confident** (FAANG / Anthropic level). A block sits in
the earliest milestone that needs it, and its prerequisites are never in a later one. The strip in the top bar
shows each milestone's progress; click one to focus the map on it. The map can be coloured and arranged by
milestone, and "what should I do next" prefers open blocks of the earliest milestone not reached.

## Roadmaps

For each goal (milestone) there is a recommended path from the most fundamental block up to it:
[`docs/roadmaps/sql.md`](docs/roadmaps/sql.md) and [`docs/roadmaps/dsa.md`](docs/roadmaps/dsa.md). The path to a
goal is every stage up to it. Inside a stage the blocks go from the most fundamental up (by depth, then chapter by
chapter; a block always comes after everything it needs), each with its learn problems and its most-asked practice
problems, and the stage ends with a blind checkpoint: unseen problems listed without their blocks, the milestone's
test. In the app the **Roadmap** view shows the same path with your progress, marks where you are, and opens the
next problem; **Show on map** draws the path on the graph.

```sh
uv run python -m blocks roadmap dsa              # your path to the next goal, with progress
uv run python -m blocks roadmap sql --goal m4    # the path to another goal
uv run python -m blocks roadmap sql --md         # regenerate docs/roadmaps/sql.md
```

## AI

The chat and the pinpoint step use the first available of: the Claude Code CLI (your login, no key), the Codex
CLI, `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`. Choose with `BLOCKS_AI=claude-cli|codex-cli|anthropic|openai` and
`BLOCKS_AI_MODEL`. Everything else in the app works without it.

## LeetCode

Problems and test cases are LeetCode's. They are fetched with your own account, stored only in `data/` on this
machine (never in git), and nothing is redistributed. Requests go one at a time. The login is the one the lc app
already uses (your shell's `LEETCODE_SESSION`, `lc login`, or your browser); it is read when needed and never
written anywhere. `uv run python -m blocks sync sql` fetches problems that are new on LeetCode.

## Layout

| Path | What |
|---|---|
| `blocks/` | the app: `schema.sql`, `engine.py` (mastery, relation, trace), `judge.py` (run, submit), `ai.py`, `context.py`, `api/`, `static/` |
| `curricula/` | one `curriculum.json` per track |
| `template/` | `TEMPLATE.md`, the file format, the swarm role prompts, a worked example |
| `workspace/` | your solutions |
| `data/` | the database and LeetCode's content (git-ignored) |
| `docs/` | `PRINCIPLES.md`, `CONTRACT.md` (every interface), `HANDOFF.md` (architecture and state) |
| `tests/` | `uv run pytest -q` |
