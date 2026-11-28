# blocks

A map of what you know, built for LeetCode SQL and DSA. One app, one port, on this laptop only.

A curriculum here is a graph of **blocks**. A block is one concept that works on its own: a few propositions (what
is unconditionally true, then what follows from it) and the problems that exercise it; each problem is linked to the
propositions it turns on. Blocks are wired to each other by what uses what. The app opens on your path to the next
goal and the one problem to solve now. You solve it in a workspace that runs here and submits on LeetCode with your
own account, and say how it went (clean, self-fixed, with a hint, not solved). From that the app colours every block
and proposition by how you stand on it, shows how far each proposition has climbed, tells you what to solve again,
and when an answer is wrong it traces the failure back to the earlier blocks it most plausibly comes from.

The ideas are Eero Alvar's ("How I Learn Difficult Things", "Agent Harness for Learning Things",
[LearnHarness](https://github.com/amosblomqvist/learnharness)); `docs/PRINCIPLES.md` states them and what they
require of a curriculum.

## Start

```sh
cd ~/Projects/lcsql
uv sync
uv run python -m blocks --open
```

It opens `http://127.0.0.1:8620` on your path. The database (`data/blocks.db`) is already filled; to rebuild it
from nothing:

```sh
uv run python -m blocks init        # problems from the lc app's cache, every curriculum in curricula/
uv run python -m blocks history     # your past attempts (with their grades) and solution files from ~/Projects/lc
uv run python -m blocks regrade     # grade what has no grade yet and replay the history
uv run python -m blocks testbank    # open DSA test cases (60 per problem; --limit 0 for all)
```

## How to use it

The top bar has the track (SQL, DSA), three pages, **Path**, **Map** and **Journey**, a **Continue** button that is
always the next problem on your path (or its block, when that has none to do), the search box (`/`: a block, a problem number or title, or a proposition's
words), the AI status and the side-panel toggle. The side panel on the right has two tabs, **Block** and **Ask AI**.

1. **Open.** The app opens on the Path page. **Now** names the one problem to solve, its step and block, and why
   it is next; under it, up to three problems to solve again. Below: the steps to your next goal, stage by stage,
   each block with how it stands, why in one sentence when it is not solid, how far its propositions have climbed,
   and its learn and practice problems with how your last try went. A stage ends with a blind checkpoint: unseen
   problems listed without their blocks. Goal tabs switch to another milestone; **Show on map** draws the path.
2. **Continue.** Press Continue (or the problem in Now). The problem opens in the workspace.
3. **Read.** Before or while you solve, the block is in the side panel: first how far you have climbed on it and
   what to solve next for it, then a jump bar (Idea, Propositions, Problems, Links, History). Each proposition shows
   its rung, its own next step, the problems that turn on it (unseen tests are counted, not named) and, behind "How
   far have I climbed?", its ladder. Pick one proposition to put it in focus (its address is `#/sql/b/S2.1/p7`); "Only
   this one" folds the others. Pointing at a row lights the block or proposition on the map.
4. **Solve.** The workspace: statement, editor, examples. `⌘'` runs your code on the examples here, **Run on
   LeetCode** runs it there, `⌘↵` submits. Your code is saved to `workspace/<track>/<num>. <title>.<ext>`. SQL is
   PostgreSQL by default (a switch in the header picks MySQL; the 16 solutions imported from the lc app stay MySQL
   until you switch them). 7 problems exist only in MySQL on LeetCode: you still write and run them in PostgreSQL
   here, but Run on LeetCode and Submit are off until you switch to MySQL. Local SQL runs execute on the app's own
   PostgreSQL (started on first use, in `data/pg`, port 5442, loopback only), on tables built from each example.
   Python runs use the examples plus the open test bank. **Hints** in the block row are a ladder of three steps,
   each closed until you open it: the cue, the trap, the propositions the problem turns on. Opening one makes this
   solve count as "with a hint". **Copy** puts the problem and your code, unsaved edits included, on the clipboard
   as Markdown. On a cold problem (an unseen test) the block's name stays hidden until you reveal it.
5. **A wrong answer.** The result shows your output against the expected one with the differing rows marked, and
   says in plain words what kind of failure it is. Under it: the blocks this most plausibly comes from, with the
   reason for each. **Show on map** lights the path from the failed block down to each suspect. **This was it**
   moves the blame onto the block you pick. **Ask AI to pinpoint** sends only your code, the failure and the
   suspects' propositions.
6. **Grade.** Under Run and Submit, **How did it go?** shows the grade of your latest attempt: Clean, Self-fixed,
   With a hint, Not solved, and for one that was not clean, what was missing (the idea, the code, a boundary case,
   misread it, too slow). The app reads a grade from what happened (marked as the app's reading); change it when
   that is not how it went, now or on any later visit, there or in the Attempts tab. Picking a grade with no
   attempt that counts logs the sitting by hand; **Log it myself** is for a sitting done elsewhere. After a solve,
   **Next problem** names one next problem and why.
7. **See the climb.** Back in the side panel, the propositions you used have climbed: Unseen, Met (tried), Guided
   (solved with a hint), Solo (on your own), Firm (on your own again a week or more later, or on a second problem
   with a less plain cue), Mastered (both). A rung is never taken back. On the Map, each proposition takes its own
   colour and a ring of rung arcs; **Journey** shows your climb by milestone, your grades week by week, and your
   recent solves (each can be re-graded).
8. **Solve again.** A proposition at Solo or above is marked **slipped** when a later try needed a hint or failed,
   and **due** when its review date has passed (14 days after a solve on your own, doubling with each solve after a
   break of a week or more, at most 180 days). Those come back under "Solve again" on the Path and on the Journey.
9. **Ask AI.** The Ask AI tab gets a compact index of your map (one line per block, the climb by rung) plus the
   block, the proposition in focus, the problem or the trace you are looking at, never the whole database. It
   knows that a hint from it makes a solve count as "with a hint", and asks first when you are in the middle of a
   problem.

The **Map** shows everything and how it is linked. Its bar says how the blocks stand (and how many are *open*:
everything they need is done; click to spotlight them), one segment per milestone (click to focus the map on it),
and the Legend. Two layouts: **Web** (nodes held by physics; drag to move and pin) and **Grid** (rectangles in rows
by depth, foundations at the bottom). In Web, **Level** switches between blocks and propositions (each block a box,
its propositions inside, the blocks' links between the boxes), and **View** picks the colour (mastery, generators,
chapter, milestone), the arrangement (free, depth, chapter, mastery, milestone: the default), "needs only" and
"Reset layout". A star marks a source (nothing comes before it), a plain diamond a trap proposition.

## How a block gets its colour

Every sitting on a problem is one piece of evidence, and what it proves depends on its grade. A solve credits the
problem's block (1.0) and, at half weight, the other blocks its solution needs, all times its grade's credit:
clean 1.0, self-fixed 0.8, with a hint 0.4. Failures earlier in the same sitting (3 hours, since your last solve of
it) are dropped: you fixed them. A failure (Not solved) counts −1.0, shared among the problem's own blocks (its
primary block and the blocks it requires), most on the least known; when you press **This was it**, all of it moves
to the block you picked. Repeated failures on one problem within 30 minutes count once. A submit, a manual log and
imported history count; a local run counts only when it fails.

A block's estimate is `p = (1 + passes) / (2 + passes + failures)` over that evidence, the newest weighing most: each
piece is worth 0.8 to the power of how much evidence came after it (a clean solve is one unit). Time alone changes
nothing; old solves come back as *due* instead. Green (solid) at 0.70 or more with two solves of its own problems on
your own; red (weak) below 0.45; amber (shaky) between; gray with no evidence. A block is **done** when it is solid,
or when the problems your path lists for it were last solved on your own; done blocks open what is built on them,
and a milestone is reached when all its blocks are done. Done and the colour are separate: a done block can still be
shaky. `docs/MASTERY.md` explains the reasoning.

## How a failure is traced

No AI is involved in finding the suspects. Relatedness between blocks is computed once per curriculum by
personalized PageRank over the block graph, walking from a block down to what it uses. For a failed attempt each
candidate block scores `relation to the failed block × how weak or unproven it is × whether the failure's symptoms
point at it`. Symptoms are derived mechanically from the wrong output (missing rows, duplicate rows, an inflated
count, NULL where a value is expected, rounding, order, columns, ...), and each block lists the symptoms that
point at it. The trace is what you see and confirm; until you confirm a block, the failure counts against the
problem's own blocks.

## Curricula and the template

`curricula/<track>/curriculum.json` is the whole curriculum of a track. `template/TEMPLATE.md` is the procedure
that produces such a file from a context and a goal; it is written for Claude, ChatGPT or a swarm of agents and
works on any subject (`template/example/` is a worked one on the time value of money).

```sh
/curriculum <context> :: <goal>                              # in Claude Code, in this folder
uv run python -m blocks validate curricula/sql/curriculum.json
uv run python -m blocks.curriculum lint curricula/sql/curriculum.json
uv run python -m blocks link sql                             # ask the AI which propositions each problem turns on
uv run python -m blocks load sql                             # replace the track's curriculum, keep your history
uv run python -m blocks recredit dsa                         # replay your attempts against the current blocks
```

Loading a curriculum re-grades and re-credits your history automatically: every past attempt is replayed, oldest
first, against the blocks its problem now belongs to, so merging, splitting or relabelling blocks never strands what
you solved, and a grade you set yourself is kept. `blocks link` sends a model each block's propositions and, for each
of its problems, the title, cue and trap, and writes the answer into the curriculum file (answers are cached in
`data/work/links/`; `--dry-run` shows the size first). `data/screenshots/` shows the loop on both tracks as it was
on 2026-11-27.

- **sql** (PostgreSQL): every LeetCode Database problem (323) read and labelled with the block at its crux; 62
  blocks, 450 propositions with 715 premise links, motivations, cues and symptoms. Every example was executed on a
  real PostgreSQL 18 (using nothing newer than PostgreSQL 14) and every claim independently verified (456 checked,
  62 corrected). 1,079 links from problems to propositions: every problem is linked.
- **dsa** (Python): the 1,213 problems interviewers asked or the lc plan lists were read and labelled (crux,
  requirements, cue, trap, complexity); 3,187 problems labelled in all. 152 blocks, 1,048 propositions with 1,459
  premise links; every example executed on Python 3.11 and 3.15, every claim independently verified (93 corrected).
  5,717 links from problems to propositions (3,103 problems linked).

## Milestones

Both tracks are staged into four milestones, each with a bar you can test yourself against:
**m1 Fundamentals** (the base; Easy problems fall out), **m2 Screening** (online assessments and phone screens),
**m3 Fair chance** (an onsite loop at a strong company), **m4 Confident** (FAANG / Anthropic level). A block sits in
the earliest milestone that needs it, and its prerequisites are never in a later one. The strip in the map's bar
shows each milestone's progress (its done blocks); click one to focus the map on it. The map is arranged by
milestone unless you choose otherwise and can be coloured by it, and the path goes milestone by milestone.

## Roadmaps

For each goal (milestone) there is a recommended path from the most fundamental block up to it:
[`docs/roadmaps/sql.md`](docs/roadmaps/sql.md) and [`docs/roadmaps/dsa.md`](docs/roadmaps/dsa.md). The path to a
goal is every stage up to it. Inside a stage the blocks go from the most fundamental up (by depth, then chapter by
chapter; a block always comes after everything it needs), each with up to two learn problems and its three most-asked
practice problems, and the stage ends with a blind checkpoint: unseen problems listed without their blocks, the
milestone's test. Unseen (cold) problems are never listed under a block or offered as the next step. In the app the
**Path** page shows the same path with your progress, marks where you are, and opens the next problem; **Show on
map** draws the path on the map.

```sh
uv run python -m blocks roadmap dsa              # your path to the next goal, with progress
uv run python -m blocks roadmap sql --goal m4    # the path to another goal
uv run python -m blocks roadmap sql --md         # regenerate docs/roadmaps/sql.md
```

## AI

The chat and the pinpoint step run on your own subscription: Claude through the Claude Code CLI, or ChatGPT through
the Codex CLI (no API key needed for either); `ANTHROPIC_API_KEY` and `OPENAI_API_KEY` work too. Click the AI
status in the top bar, or the model name in the Ask AI tab, to choose the provider, the model and the reasoning
effort; the choice is saved and used by both. The lists stay current without updates to blocks: Claude's aliases
(fable, opus, sonnet, haiku) always mean the latest model of each family, and the picker shows the full id each one
answered as; ChatGPT's models are the ones Codex itself lists for your plan. You can also type any model id. **Test**
sends one short line and shows which model answered and how long it took; **Use default** forgets the choice. If a
request hits your plan's usage limit, the error says so: pick another model or provider. Without a choice,
`BLOCKS_AI=claude-cli|codex-cli|anthropic|openai` and `BLOCKS_AI_MODEL` apply, else the first one available.
Everything else in the app works without AI.

## LeetCode

Problems and test cases are LeetCode's. They are fetched with your own account, stored only in `data/` on this
machine (never in git), and nothing is redistributed. Requests go one at a time. The login is the one the lc app
already uses (your shell's `LEETCODE_SESSION`, `lc login`, or your browser); it is read when needed and never
written anywhere. `uv run python -m blocks sync sql` fetches problems that are new on LeetCode.

## Layout

| Path | What |
|---|---|
| `blocks/` | the app: `schema.sql`, `engine.py` (evidence, mastery, relation, trace), `grades.py`, `climb.py`, `roadmap.py` (the path, "done"), `judge.py` (run, submit), `linker.py`, `ai.py`, `context.py`, `api/`, `static/` |
| `curricula/` | one `curriculum.json` per track |
| `template/` | `TEMPLATE.md`, the file format, the swarm role prompts, a worked example |
| `workspace/` | your solutions |
| `data/` | the database and LeetCode's content (git-ignored) |
| `docs/` | `PRINCIPLES.md`, `MASTERY.md` (what knowing means here), `CONTRACT.md` (every interface), `HANDOFF.md` (architecture and state), `roadmaps/` |
| `tests/` | `uv run pytest -q` |
