# Handoff: everything needed to continue this project cold

Written 2026-11-27 and updated at the end of each phase (last on 2026-11-28), for another model or a set of agents
taking over. Read this first, then `docs/CONTRACT.md` (the binding interfaces), `docs/PRINCIPLES.md` (the learning
principles) and `docs/MASTERY.md` (what the app means by knowing something, checked against research). Sections 1
to 11 describe the system as it is now; sections 12 to 14 are the dated record of each phase. Section 14 (2026-11-28)
says what changed last, what was measured, the decisions and why, and the known limits.

## 1. What the owner asked for

1. A **learning template**: given a context and a goal, Claude, ChatGPT or a swarm of agents produces a curriculum
   as a graph of **knowledge blocks**. A block is a rectangle enclosing one concept that works on its own; blocks
   are cross-linked like a web (not a tree); arrows run in the direction of reasoning (what is used → what uses it).
   Each block holds propositions (unconditional truths first, then derived ones) and a problem set. Modelled on Eero
   Alvar's two videos and [LearnHarness](https://github.com/amosblomqvist/learnharness) (probe → plan the minimal
   dependency tree → teach one reasoning step at a time → practise recall on cues; knowledge stored as propositions
   and reasoning chains).
2. An **SQL curriculum** built with that template from *all* LeetCode SQL problems (the owner's first real use),
   and the same for DSA later.
3. An **app** that draws the curriculum as a map: green block = in good standing, red = inaccurate trials, gray =
   not done. Each block lists its problems. A chat panel on the right ("Ask AI") has the map as context, with
   minimal token use.
4. **Failure tracing**: when a problem is answered wrong, light up the earlier blocks the failure most plausibly
   comes from. A cheap deterministic "relation" calculation finds the candidates; AI is called only with the
   current block, the suspects and the failing code.
5. **Respect LeetCode's terms**: no clone, no redistributed database. Use the owner's own premium account; store
   problems and the open test cases locally only; solve in their own workspace; run and submit to LeetCode.
   Reuse the data already in `~/Projects/lc` (the owner's existing LeetCode app) and look at `~/Projects/learn`.

## 2. The system in one picture

```
 curricula/<track>/curriculum.json ──validate/load──▶ SQLite data/blocks.db ◀── importer ◀── ~/Projects/lc, ~/.cache/lc2 (read-only)
   (written by the template:                          │   track chapter milestone block prop chain edge   ◀── leetcode.com (own login)
    TEMPLATE.md + prompts, by agents;                 │   problem testcase block_problem problem_prop
    problems[].props by `blocks link`, linker.py)     │   attempt (with grade) evidence mastery trace relation chat meta
                                                      ▼
   Browser (blocks/static, no build) ── HTTP JSON ──▶ Starlette (blocks/web.py, port 8620)
     Path (opens here) · Map · Journey · Continue     ├─ api/graph.py    → engine.py (mastery.py, relation.py, trace.py),
     side panel: block, climb, propositions · Ask AI  │                    roadmap.py (the path, `done`), climb.py
     workspace: statement · editor · run · submit ·   ├─ api/problems.py → judge.py (pgrun.py, sqlrun.py, pyrun.py, leetcode.py, files.py)
       grade · hints · next problem                   ├─ api/grades.py   → engine.set_grade, grades.py
     trace view: suspects lit on the map              ├─ api/climb.py    → climb.py (the climb, the journey)
     search box                                       ├─ api/search.py   (its own in-memory index)
                                                      └─ api/chat.py     → context.py (pack) + ai.py (claude CLI / codex CLI / APIs)
```

Stack: Python 3.12+ (uv), Starlette + uvicorn, stdlib sqlite3, requests, beautifulsoup4, cryptography, jsonschema;
PostgreSQL 18 binaries from Homebrew for the app's own cluster (`data/pg`).
Frontend: vanilla ES modules and CSS, no framework, no build step, no CDN; CodeMirror 6 vendored as one file.
Two tracks: `sql` (LeetCode Database, PostgreSQL by default, MySQL where LeetCode offers it) and `dsa` (LeetCode
Algorithms, Python 3).

## 3. Repository layout (every file)

```
README.md                      what the app is, how to start it, the loop, the commands
pyproject.toml, uv.lock        package `blocks`; pytest configured with pythonpath = ["."]
.gitignore                     ignores data/ (LeetCode content + activity never go into git)
.claude/launch.json            preview servers: `blocks` (8620, real db), `blocks-dev` (8640, data/dev-main.db)
.claude/skills/curriculum/SKILL.md   `/curriculum <context> :: <goal>`: runs the template in this repo

docs/CONTRACT.md               binding: vocabulary, file owners, Python interfaces, HTTP payloads, symptom vocabularies,
                               milestones (§8), PostgreSQL (§9), roadmaps (§10), links (§11), grades and evidence (§12),
                               the climb (§13), done (§14), search (§15)
docs/PRINCIPLES.md             the learning principles + the block refinement + what they require of a curriculum file
docs/MASTERY.md                what "knowing" means here (standing, rungs, flags), checked against research; not edited here
docs/roadmaps/sql.md, dsa.md   the generic path per goal (generated: `blocks roadmap <track> --md`)
docs/HANDOFF.md                this file

template/TEMPLATE.md           THE TEMPLATE: inputs, field reference, 9 stages with exit conditions,
                               single-agent and swarm modes, quality bars, anti-patterns, revision, linking (7.3)
template/curriculum.schema.json  the output format (JSON Schema 2020-12); authoritative
template/prompts/*.md          swarm role briefs: surveyor, block-architect, linker, adjudicator, author, verifier, merger
template/example/curriculum.json, verify.py   worked example (time value of money, 11 blocks, 57 props); verify.py recomputes its claims
template/README.md             one-page overview of the template

curricula/sql/curriculum.json  the SQL (PostgreSQL) curriculum: 62 blocks, 450 propositions, 715 premise links, 224 edges,
                               323 labelled problems, 1,079 problem-to-proposition links
curricula/dsa/curriculum.json  the DSA (Python) curriculum: 152 blocks, 1,048 propositions, 1,459 premise links, 420 edges,
                               3,187 labelled problems, 5,717 links

blocks/schema.sql              the database, with comments on every table and column
blocks/config.py               paths, port 8620; env overrides BLOCKS_DB, BLOCKS_DATA, BLOCKS_WORKSPACE, BLOCKS_PORT, LC_REPO, LC_CACHE
blocks/db.py                   connect() (Row factory, WAL, FK on, creates schema, adds ADDED_COLUMNS to older files), rows(), one(),
                               jload(), jdump(), meta_get/set
blocks/__main__.py             CLI: serve (default) | init | load <track> | validate <file> | sync <track> | history | testbank |
                               recredit [track] | regrade [track] | roadmap <track> | refresh [track] | link <track>
blocks/web.py                  Starlette app: mounts `routes` from api/graph, problems, chat, climb, grades, search (an area that fails
                               to import is reported by /api/health, the rest still serves); rebuilds mastery at start; /static
blocks/curriculum.py           read, validate(doc) -> errors, lint(doc) -> warnings, load(con, doc), levels(); CLI `python -m blocks.curriculum lint|evidence <file>`
blocks/linker.py               `blocks link`: problems -> the propositions they turn on, asked of the AI block by block, cached
blocks/importer.py             upsert_question, import_lc_cache, import_testbank, import_solutions, import_history, import_asks,
                               sync_track, refresh_offers, import_all
blocks/grades.py               the grade vocabulary: GRADES, MISSES, HELP, CREDIT, SITTING_S, derive, from_legacy, credit, check, catalog
blocks/engine.py               record_attempt, set_grade, confirm_trace, rebuild, recredit, regrade (the writers; the per-attempt rule
                               is `_apply`, blame is `_blame`), tracks, milestones, graph, props_graph, block_detail, get_trace
blocks/mastery.py              the standing of a block as a pure function of its evidence rows, by their order (DECAY, PROOF_COUNT)
blocks/relation.py             personalized PageRank relatedness; fills table `relation`
blocks/trace.py                suspects for a failed attempt
blocks/climb.py                the climb: rungs, flags, standing and next step per proposition; roll-ups; the journey (reads only)
blocks/roadmap.py              the path to a goal; `_done` / `done_blocks` (the one rule for done); `state_why`; to_markdown
blocks/leetcode.py             LeetCode client: login discovery, whoami, fetch_question, run, submit, list_slugs
blocks/pgrun.py                the app's own PostgreSQL (data/pg, port 5442): start, build each example's tables, run, compare
blocks/sqlrun.py               MySQL-dialect query -> SQLite, run on an example in a subprocess; result comparison; symptoms
blocks/pyrun.py                run a Python `class Solution` on cases in a subprocess (ListNode/TreeNode supported)
blocks/judge.py                get_problem, examples, run, submit, log (manual), save, next_problem; expected outputs parsed from statements
blocks/files.py                workspace files: workspace/<track>/<num>. <title>.<ext> in the lc app's `@lc code=start/end` format,
                               `@lc lang=` and `@lc help=` header lines; langs, local_langs, snippet
blocks/ai.py                   provider adapter: selection, status, stream, complete, check, overview, choose, reset, explain_trace
blocks/context.py              pack(): the token-budgeted map context, with the climb and the proposition in focus; SYSTEM_PROMPT
blocks/api/graph.py            GET /api/tracks, /api/graph (+ done / open), /api/props, /api/block/{id} (+ climb), /api/trace/{id},
                               /api/roadmap; POST /api/trace/{id}/confirm
blocks/api/problems.py         GET /api/problem/{slug}; PUT /api/code/{slug}; POST /api/run, /api/submit, /api/attempt
blocks/api/grades.py           GET /api/grades; POST /api/attempt/{id}/grade
blocks/api/climb.py            GET /api/climb, /api/journey
blocks/api/search.py           GET /api/search (and the index behind it)
blocks/api/chat.py             GET/PUT /api/ai; POST /api/ai/test; GET /api/ai/status; POST /api/chat (SSE); GET /api/chat/{thread};
                               POST /api/trace/{id}/explain

blocks/static/index.html, app.css          the single page; all design tokens as CSS variables on :root (light + dark), the
                                           rung colours `--rung-0..5` and their inks among them; the narrow-window layout
blocks/static/js/main.js       router (#/<t>/roadmap[/<goal>], #/<t>, #/<t>/b/<code>[/p<N>], #/<t>/journey, #/<t>/t/<id>,
                               #/<t>/path[/<goal>], #/p/<slug>), top bar (Path, Map, Journey, Continue), state, wiring
blocks/static/js/roadmap.js, path.css      the Path page (the home page): Now, solve again, steps per stage, checkpoints
blocks/static/js/journey.js, journey.css   the Journey page: solve again, the climb by milestone, grades by week, recent solves
blocks/static/js/graph.js, sim.js, arrange.js, graph-*.js, viewport.js, tooltip.js, graph-climb.css
                               the Web layout of the map (default): force-directed nodes (own physics), drag/pin; Level
                               (Blocks, Propositions) and View (colour, arrangement, needs only, reset); rungs and flags on nodes
blocks/static/js/map.js, layout.js         the Grid layout of the map (SVG): rectangles in rows by level, pan/zoom, selection, keyboard
blocks/static/js/panel.js      side panel "Block" tab (block, jump bar, propositions with problems and rungs; overview)
blocks/static/js/climb.js, climb.css       the climb's renderers: rung meter, ladder, climb bar, next step
blocks/static/js/grade.js, grade.css       shared: grade words (mirror blocks/grades.py), gradeMark, gradeBar
blocks/static/js/search.js, search.css     the search box (a combobox): blocks, problems, propositions
blocks/static/js/chat.js, markdown.js      side panel "Ask AI" tab (SSE stream, safe markdown, block-code links)
blocks/static/js/ai-picker.js, ai.css      the AI model picker popover (provider, model, effort, Test, Use default)
blocks/static/js/trace.js      trace overlay on the map and the suspects card
blocks/static/js/api.js, ui.js             fetch helpers; el(), svg(), toast() (leaves by itself), STATE, stateDot(), ago(), announce()
blocks/static/js/workspace*.js, workspace.css   the problem workspace (statement, CodeMirror editor, run/submit, result tables
                               with diff, trace card, grade control, hint ladder, next problem, Copy; workspace-pgsql.js highlighting)
blocks/static/js/fixtures.js, workspace-fixtures.js, fixtures/   offline fixture mode (?fixtures=1)
blocks/static/vendor/codemirror.js         CodeMirror 6 bundle, built by scripts/build_editor.sh

scripts/bootstrap_from_lc.py   compile a structure-only curriculum from lc's prerequisite map (how the two bootstraps were made)
scripts/merge_labels.py        merge surveyor shards data/labels/sql-*.json -> sql-merged.json, print decisions needed
scripts/merge_sql_curriculum.py   merge authors' output + final labels into curricula/sql/curriculum.json (section 8; MySQL era)
scripts/merge_pg_curriculum.py, merge_authors.py   the PostgreSQL merge and the generic authors' merge (section 12)
scripts/apply_verify.py        apply verifiers' corrections (data/work/*-verify-*.json) to the curriculum file
scripts/assign_milestones.py   a first milestone per block from weight, effort and needs
scripts/make_fixtures.py       regenerate frontend fixtures from the database
scripts/build_editor.sh        rebuild the CodeMirror bundle

tests/test_{ai,climb,curriculum,engine,grades,importer,judge,links,pgrun,roadmap,search}.py   (`uv run pytest -q`; count in section 14)

data/                          git-ignored. blocks.db (the real database), dev-main.db (+ dev-workspace/) for rehearsal,
                               digest/ (problem statements as text, for agents), labels/, work/ (authoring files, reports,
                               briefs/, links/<track>/ the linker's cached answers), pg/ (the app's PostgreSQL cluster)
workspace/sql, workspace/dsa   the owner's solution files (created on first save or by `blocks history`)
```

## 4. Data model (`blocks/schema.sql` is authoritative)

Ids are text and track-prefixed in the database (`sql:S3.2`); inside a curriculum file they are local (`S3.2`).

**Curriculum layer** (replaced as a whole per track by `curriculum.load`):
- `track(id, name, goal, lang, symptoms JSON {tag: description}, version, loaded_at)`
- `chapter(track, id, name, pos)`; `milestone(track, id, name, description, bar, pos)`
- `block(id, track, code, chapter, milestone, name, short ≤20 chars, kind foundation|derived, definition, motivation, cues JSON, symptoms JSON, effort 1..5, weight 0..1, level, pos)`; `level` = 0 with no `needs` into it, else 1 + deepest prerequisite (computed on load)
- `prop(id '<block>/p<k>', block_id, pos, kind axiom|definition|derived|trap, text, example, why)`
- `chain(conclusion, premise)`: the premises that jointly imply a proposition
- `edge(src, dst, kind needs|helps|relates, why, weight, evidence)`: `src` is used by `dst`; default weights needs 1.0, helps 0.4, relates 0.25; `evidence` = measured share of dst's problems that also required src

**Problem layer** (LeetCode's content; local only):
- `problem(slug, track, num, qid, title, diff E|M|H, premium, content HTML, meta JSON, snippets JSON, ordered, fetched_at, source)`
- `testcase(id, slug, kind example|bank|failed|custom, pos, input, expected, source)`; SQL input is `{"headers":{table:[cols]},"rows":{table:[[…]]}}`, expected `{"headers":[…],"values":[[…]]}`; DSA input is newline-separated arguments
- `block_problem(block_id, slug, role primary|requires, tier learn|practice|cold, pos, cue, trap)`
- `problem_prop(slug, prop_id, pos)`: the propositions a problem turns on (from `problems[].props`; CONTRACT §11); rows go
  with their proposition on a curriculum load
- `problem.asks`, `problem.planned`: the share of interview asks and the owner's plan, from the lc app

**Activity layer**:
- `attempt(id, ts, day, track, slug, block_id, origin run_local|run_leetcode|submit|manual|legacy, verdict accepted|wrong|error|tle|mle|unknown, counts, minutes, code, symptoms JSON, detail JSON, lc_id, grade clean|self_fixed|hint|fail|'', miss idea|code|boundary|misread|time|'', help ''|hint|solution, graded 0|1)`;
  the four grade columns are last so that `db.connect` can add them to an older file (`ADDED_COLUMNS`)
- `evidence(attempt_id, block_id, signal −1..1, reason primary_pass|hinted_pass|required_pass|implied_pass|suspect|confirmed)`: credit assignment; mastery is a function of these rows only (schema.sql also names `cleared`; nothing writes it any more)
- `mastery(block_id, state unseen|weak|shaky|solid, p, n_pass, n_fail, last_ts, updated)`; no row = unseen
- `trace(id, attempt_id, created, origin, suspects JSON, ai JSON, confirmed)`
- `relation(a, b, score)`: top 12 related blocks per block
- `chat(id, thread, ts, role, content, focus JSON, tokens_in, tokens_out)`; `meta(key, value)`

## 5. The algorithms (decided; constants are module-level)

**Mastery, the standing** (`mastery.py`, changed 2026-11-28): newest first, each evidence row weighs
`|signal| × DECAY^(summed |signal| of the rows newer than it)`, `DECAY` = 0.8; rows with the same ts do not age each
other. `p = (1 + P) / (2 + P + N)` with P and N the weighted positive and negative rows. `unseen`: no rows. `solid`:
p ≥ 0.70 and at least `PROOF_COUNT` = 2 `primary_pass` rows (two independent solves of its own problems). `weak`:
p < 0.45. Otherwise `shaky`. Recomputed from scratch, never incremented, and time alone changes nothing (the climb's
`due` is where time acts). The app rebuilds every row when it starts (`web.refresh_mastery`), so a rule change
reaches the stored rows. Why: `docs/MASTERY.md` and `data/work/calibration.md` (section 14 below).

**Grades** (`grades.py`, CONTRACT §12): every counted attempt has a grade (`clean`, `self_fixed`, `hint`, `fail`),
an optional `miss`, the `help` used before it, and `graded` (the learner's or an imported record's word: 1; derived:
0). Derived: a failure or an accept after reading the solution is `fail`, an accept after a hint is `hint`, an accept
after wrong submissions in the same sitting is `self_fixed`, else `clean`. A failed local run never makes a solve
self-fixed.

**Evidence** (`engine._apply`, one rule for record_attempt, set_grade, recredit, regrade): one sitting on one problem
is one event. A solve (`clean`, `self_fixed`, `hint`) first drops the evidence of the failures of its sitting (the
counted failures since the problem's previous solve and within `grades.SITTING_S` = 3 h), then gives +1.0 to the
primary block (`primary_pass`; `hinted_pass` for a hinted solve, which is not proof), +0.5 `required_pass` to each
`requires` block (or +0.25 `implied_pass` to the primary's direct needs when the problem requires none), all times
`grades.credit` (clean 1.0, self_fixed 0.8, hint 0.4). A second solve within 3 h of an earlier one is a repeat and
credits nothing. A `fail` (whatever the verdict) builds a trace and puts −1.0 on the problem's own blocks only
(`_blame`): the primary block and its `requires` blocks, shared in proportion to 1 − p as each stood just before
(changed 2026-11-28: before, it was spread over the trace's suspects, which reach down into blocks the problem only
leans on). Failures on one slug within 30 minutes count once. A local run counts only when it fails; submit /
manual / legacy always count. Unlabelled problem: attempt row (with its grade) only. `confirm_trace` moves the whole
−1.0 onto the chosen block (`confirmed`); `recredit` keeps that choice while the block exists.

**Relation** (`relation.py`): personalized PageRank. Start at block a, walk *down* (dst → src) with transition
weights = edge weight × (0.5 + evidence) when evidence is measured; `relates` both ways; damping 0.55; power
iteration; top 12 stored. No model, no tokens. (Chosen because PageRank over a concept graph is the retrieval core
of HippoRAG-style systems and needs nothing but the graph; embedding similarity could be added as a second signal
but needs a local embedding model, which this machine does not have set up.)

**Trace** (`trace.py`): candidates = the failed problem's primary block (origin), its `requires` blocks, and every
block reachable downward via needs/helps. `score = relation(origin → c) × weakness(c) × symptom(c)`, normalised;
weakness = 1 − p (0.6 if unseen); symptom = 1 + 1.5 × share of the attempt's symptom tags listed on the block;
`requires` blocks get a relation floor of 0.10; best 6 with score ≥ 0.03. `path` = strongest chain of blocks from
origin to suspect; `why` = a sentence generated from the edge reason, matched symptoms and the record. The trace is
what the learner sees and can confirm; since 2026-11-28 it no longer decides where the evidence goes (see Evidence).

**The climb** (`climb.py`, CONTRACT §13): per proposition, its record (the solves of the problems linked to it, one
per sitting), its rung 0..5 (Unseen, Met, Guided, Solo, Firm, Mastered; never taken back), its `top`, its standing
(`mastery.estimate` over one row per solve: a pass + credit, ×0.5 outside the problem's primary block; a fail −1.0
split among the problem's propositions, or the confirmed block's, or the one the AI named), its flags (`slipped`,
`due`: review after 14 days, doubled per spaced solve, at most 180) and its next step. Roll-ups for blocks
(`dist`, median `rung`, `floor`, `next`), milestones and the track. The journey: grade counts, 12 weeks, the newest
40 solves, and `again` (slipped, due, then climb steps; at most 25).

**Done** (`roadmap._done`, CONTRACT §14): solid, or every learn and practice problem the path lists for the block was
last solved on your own. One rule for the path, the map's open ring, milestones reached on the map and `/api/tracks`.

**The path** (`roadmap.py`, CONTRACT §10): stages up to the goal, blocks in level / chapter / curriculum order, up to
2 learn and 3 most-asked practice problems per block (cold never listed, never next), a blind checkpoint per stage;
`next` is the first block not done that has a problem to do, with `_next_in`'s problem; `state_why` says in one
sentence why a block with evidence is not solid. After an accepted attempt that counts, `judge.next_problem` names
the next problem: the block's own next unsolved learn or practice problem, else the path's next step.

**Links** (`linker.py`, CONTRACT §11): one question per block (slices of at most 40 problems) to the AI, `claude-cli`
/ `sonnet` by default, 6 at a time; answers cached under `data/work/links/<track>/` by the hash of the question.

**Symptoms** (`sqlrun.py`, `judge.py`; vocabulary in CONTRACT §6): derived mechanically from got vs expected:
wrong_columns, empty_result, missing_rows, extra_rows, duplicate_rows, wrong_order, rounding, null_vs_value,
inflated_aggregate, wrong_values, syntax_error, runtime_error, time_limit. Blocks list the tags that point at them
(plus label-only `tie_handling`, `date_boundary`).

**AI context** (`context.py pack()`): a token-budgeted (default 2,500, estimated as chars/4), deterministic text
(it depends on the database and, through the climb's due dates, on the day): header (goal, legend, block counts and
how many are done, the track's propositions by rung and how many are slipped or due, one line per milestone with its
done blocks and the next one's bar, the open edge: not done, every need done) → one line per block (`S3.2 Keep every entity | L2 m2 | shaky .62 | needs S3.1 …`; large tracks
collapse unseen/unrelated blocks to per-chapter counts) → the focus block expanded (definition, motivation, cues,
propositions with premises and their rungs and flags, its next step, needs with reasons, problems with status) →
IN FOCUS, when a proposition is in focus (`prop_id`; Ask AI sends the one in focus in the side panel): its text, kind
and premises, its rung and what the next rung asks for, its next step or when one opens, its last solves → nearest
relations at medium detail → the trace (attempt, suspects, trimmed code) → the problem (cue and trap, never the
statement) → last 8 attempts, each with its grade and what was missing. When the budget is tight the climb's parts
give way first. The tutor's system prompt names the rungs and flags and says that a hint from it makes a solve count
as "with a hint". Measured: SQL with a focus block ≈ 1,700 tokens before propositions existed.

**AI providers** (`ai.py`): `claude-cli` (default; verified live): `claude --print --output-format stream-json
--include-partial-messages --verbose --system-prompt-file <tmp> --tools "" --safe-mode --strict-mcp-config
--disable-slash-commands --no-session-persistence [--effort <level>] --model <model>`, prompt on stdin, cwd an empty
temp dir. `codex-cli` (verified live): `codex exec --skip-git-repo-check --ephemeral --ignore-user-config --sandbox
read-only --color never --model <model> [-c model_reasoning_effort="<level>"] --output-last-message <file> -` (the
system prompt leads the prompt; no token counts). `anthropic` (ANTHROPIC_API_KEY), `openai` (OPENAI_API_KEY): written, parsers
unit-tested, not run live. **Selection**: the owner picks provider, model and effort in the app (the AI picker,
`js/ai-picker.js`), stored in `meta` as `ai.provider`/`ai.model`/`ai.effort`; without a choice `BLOCKS_AI` and
`BLOCKS_AI_MODEL` apply, else the first usable provider. `ai.selection()` resolves it for every caller (status, stream,
complete, explain_trace, the chat endpoint). **Catalogue** (`ai.catalogue()`, no network): Claude's aliases fable,
opus, sonnet, haiku (each the latest of its family; the id an alias resolved to is learnt from each run and kept as
`ai.seen.claude-cli.<alias>`), the models Codex itself lists in `$CODEX_HOME/models_cache.json` (visibility "list", by
priority, with their reasoning levels; the first is the default), and up to 5 custom ids per provider
(`ai.custom.<provider>`). A CLI's usage-limit or login message is shown as the error, with what to do.
`ai.complete(system, prompt, provider=, model=, effort=)` is the one-shot helper. `explain_trace` sends the failed
code, verdict, symptoms and the top 5 suspects' propositions, and expects JSON `{block_id, prop_id, summary,
next_step}`.

**Judging**: a local SQL run in PostgreSQL (the default) runs on the app's own PostgreSQL cluster (`pgrun.py`,
`data/pg`, port 5442, a fresh schema per run built from the example; CONTRACT §9); a local run in MySQL uses the lc
app's MySQL→SQLite translation, ported (11 of the owner's 11 finished MySQL solutions pass locally). Every SQL
problem can be written in PostgreSQL here; Run on LeetCode and Submit need a dialect LeetCode accepts for the problem
(7 problems: MySQL only). Expected outputs are parsed from the statement's example. Local Python run covers ordinary
function problems; design-class, interactive and LeetCode-driver problems return `unknown` and must run on
LeetCode. LeetCode Run (`interpret_solution`) and Submit use the owner's login, found at run time from: env
`LEETCODE_SESSION`+`LEETCODE_CSRF`, `~/.config/lc/cookies.json`, `~/.cache/lc2/login-last.json`,
`~/.cache/lc/login-last.json`, then the browser cookie store. Tokens are never printed, logged or stored.

## 6. HTTP API and pages

Exact payloads are in `docs/CONTRACT.md` §4 and §10 to §15. Summary:
`GET /api/tracks` · `GET /api/graph?track=` (blocks with `done` / `open`) · `GET /api/props?track=` (propositions,
premise links, problem counts) · `GET /api/block/{id}` (with `climb`) · `GET /api/trace/{id}` ·
`POST /api/trace/{id}/confirm` · `POST /api/trace/{id}/explain` · `GET /api/roadmap?track=&goal=&personal=` ·
`GET /api/climb?track=` · `GET /api/journey?track=` · `GET /api/search?track=&q=` ·
`GET /api/problem/{slug}` · `PUT /api/code/{slug}` · `POST /api/run {slug, code, where: local|leetcode, lang, help}` ·
`POST /api/submit` · `POST /api/attempt` (a manual log, with a grade) · `GET /api/grades` ·
`POST /api/attempt/{id}/grade` · `GET /api/ai` · `PUT /api/ai` · `POST /api/ai/test` · `GET /api/ai/status` ·
`POST /api/chat` (Server-Sent Events: `delta`, `done`, `error`; focus may include `prop_id`) · `GET /api/chat/{thread}` ·
`GET /api/health` (`{"ok", "problems"}`: which API areas failed to load).

Pages (hash routes): `#/sql/roadmap[/m2]` the Path page, where the app opens (`#/` goes there) · `#/sql` the map ·
`#/sql/b/S3.2` the map with a block in the side panel · `#/sql/b/S3.2/p7` the same with proposition p7 in focus ·
`#/sql/journey` the Journey page · `#/sql/t/12` the map with a trace lit · `#/sql/path[/m2]` the path drawn on the
map · `#/p/<slug>` the workspace. The top bar: track switch, Path, Map, Journey, Continue (the path's next problem),
search (`/`), AI status, panel toggle. Under 900 px the side panel lies over the page; under 700 px the top bar wraps.

Map: its own bar above it (how the blocks stand, with the open count that spotlights them; the milestone strip,
filled by done blocks; Legend). Two layouts, **Web** (the default: round nodes held by a force simulation, draggable
and pinnable) and **Grid** (rectangles in rows by level, level 0 at the bottom), plus zoom and Fit. In Web: a
**Level** switch (Blocks, Propositions) and a **View** menu (colour by mastery, generators, chapter or milestone;
arrange free, by depth, chapter, mastery or milestone, default milestone; needs only; reset layout). Blocks coloured by
standing (gray unseen, red weak, amber shaky, green solid, plus a glyph), a thin ring on open blocks, a star on
sources (nothing comes before them), traps as a plain diamond (a symbol, not an error). At the proposition level
each block is a box, the blocks' own links run between the boxes, and each proposition takes its own standing with a
ring of rung arcs (heavy up to its rung) and the slipped / due marks; the proposition in focus carries a sight.
Links are drawn to be read: plain at rest, the links of the node in focus bright. Hovering a row of the side panel
lights its block or proposition on the map (`setPoint`), and hovering the map marks the row (`onPoint`).
Side panel tabs: Block and Ask AI.

## 7. The template and the curriculum file

`template/TEMPLATE.md` is self-contained (works pasted into ChatGPT). Nine stages: (1) fix the goal and the unit of
evidence, (2) survey every task and find its crux + requires, (3) form blocks, (4) links needs/helps/relates,
(5) propositions and chains, (6) motivation, cues, symptoms, (7) problem sets and tiers, (8) verify (validator +
judgement checks + execute claims), (9) emit. Swarm mode: shard the survey, two blind passes for crux labels and
needs-links, adjudicate, one coordinator owns the block list and the merge. Role briefs in `template/prompts/`.

File format (`template/curriculum.schema.json`): `{format: 1, track{id,name,goal,context,lang,symptoms},
chapters[{id,name}], milestones[{id,name,description,bar}], blocks[{id,chapter,milestone,name,short,kind,definition,
motivation,cues[],symptoms[],effort,weight,props[{id,kind,text,from[],why,example}]}], edges[{from,to,kind,why,weight,
evidence}], problems[{slug,primary,requires[],tier,cue,trap,props[]}]}`. `problems[].props` (the propositions a
problem turns on) is written by `uv run python -m blocks link <track>` after the rest is final (CONTRACT §11).
Check: `uv run python -m blocks validate <file>` (errors) and `uv run python -m blocks.curriculum lint <file>`
(quality warnings). Load: `uv run python -m blocks load <track>` (it also re-grades and replays the history).

## 8. How the SQL curriculum is being built (the template applied, swarm mode)

Sources: all 323 LeetCode Database problems (in `data/blocks.db`; as text in `data/digest/sql-1..5.md`), and the lc
app's twice-adjudicated prerequisite map of 68 SQL techniques (`~/Projects/lc/data/sql-prereq-map.json`).

1. **Survey (done)**: 5 agents read every problem and labelled it (primary block, requires, tier, cue, trap,
   symptoms, confidence, proposed new block). `data/labels/sql-{1..5}.json`, merged in `sql-merged.json`.
   0 disagreements with the 179 existing labels; 144 new labels; 8 proposed blocks.
2. **Block list (done, by the coordinator)**: `data/work/sql-block-plan.md`. Dropped the 17 analyst/MLE blocks
   that own no LeetCode problem (S15.2, S15.3, S15.7–S15.10, S16.1–S16.11). Added 12: S2.0 aggregate (one value
   from many), S3.4 semi-join, S3.5 cross join, S7.7 recursive CTE, S8.3 elapsed time, S9.4 extract a part,
   S9.5 split a string into rows, S10.5 stack result sets (UNION), S10.6 dynamic SQL, S11.4 relative rank,
   S12.5 carry state row to row, S14.3 stored routine. Widened several definitions. Result: 63 blocks.
3. **Relabel (done)**: `data/work/sql-relabel.json` (all 323 against the 63 blocks; tiers 102 learn / 119
   practice / 102 cold; every block has at least one problem) and `sql-relabel-log.md`.
4. **Authoring (done)**: 5 agents write propositions, chains, motivation, cues,
   symptoms and incoming edges for their group → `data/work/sql-author-{A..E}.json`
   (A: ch 1–3; B: ch 4–6; C: ch 7–9; D: ch 10, 11, 14; E: ch 12, 15). Premises in another group's block are
   written as placeholders `"S2.1?: <claim>"`.
5. **Merge (done; log in `data/work/sql-merge-log.md`)**: `uv run python scripts/merge_sql_curriculum.py` lists unresolved placeholders in
   `data/work/sql-placeholders.json`. A resolver maps each to a real proposition id (or adds the missing
   proposition to the lower block) and writes `data/work/sql-premise-map.json`; run the script again with
   `--write` → `curricula/sql/curriculum.json`.
6. **Verify (done by manual and reasoning, not by execution on MySQL; see section 9)**: independent verifier agents try to break each block's propositions
   (`template/prompts/verifier.md`). No MySQL server is installed; authors executed dialect-neutral claims in
   DuckDB/SQLite and listed MySQL-specific ones as `unverified` (collected in `data/work/sql-author-notes.md`).
   A MySQL 8 container would let every claim be executed; it needs the owner's OK to download the image.
7. **Load (done)**: `uv run python -m blocks load sql`, then `uv run python -m blocks history`.

DSA: only the mechanical bootstrap exists (structure and labels from lc's map; no propositions, cues or symptoms).
Authoring it is the same procedure with `template/` (149 blocks; larger job).

## 9. State of the work and what to do next

This section is the state at the end of phase 1 (2026-11-27 morning, MySQL era), kept as a record. Where sections 12
to 14 say otherwise they win; the lines below that are no longer true are marked.

### Finished and checked
- Database schema, config, CLI, app shell.
- Problems: 323 SQL (LeetCode lists exactly 323 Database problems; verified with one live listing call) and
  3,705 DSA, with statements, metadata, 9,362 example inputs; 164,112 open DSA test cases (60 per problem).
- **SQL curriculum, authored and loaded**: 63 blocks, 424 propositions (55 definitions, 73 axioms, 200 derived,
  96 traps), 668 premise links, 223 edges (106 needs, 104 helps, 13 relates), all 323 problems labelled
  (83 learn, 138 practice, 102 cold). `validate`: valid. `lint`: 11 warnings, all "a learn problem requires a block
  outside its own": ten blocks have no simpler first-contact problem in LeetCode's bank (justified in
  `data/work/sql-merge-log.md`).
- Verification of the SQL propositions: authors executed their examples on SQLite/DuckDB; three independent
  verifiers checked 272 propositions (every MySQL-specific claim, every trap, all of chapters 7 to 9 and 14),
  178 of them against MySQL 8.4 manual pages they fetched. 1 was wrong and 18 imprecise; all 19 corrections are
  applied (`scripts/apply_verify.py`). **Nothing was executed on a real MySQL server** (none installed).
- The owner's history is imported into `data/blocks.db`: 1,025 attempts (SQL 53 accepted / 6 wrong; DSA 748 / 218),
  186 solution files copied into `workspace/`.
- Engine, judge, importer, AI layer, template, both map views (Graph: force-directed nodes; Blocks: rectangles),
  workspace. 266 tests pass.
- Checked in the browser on a copy of the real database: graph view at block and proposition level, all
  arrangements and colour modes, hover card, click-through to the panel, a wrong local run → `missing_rows` →
  trace lit on the map → "Ask AI to pinpoint" (real call through the Claude CLI; correct diagnosis naming a
  proposition), workspace logged in to LeetCode.

### Not verified
- A real **Submit** to LeetCode (deliberately not sent; the path is tested against mocked responses only).
  LeetCode **Run** was verified live for one SQL and one DSA problem.
- The graph view's (now the Web layout's) animations: the owner's Mac has Reduce Motion on, so only the
  reduced-motion path was seen.
- codex-cli, anthropic and openai providers (written, parsers unit-tested, never run live). (codex-cli has since been
  verified live, section 5; the two API providers have not.)
- The template's swarm mode run purely from `template/prompts/` and the `/curriculum` skill invoked live (the SQL
  build followed the same roles with hand-written briefs).

### Known issues and open decisions
- (Fixed 2026-11-28.) `engine.confirm_trace`: confirming a trace whose suspect rows were already removed by the
  30-minute rule added a second −1.0. Now a failure without blame rows only stores the confirmed block.
- PageRank mass adds across paths, so a shared foundation (S1.1) can outrank a direct prerequisite in a trace.
- Edge `evidence` is measured from problem labels, which leave out trivially obvious prerequisites (S3.1 → S3.2
  measures 0.0), and relation multiplies by (0.5 + evidence): core needs are somewhat under-weighted.
- Merger's notes for the block architect: S1.3 (ORDER BY / LIMIT) is not under S2.0; S3.2 bundles the LEFT JOIN
  definition with counting, which pushes S3.3 and S6.2 to level 5; S8.2 holds three ideas (split candidate).
- Schema: problem labels cannot carry `symptoms`; `track.symptoms` cannot mark a tag label-only.
- `workspace/` is git-ignored (imported DSA files carry statement text in docstrings). Remove the line from
  `.gitignore` to version your solutions.
- (No longer true.) Nothing is committed beyond the first commit: phases 2 and 3 are committed; phase 4 is not.
- (No longer true.) DSA has no authored content: it was authored in phase 2 (section 12).

### Next steps
1. (Done.) Commit.
2. (Superseded: the SQL track is PostgreSQL, and every example was executed on PostgreSQL 18.) Run every
   proposition's example on a real MySQL 8.
3. First real Submit from the workspace, by the owner.
4. (Done in phase 2.) Author the DSA curriculum with `template/`.
5. A teaching mode on top of the propositions (probe → predict → explain → check per proposition), as
   LearnHarness does; add an embedding signal to `relation` if wanted.

## 10. Rules that must keep holding

- `~/Projects/lc`, `~/.cache/lc2`, `~/.cache/lc`, `~/.config/lc`, `~/Projects/learn` are read-only.
- Never print, log, commit or store a LeetCode cookie, session or CSRF token.
- LeetCode content lives only under `data/` (git-ignored). Curricula, template, docs and tests refer to problems
  by slug and never contain statement text.
- Requests to leetcode.com: the owner's own login, one at a time, ≥ 1.5 s apart in loops, stop on 403/429.
- `engine.record_attempt`, `set_grade`, `confirm_trace`, `rebuild`, `recredit` and `regrade` are the only writers of
  attempt / evidence / mastery / trace / relation, and the rule for one attempt is `engine._apply` only.
- "Done" is decided in `roadmap._done` only; standing and done stay two words.
- The words of grades, rungs, flags and the climb's reasons come from the server (grades.py, climb.py); a screen
  does not repeat them (grade.js mirrors grades.py and must be kept alike).
- Tests never call a model or LeetCode; the linker's cache and every report stay in the git-ignored `data/`.
- While developing, use a copy: `cp data/blocks.db data/dev-main.db`, then
  `BLOCKS_DB=data/dev-main.db BLOCKS_WORKSPACE=data/dev-workspace uv run python -m blocks --port 8640`.
- Library calls come from the installed package's code or docs, not from memory.

## 11. Commands

```sh
uv sync                                   # install
uv run pytest -q                          # the tests (count in section 14)
uv run python -m blocks init              # import problems from the lc cache, load every curriculum, rebuild, re-grade
uv run python -m blocks load sql          # validate + load a curriculum, rebuild relations and mastery, re-grade and replay
uv run python -m blocks history           # import past attempts (with their grades) and solution files from the lc app
uv run python -m blocks testbank          # load open DSA test cases
uv run python -m blocks recredit [sql]    # replay the history against the current curriculum
uv run python -m blocks regrade [sql]     # grade every counted attempt that has no grade yet, then replay
uv run python -m blocks link sql          # ask the AI which propositions each problem turns on (--dry-run first)
uv run python -m blocks refresh [sql]     # ask LeetCode again which languages it offers (--slug S, --dry-run)
uv run python -m blocks roadmap sql [--goal m2] [--md]   # the path in the terminal, or docs/roadmaps/sql.md
uv run python -m blocks                   # start on http://127.0.0.1:8620 (--open, --port, --reload)
uv run python -m blocks.curriculum lint curricula/sql/curriculum.json
uv run python scripts/merge_sql_curriculum.py [--write]
```

## 12. Phase 2 (in progress since 2026-11-27 11:00): PostgreSQL, DSA curriculum, milestones

The owner asked: switch SQL to PostgreSQL; build the DSA curriculum the same way as SQL ("generate the layout
first, then go"); give both tracks four milestones: m1 Fundamentals, m2 Screening, m3 Fair chance,
m4 Confident (FAANG / Anthropic level). Specs: CONTRACT §8 (milestones), §9 (PostgreSQL).

**If an agent stops (usage limit or otherwise)**, its partial work is on disk. Relaunch the same brief with a
"Resuming" note telling it to read its scratch folder first; never start from scratch. Reusable briefs are in
`data/work/briefs/` (`porter-common.md`, `dsa-surveyor.md`).

### SQL → PostgreSQL
- Plan: `data/work/pg-block-plan.md` (S7.7 dropped and absorbed by S4.4; generate_series replaces recursion for
  series; every MySQL fact replaced). The MySQL curriculum is kept at `data/work/sql-mysql-curriculum.json`.
- Labels: `data/work/pg-relabel.json` (done; 3 primaries moved, 41 traps rewritten; log `pg-relabel-log.md`).
- Porters, one per author group, write `data/work/pg-author-{A..E}.json`; scratch `data/work/porter_{a..e}/`
  (per-block .sql scripts, .out outputs, a build script that re-runs everything). Every example is executed on a
  real PostgreSQL 18: a dev cluster in `data/pgdev`, port 5441, user `blocks`, databases `porter_a..e`, `verify`.
  Start it with `LC_ALL=en_US.UTF-8 /opt/homebrew/opt/postgresql@18/bin/pg_ctl -D data/pgdev -o "-p 5441 -c
  listen_addresses=127.0.0.1 -c unix_socket_directories=''" -l data/pgdev/log.txt start` (without LC_ALL the
  postmaster dies on macOS).
- To do after the porters: merge (adapt `scripts/merge_sql_curriculum.py` to the `pg-author-*` inputs and
  `pg-relabel.json`; resolve "S4.4?: claim" placeholders and premises that cited S7.7 through group B's
  `s77_map`); validate; lint; milestones (`scripts/assign_milestones.py sql --file … --write`, then judgement);
  write `curricula/sql/curriculum.json`; `blocks load sql`; spot-verify claims against the PostgreSQL manual.
- Runner: `blocks/pgrun.py`, the app's own cluster in `data/pg` on port 5442; workspace files carry
  `-- @lc lang=postgresql|mysql`; 316 of 323 problems offer PostgreSQL on LeetCode. The other 7 (534, 1076, 1543,
  2082, 2253, 2494, 2893; LeetCode asked again on 2026-11-28: still MySQL / MS SQL / Oracle / Pandas only) are
  written in PostgreSQL here too since 2026-11-28 (`files.local_langs`; CONTRACT §9): PostgreSQL runs locally and
  all 7 were judged correct on their examples with a correct query (2253 as one statement through
  `to_jsonb(row)`, or as a PL/pgSQL function with dynamic SQL); Run on LeetCode and Submit need MySQL there.
  `importer.refresh_offers` re-asks LeetCode what it offers (CLI `blocks refresh [track] [--slug S] [--dry-run]`,
  wired on 2026-11-28).

### DSA
- Digests for agents: `data/digest/dsa-1..12.md` (the 1,213 problems with interview asks or in the owner's
  plan, full statements) and `data/digest/dsa-blocks.md` (the 149 bootstrap blocks).
- Survey: 12 shards, `data/labels/dsa-N.json` (crux, requires, tier, cue, trap, symptoms, complexity); findings
  about the block set accumulate in `data/work/dsa-survey-notes.md`.
- Layout (architect): `data/work/dsa-block-plan.md`, `curricula/dsa/curriculum.json` (blocks, links, milestones,
  symptoms, primaries; no propositions yet), `data/work/dsa-idmap.json`.
- To do after layout + survey: adjudicate the surveyor labels onto the final block ids (like
  `sql-relabel.json`); authors per author group (propositions, chains, motivation, cues; every example a Python
  snippet that is executed); verifiers; merge; validate; lint; load.

### Milestones
- Backend, format, template: CONTRACT §8; `scripts/assign_milestones.py` proposes a first assignment by
  cumulative interview-ask share per effort with prerequisite closure.
- To do: the milestone UI on the map (per-milestone progress in the top bar, filter / colour by milestone).

### Briefs and scripts for the remaining stages (written ahead, 2026-11-27 12:00)
All in `data/work/briefs/`: `porter-common.md` + `porter-{B,C,D}.md` (PostgreSQL port), `pg-runner.md`,
`milestone-ui.md`, `dsa-architect.md`, `dsa-surveyor.md` (shard N), `pg-merger.md` (merge + milestones + load the
PostgreSQL curriculum), `dsa-adjudicator.md` (surveyor labels onto the final DSA layout), `dsa-author-common.md`
(one author per author group of the DSA plan; Python examples executed), `verifier-common.md` (independent
checks, either track). An agent is started with "Read data/work/briefs/<file> and do the job it describes".
`scripts/merge_authors.py <track> --authors '<glob>'` merges authors' block files into the layout file
(placeholders resolved through `data/work/<track>-premise-map.json`). `scripts/apply_verify.py <track> --glob
'<pattern>' --write` applies verifier fixes (the MySQL-era findings are `sql-verify-*.json`: never apply those to
the PostgreSQL curriculum; name the PostgreSQL ones `sqlpg-verify-*.json`).

### Status at 13:50
- **PostgreSQL: done and loaded.** `curricula/sql/curriculum.json` is the PostgreSQL curriculum (62 blocks, 450
  propositions, every example executed on PostgreSQL 18; 456 claims independently verified, 62 corrections
  applied; milestones m1 10 / m2 24 / m3 19 / m4 9 blocks). Merge tooling: `scripts/merge_pg_curriculum.py`
  (`--after-verify --write` re-applies the merger's edits after a verifier pass), logs `data/work/pg-merge-log.md`,
  `pg-merge-edits.json`, `pg-premise-map.json`, `pg-milestones.json`. The MySQL version stays at
  `data/work/sql-mysql-curriculum.json`. The owner's 16 imported SQL solutions remain MySQL files (no lang header);
  new problems start in PostgreSQL.
- **Runner: done.** 316 PostgreSQL problems build and load; live LeetCode Run in PostgreSQL verified.
- **Milestones: done** (backend, template, UI).
- **DSA:** layout done (152 blocks, `data/work/dsa-layout.json` is a pre-adjudication backup); labels adjudicated
  (`data/work/dsa-relabel.json`, written into the layout's `problems`); authors A–J running, K–M queued
  (`data/work/briefs/dsa-author-common.md`, group lists in `dsa-block-plan.md`). Then: merge
  (`briefs/dsa-merger.md`), verify (`briefs/verifier-common.md`, outputs `dsa-verify-*.json`), load, browser check.
- The judge now emits index_error, key_error, recursion_depth and wrong_on_large for Python runs (CONTRACT §6).

### Final state at the end of phase 2 (2026-11-27 evening): everything the owner asked for is done
- **SQL in PostgreSQL**: `curricula/sql/curriculum.json` loaded (62 blocks, 450 propositions, 715 premise links,
  224 edges, 323 problems; m1 10 / m2 24 / m3 19 / m4 9 blocks). Examples executed on PostgreSQL 18; 456 claims
  verified, 62 corrections applied.
- **DSA, authored the same way**: `curricula/dsa/curriculum.json` loaded (152 blocks, 1,048 propositions, 1,459
  premise links, 420 edges, 3,187 problems; m1 34 / m2 45 / m3 44 / m4 29 blocks; lint 0 warnings). Examples
  executed on Python 3.11.15 and 3.15.2; 10 verifier files (`data/work/dsa-verify-*.json`), 93 corrections plus 5 by
  hand and 3 definitions rewritten. Rebuild order (see `data/work/dsa-merge-log.md`): `dsa-apply-label-edits.py`,
  `merge_authors.py`, evidence, `apply_verify.py dsa`, `blocks load dsa`.
- **History re-credit**: `engine.recredit` (CLI `blocks recredit [track]`, also run by `blocks load`) replays every
  attempt against the current curriculum. A backup taken before the first replay is `data/work/blocks-before-recredit.db`.
- **Judge**: Python failures are tagged index_error / key_error / recursion_depth / wrong_on_large as well.
- **Checked in the browser** on copies of the real database: both tracks' maps, block panels, propositions,
  problem sets, a wrong / right / invalid run in each language, traces, AI pinpoint, Ask AI, milestones strip.
  Screenshots: `data/screenshots/` (git-ignored: they show LeetCode statement text).
- **Tests**: 373 pass (`uv run pytest -q`).
- **Servers**: the app's PostgreSQL (`data/pg`, 5442) is started by the app when needed; the authors' cluster
  (`data/pgdev`, 5441) is stopped (start it only to re-run porter or verifier scripts).

### Known limits and next steps
- Nothing is committed yet beyond the first commit (the owner decides). (Since then phases 2 and 3 are committed.)
- Not verified live: a real Submit (the code path is tested with mocked responses); the codex / anthropic /
  openai AI providers (codex-cli since verified, section 5); the graph view's animations with Reduce Motion off.
- 113 of DSA's 170 needs edges measure evidence 0 (only the 1,213 surveyed problems carry `requires`); relation
  weights them by kind alone.
- 41 examples in DSA chapters 6, 12 and D18.1 use names defined in an earlier example of the same block, so they
  read as a sequence, not one by one.
- Six DSA blocks (D3.5, D5.6, D6.5, D17.11, D19.9, D20.14) have no cold problem; D6.5 and D11.10 have very few
  problems.
- A teaching mode on top of the propositions (probe → predict → explain → check), as LearnHarness does, is the
  natural next feature.

## 13. Phase 3 (2026-11-27 night): roadmaps per goal

The owner asked for a recommended path per goal for both tracks, from the most fundamentals up to each endpoint.
- `blocks/roadmap.py`: `roadmap(con, track, goal, personal)` and `to_markdown(con, track)`; CONTRACT §10 has the
  payload. A roadmap to goal mK has stages m1..mK; inside a stage the blocks are ordered by level, then chapter, then
  the curriculum's order (so prerequisites always come first); per block up to 2 learn and 3 most-asked practice
  problems; per stage a blind checkpoint of up to 5 cold problems (one per block, listed without blocks, in a hashed
  order). Personal fields: block state / p / open, problem status, `next` (the first block on the path that is not
  solid and its first unsolved problem; since 2026-11-28: not done, section 14).
- Problem rows gained `asks` and `planned` (from the lc app: `importer.import_asks`, run by `blocks history` / `init`).
- `GET /api/roadmap`; CLI `blocks roadmap <track> [--goal mK] [--md] [--out FILE]`; docs `docs/roadmaps/sql.md`,
  `docs/roadmaps/dsa.md` (generic, no personal data; regenerate after any curriculum change).
- Frontend: a Roadmap view (`#/<track>/roadmap[/<goal>]`) with goal tabs, stages, problems with status, "you are
  here", Continue, checkpoints, and "Show on map" drawing the path on the graph; a "Next step" card on the home panel.
  (Since 2026-11-28 this view is the Path page, the page the app opens on; section 14.)
- Tests: `tests/test_roadmap.py`.

## 14. Phase 4 (2026-11-28): links, grades, the climb, the Path as home

The owner asked that every proposition lead to problems, that every solve say how it went, that the app show how far
each proposition has climbed and what to solve again, that "done" mean one thing, and that the app open on what to
do next. Specs: CONTRACT §11 to §15; the shared brief `data/work/briefs/climb-spec.md`; the research note
`docs/MASTERY.md`; the calibration report `data/work/calibration.md`; the usability review `data/work/ux-review.md`.

### Changelog, 2026-11-28
- **Links** (CONTRACT §11): `problems[].props` in the curriculum file (schema), validated and loaded by
  `curriculum.py` into the new table `problem_prop`; two lint rules, `trap-unsprung` and `problem-unlinked`; produced
  by `blocks link <track>` (`linker.py`, answers cached in `data/work/links/<track>/`). Both curricula are linked.
  `/api/props` counts each proposition's problems; `/api/block` lists each problem's propositions; `/api/problem`
  has `turns_on`.
- **Grades** (CONTRACT §12): columns `attempt.grade`, `miss`, `help`, `graded`; `grades.py`; every counted attempt
  graded at record time; one sitting is one evidence event; credit by grade; a hinted solve is not proof;
  `engine.set_grade`, `engine.regrade`, `POST /api/attempt/{id}/grade`, `GET /api/grades`, CLI `regrade`. The
  imported history carries the grades of the owner's earlier app (1,021 of 1,025 records: 526 clean, 264 hint, 224
  fail, 7 self-fixed).
- **Blame rule**: a failure is shared among the problem's own blocks (primary and required), by 1 − p, not spread
  over the trace's suspects. The trace stays for display and confirmation.
- **Standing** (`mastery.py`): order weights (DECAY 0.8) in place of the 30-day half-life; `solid` needs two
  independent solves of the block's own problems (`PROOF_COUNT`). `web.refresh_mastery` rebuilds the rows at start.
- **The climb** (`climb.py`, `api/climb.py`, CONTRACT §13): rung, standing, flags and next step per proposition;
  roll-ups; `/api/climb`, `/api/journey`; `climb` merged into `/api/block/{id}` (api/graph.py `_block`).
- **Done** (CONTRACT §14): `roadmap._done` and `done_blocks`; `/api/graph` marks blocks `done` / `open` and
  milestones `done` / `reached` by it; `/api/tracks` too.
- **The Path page** (`roadmap.py`, `js/roadmap.js`, `path.css`): the home page; a "Now" card with the next problem
  and up to three problems to solve again (the journey's `again`), then the steps per stage with each block's
  standing and `state_why`, a climb bar and grade marks; `minutes_left`; cold problems are never recommended.
- **Navigation** (`index.html`, `js/main.js`): the app opens on Path; the top bar has Path, Map, Journey and a
  Continue button; the map has its own bar (how the blocks stand, the milestone strip, Legend), a Level switch and a
  View menu (colour, arrangement, needs only, reset layout); the two map layouts are called Web and Grid; new routes
  `#/<t>/journey` and `#/<t>/b/<code>/p<N>`; a narrow-window layout (under 900 px and 700 px).
- **Side panel** (`js/panel.js`, `js/climb.js`, `climb.css`): the block's climb card and next step, a jump bar
  (Idea, Propositions, Problems, Links, History) that marks the part in view, each proposition with its rung, its
  problems (untried cold problems counted, not named) and its ladder, focus on one proposition ("Only this one");
  hovering a row lights the map (`setPoint` / `onPoint`).
- **Map** (`js/graph*.js`, `tooltip.js`, `map.js`, `sim.js`, `arrange.js`, `graph-climb.css`): links drawn to be read,
  block-to-block links between the boxes at the proposition level, sources starred, traps a plain diamond, each
  proposition coloured by its own standing with rung arcs and flags, the proposition in focus under a sight,
  `setClimb`, arranged by milestone by default.
- **Journey** (`js/journey.js`, `journey.css`), **search** (`api/search.py`, `js/search.js`, `search.css`), the **AI
  model picker** (`ai.py`, `js/ai-picker.js`, `ai.css`), and **Ask AI** with the proposition in focus and the climb
  (`context.py`, `api/chat.py` `prop_id`, `js/chat.js`).
- **Workspace** (`js/workspace*.js`, `judge.py`, `api/problems.py`, `files.py`): PostgreSQL offered locally on every
  SQL problem (`files.local_langs`); Copy; the grade control ("How did it go?") and grades in the Attempts tab;
  hints as a three-step ladder (cue, trap, the propositions) that marks the sitting as hinted (`-- @lc help=hint`);
  "Next problem" after a solve (`judge.next_problem`); the statement pane widens to fit its tables.
- **Shared**: `js/grade.js`, `grade.css` (grade marks and the grade control); notifications leave by themselves
  (`ui.toast`, 6 s, 9 s with an action, held while hovered or focused); the rung colours are tokens in `app.css`.
- **CLI**: `link`, `refresh`, `regrade`; `load` and `init` now also re-grade and replay.
- **Fixed**: `confirm_trace` no longer adds a second −1.0 for a failure whose evidence was already dropped.

### What was measured
- Tests: `uv run pytest -q` at 15:43: 526 passed (earlier in the afternoon, while the estimator and the AI context
  were being changed, 516 passed and 2 failed; none fails now).
- Links: sql 1,079 links, all 323 problems linked, 337 of 450 propositions and 80 of 103 traps reached; dsa 5,717
  links, 3,103 of 3,187 problems linked, 949 of 1,048 propositions and 239 of 254 traps reached (model
  `claude-sonnet-5-5`, 68 and 188 questions; dsa about 970k tokens in, 88k out). Lint after linking: sql 23
  `trap-unsprung`, 11 `learn-reaches-out`; dsa 15 `trap-unsprung`, 84 `problem-unlinked`. Both files validate.
- Block standing over the day, read from the database and the backups in `data/work/` (read-only; before 15:30 the
  rows were computed with the half-life, so they also drifted with the clock):

  | moment | sql solid / shaky / weak / unseen | dsa solid / shaky / weak / unseen |
  |---|---|---|
  | before links (`blocks-before-links.db`, 13:44) | 5 / 12 / 0 / 45 | 53 / 36 / 7 / 56 |
  | before regrade (`blocks-before-regrade.db`, 14:52) | 6 / 12 / 0 / 44 | 53 / 36 / 7 / 56 |
  | graded, before the blame rule (`blocks-before-blame.db`, 15:19) | 7 / 11 / 0 / 44 | 37 / 52 / 7 / 56 |
  | after the blame rule, before the estimator (as reported in the session) | 8 / 10 / 0 / 44 | 29 / 56 / 3 / 64 |
  | now: new estimator (`data/blocks.db`, 15:43) | 9 / 9 / 0 / 44 | 40 / 45 / 3 / 64 |

- Grading moved DSA from 53 solid to 37 (14:52 to 15:19): hinted solves credit 0.4 and are not proof (241 of the 264
  imported hints are the earlier app's Anki "Hard" button, calibration.md).
- The blame rule left 8 DSA blocks with no evidence at all (D7.7, D10.5, D15.3, D16.5, D17.16, D19.12, D20.7, D21.5):
  their only evidence had been shares of other problems' failures.
- The climb now (15:43), testable propositions by rung Unseen / Met / Guided / Solo / Firm / Mastered: sql 337:
  284 / 1 / 1 / 35 / 11 / 5, with 11 slipped and 26 due; dsa 949: 642 / 12 / 3 / 169 / 110 / 13, with 135 slipped
  and 185 due. Their standing: sql 24 solid, 28 shaky, 1 weak; dsa 204 solid, 91 shaky, 12 weak.
- Calibration of the estimator on the owner's history (`data/work/calibration.md`): no estimator predicts the next
  sitting better than another (79% of the record is Anki reviews scheduled to equalise recall); the order-weight rule
  was chosen for its properties (a weak block is never raised by time; clean + hint is not solid; two independent
  solves are; the standing never contradicts `due`).

### Decisions and why
- **One sitting is one evidence event.** Retries in one sitting are one piece of evidence; three wrong submissions
  before an accept are a self-fixed solve, not three failures and a pass.
- **Credit by grade; only an independent solve is proof.** A solve after a hint shows less than one without; a hinted
  solve can no longer make a block solid.
- **Blame on the problem's own blocks.** The trace's suspects reach down into blocks the problem only leans on, and
  their −1.0 shares pulled down blocks the learner had never worked on. The trace still ranks the suspects for the
  learner, who can confirm any block.
- **Order of evidence, not its age.** A half-life turned blocks shaky by time alone and let `solid` expire after
  17.5 days while `due` waited 45; the calibration found no fading that predicted better. Time acts through the
  climb's `due` only. Two proofs make "one clean plus one hint" not solid by rule rather than by a margin.
- **The climb apart from the standing.** Practice scores are a poor guide to learning (docs/MASTERY.md); a rung says
  what kind of evidence exists and is never taken back; current trouble is a flag. Rungs 4 and 5 are Firm (kept or
  carried) and Mastered (both), as amended after docs/MASTERY.md's "What I would change" (the brief had Varied and
  Retained in a fixed order).
- **One rule for done.** The usability review found "done", "open" and "solid" saying different things (a block done
  on the path while the blocks after it were not open on the map). Done now opens what is built on it everywhere;
  standing is shown separately.
- **The Path first.** The app answers "what do I do now" before "what is there"; the map is one click away.
- **Links by a model, block by block, cached.** A block's propositions are the unit a model can judge in one look;
  the cache keyed by the question makes a re-run after an edit cheap.

### Known limits and what is not verified
- **The climb names cold problems.** `climb._candidates` takes every linked problem, and `_pick` / `_least_recent`
  order tiers learn, practice, cold (`blocks/climb.py`, about lines 251-282); the block fallback in `_block` (about
  line 446) walks the block's primary problems cold included. Read on the live database: 40 of 325 sql and 310 of
  924 dsa proposition steps name a cold problem (40 and 280 never tried), 4 sql and 63 dsa block steps, and 3 sql
  and 17 dsa of the 25 `again` rows. These reach the Path page's "Solve again", the Journey and the side panel's climb card, with their
  block and proposition named. The path itself (`roadmap.py`) never offers a cold problem.
- **"Reached" is not one rule everywhere yet.** The map, the milestone strip, `/api/tracks` and the AI context's MAP
  (`context._load`, `_header`) use done (CONTRACT §14); the Path page's goal tabs, `goals[].reached`,
  `stages[].milestone.reached` and the default goal use `engine.milestones`, which says reached when every block is
  solid (`blocks/roadmap.py` line 243). The tutor's system prompt still describes a reached milestone and the open
  edge by "solid" (`blocks/context.py` lines 45-46 and 65) while the MAP it reads says "done".
- **"Solved" by verdict in some places, by grade in others.** `engine.graph` (`n_solved`), `engine.props_graph`
  (`n_solved`), `block_detail` (`status`), `judge.next_problem` and `/api/search` (`status`) count an accept as solved
  even when it is graded `fail`; the path (`roadmap._solved`) and the climb go by the grade.
- **Comments the code no longer matches** (no behaviour depends on them): `blocks/roadmap.py` line 23 says `_done` is
  "now: the block is solid"; `blocks/static/js/main.js` lines 1-14 still speak of the top bar's milestone strip and
  the roadmap as "the third view"; `js/climb.js` line 4 and the `path.css` / `journey.css` headers call rung 5
  "retained"; `js/journey.js` line 32 keeps fallback rung keys `varied`, `retained` (used only when a payload has no
  rung names); the Legend in `index.html` (line 142) says the milestone strip is "filled by its solid blocks" (it is
  filled by done blocks); `schema.sql` still lists the evidence reason `cleared`, which nothing writes.
- **The words of the grades live twice**: `blocks/grades.py` and `js/grade.js`. Keep them alike.
- **Links** come from one model pass per block; `blocks link` has no blind second pass. 84 dsa problems turn on no
  proposition; 23 sql and 15 dsa traps no problem springs.
- **The estimator choice rests on weak evidence** (calibration.md: the record cannot separate the candidates).
- **Not verified in this documentation pass**: nothing was looked at in a browser; the screens are described from
  their code and the module docstrings. A real Submit, the anthropic / openai providers and animation with Reduce
  Motion off stay unverified (section 12).
- Nothing of phase 4 is committed (the owner decides).

### Next steps
1. Keep cold problems out of the climb's steps and `again` (or veil them as the workspace does), and make the Path
   tabs and the tutor's system prompt use the rule for done.
2. Decide whether "solved" means accepted or graded as a solve, and use one helper everywhere.
3. Fix the stale comments listed above.
4. Look at the 84 unlinked dsa problems and the unsprung traps (`blocks.curriculum lint`); re-run
   `blocks link <track> --block <id>` where a block's propositions changed.
5. Commit.
