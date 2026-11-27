# Handoff: everything needed to continue this project cold

Written 2026-11-27 and updated at the end of the build, for another model or a set of agents taking over. Read this first, then
`docs/CONTRACT.md` (the binding interfaces) and `docs/PRINCIPLES.md` (the learning principles). Section 9 says
exactly what is finished, what is in flight, and what to do next, step by step.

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
   (written by the template:                          │   track chapter block prop chain edge          ◀── leetcode.com (own login)
    TEMPLATE.md + prompts, by agents)                 │   problem testcase block_problem
                                                      │   attempt evidence mastery trace relation chat
                                                      ▼
   Browser (blocks/static, no build) ── HTTP JSON ──▶ Starlette (blocks/web.py, port 8620)
     map of blocks · block panel · Ask AI             ├─ api/graph.py    → engine.py (mastery.py, relation.py, trace.py)
     workspace: statement · editor · run · submit     ├─ api/problems.py → judge.py (sqlrun.py, pyrun.py, leetcode.py, files.py)
     trace view: suspects lit on the map              └─ api/chat.py     → context.py (pack) + ai.py (claude CLI / codex CLI / APIs)
```

Stack: Python 3.12+ (uv), Starlette + uvicorn, stdlib sqlite3, requests, beautifulsoup4, cryptography, jsonschema.
Frontend: vanilla ES modules and CSS, no framework, no build step, no CDN; CodeMirror 6 vendored as one file.
Two tracks: `sql` (LeetCode Database, MySQL) and `dsa` (LeetCode Algorithms, Python 3).

## 3. Repository layout (every file)

```
README.md                      what the app is, how to start it, the loop, the commands
pyproject.toml, uv.lock        package `blocks`; pytest configured with pythonpath = ["."]
.gitignore                     ignores data/ (LeetCode content + activity never go into git)
.claude/launch.json            preview servers: `blocks` (8620, real db), `blocks-dev` (8640, data/dev-main.db)
.claude/skills/curriculum/SKILL.md   `/curriculum <context> :: <goal>`: runs the template in this repo

docs/CONTRACT.md               binding: vocabulary, file owners, Python interfaces, HTTP payloads, symptom vocabularies
docs/PRINCIPLES.md             the learning principles + the block refinement + what they require of a curriculum file
docs/HANDOFF.md                this file

template/TEMPLATE.md           THE TEMPLATE (778 lines): inputs, field reference, 9 stages with exit conditions,
                               single-agent and swarm modes, quality bars, anti-patterns, revision
template/curriculum.schema.json  the output format (JSON Schema 2020-12); authoritative
template/prompts/*.md          swarm role briefs: surveyor, block-architect, linker, adjudicator, author, verifier, merger
template/example/curriculum.json, verify.py   worked example (time value of money, 11 blocks, 57 props); verify.py recomputes its claims
template/README.md             one-page overview of the template

curricula/sql/curriculum.json  the authored SQL curriculum: 63 blocks, 424 propositions, 223 edges, 323 labelled problems
curricula/dsa/curriculum.json  mechanical bootstrap from lc's dsa-prereq-map (149 blocks, 395 edges, 3,193 labels, no propositions)

blocks/schema.sql              the database, with comments on every table and column
blocks/config.py               paths, port 8620; env overrides BLOCKS_DB, BLOCKS_DATA, BLOCKS_WORKSPACE, BLOCKS_PORT, LC_REPO, LC_CACHE
blocks/db.py                   connect() (Row factory, WAL, FK on, creates schema), rows(), one(), jload(), jdump(), meta_get/set
blocks/__main__.py             CLI: serve (default) | init | load <track> | validate <file> | sync <track> | history | testbank
blocks/web.py                  Starlette app: mounts `routes` from api/graph.py, api/problems.py, api/chat.py; /api/health; /static
blocks/curriculum.py           read, validate(doc) -> errors, lint(doc) -> warnings, load(con, doc), levels(); CLI `python -m blocks.curriculum lint|evidence <file>`
blocks/importer.py             upsert_question, import_lc_cache, import_testbank, import_solutions, import_history, sync_track, import_all
blocks/engine.py               record_attempt, confirm_trace, rebuild, tracks, graph, block_detail, get_trace (the only writer of attempt/evidence/mastery/trace)
blocks/mastery.py              mastery of a block as a pure function of its evidence rows
blocks/relation.py             personalized PageRank relatedness; fills table `relation`
blocks/trace.py                suspects for a failed attempt
blocks/leetcode.py             LeetCode client: login discovery, whoami, fetch_question, run, submit, list_slugs
blocks/sqlrun.py               MySQL-dialect query -> SQLite, run on an example in a subprocess; result comparison; symptoms
blocks/pyrun.py                run a Python `class Solution` on cases in a subprocess (ListNode/TreeNode supported)
blocks/judge.py                get_problem, examples, run(con, slug, code, where), submit(con, slug, code); expected outputs parsed from statements
blocks/files.py                workspace files: workspace/<track>/<num>. <title>.<ext> in the lc app's `@lc code=start/end` format
blocks/ai.py                   provider adapter: status(), stream(), explain_trace()
blocks/context.py              pack(): the token-budgeted map context; SYSTEM_PROMPT for the tutor
blocks/api/graph.py            GET /api/tracks, /api/graph, /api/props, /api/block/{id}, /api/trace/{id}; POST /api/trace/{id}/confirm
blocks/api/problems.py         GET /api/problem/{slug}; PUT /api/code/{slug}; POST /api/run, /api/submit, /api/attempt
blocks/api/chat.py             GET /api/ai/status; POST /api/chat (SSE); GET /api/chat/{thread}; POST /api/trace/{id}/explain

blocks/static/index.html, app.css          the single page; all design tokens as CSS variables on :root (light + dark)
blocks/static/js/main.js       router (#/sql, #/sql/b/S3.2, #/sql/t/12, #/p/<slug>), top bar, state, wiring
blocks/static/js/graph.js, sim.js, arrange.js, graph-*.js, viewport.js, tooltip.js
                               the Graph view (default): force-directed nodes (own physics), drag/pin, arrange by
                               free/depth/chapter/mastery, colour by mastery/generators/chapter, block or proposition level
blocks/static/js/map.js, layout.js         the Blocks view (SVG): rectangles in rows by level, pan/zoom, selection, keyboard
blocks/static/js/panel.js      right panel "Block" tab
blocks/static/js/chat.js, markdown.js      right panel "Ask AI" tab (SSE stream, safe markdown, block-code links)
blocks/static/js/trace.js      trace overlay on the map and the suspects card
blocks/static/js/api.js, ui.js             fetch helpers; el(), svg(), toast(), STATE, stateDot(), ago(), announce()
blocks/static/js/workspace*.js, workspace.css   the problem workspace (statement, CodeMirror editor, run/submit, result tables with diff, trace card)
blocks/static/js/fixtures.js, workspace-fixtures.js, fixtures/   offline fixture mode (?fixtures=1)
blocks/static/vendor/codemirror.js         CodeMirror 6 bundle, built by scripts/build_editor.sh

scripts/bootstrap_from_lc.py   compile a structure-only curriculum from lc's prerequisite map (how the two bootstraps were made)
scripts/merge_labels.py        merge surveyor shards data/labels/sql-*.json -> sql-merged.json, print decisions needed
scripts/merge_sql_curriculum.py   merge authors' output + final labels into curricula/sql/curriculum.json (section 8)
scripts/apply_verify.py        apply verifiers' corrections (data/work/sql-verify-*.json) to the curriculum file
scripts/make_fixtures.py       regenerate frontend fixtures from the database
scripts/build_editor.sh        rebuild the CodeMirror bundle

tests/test_{curriculum,engine,judge,importer,ai}.py   266 tests, all passing (`uv run pytest -q`)

data/                          git-ignored. blocks.db (the real database), dev-main.db (+ dev-workspace/) for rehearsal,
                               digest/ (problem statements as text, 5 shards, for agents), labels/, work/ (authoring files)
workspace/sql, workspace/dsa   the owner's solution files (created on first save or by `blocks history`)
```

## 4. Data model (`blocks/schema.sql` is authoritative)

Ids are text and track-prefixed in the database (`sql:S3.2`); inside a curriculum file they are local (`S3.2`).

**Curriculum layer** (replaced as a whole per track by `curriculum.load`):
- `track(id, name, goal, lang, symptoms JSON {tag: description}, version, loaded_at)`
- `chapter(track, id, name, pos)`
- `block(id, track, code, chapter, name, short ≤20 chars, kind foundation|derived, definition, motivation, cues JSON, symptoms JSON, effort 1..5, weight 0..1, level, pos)`; `level` = 0 with no `needs` into it, else 1 + deepest prerequisite (computed on load)
- `prop(id '<block>/p<k>', block_id, pos, kind axiom|definition|derived|trap, text, example, why)`
- `chain(conclusion, premise)`: the premises that jointly imply a proposition
- `edge(src, dst, kind needs|helps|relates, why, weight, evidence)`: `src` is used by `dst`; default weights needs 1.0, helps 0.4, relates 0.25; `evidence` = measured share of dst's problems that also required src

**Problem layer** (LeetCode's content; local only):
- `problem(slug, track, num, qid, title, diff E|M|H, premium, content HTML, meta JSON, snippets JSON, ordered, fetched_at, source)`
- `testcase(id, slug, kind example|bank|failed|custom, pos, input, expected, source)`; SQL input is `{"headers":{table:[cols]},"rows":{table:[[…]]}}`, expected `{"headers":[…],"values":[[…]]}`; DSA input is newline-separated arguments
- `block_problem(block_id, slug, role primary|requires, tier learn|practice|cold, pos, cue, trap)`

**Activity layer**:
- `attempt(id, ts, day, track, slug, block_id, origin run_local|run_leetcode|submit|manual|legacy, verdict accepted|wrong|error|tle|mle|unknown, counts, minutes, code, symptoms JSON, detail JSON, lc_id)`
- `evidence(attempt_id, block_id, signal −1..1, reason)`: credit assignment; mastery is a function of these rows only
- `mastery(block_id, state unseen|weak|shaky|solid, p, n_pass, n_fail, last_ts, updated)`; no row = unseen
- `trace(id, attempt_id, created, origin, suspects JSON, ai JSON, confirmed)`
- `relation(a, b, score)`: top 12 related blocks per block
- `chat(id, thread, ts, role, content, focus JSON, tokens_in, tokens_out)`; `meta(key, value)`

## 5. The algorithms (decided; constants are module-level)

**Mastery** (`mastery.py`): each evidence row weighs `|signal| × 0.5^(age_days / 30)`.
`p = (1 + Σ positive) / (2 + Σ all)`. `unseen`: no rows. `solid`: p ≥ 0.70 and at least one `primary_pass` row.
`weak`: p < 0.45. Otherwise `shaky`. Recomputed from scratch, never incremented.

**Evidence** (`engine.record_attempt`): accepted and counted → +1.0 `primary_pass` on the primary block, +0.5
`required_pass` on each `requires` block (or +0.25 `implied_pass` on the primary's direct needs when the problem
has no `requires` rows). Not accepted → a trace is built and −1.0 is spread over its suspects in proportion to
score (`suspect`). Failures on one slug within 30 minutes count once (earlier failures' evidence is removed).
A local run counts only when it fails; submit / manual / legacy always count. Unlabelled problem: attempt row only.
`confirm_trace` replaces the suspects' rows with −1.0 `confirmed` on the chosen block.

**Relation** (`relation.py`): personalized PageRank. Start at block a, walk *down* (dst → src) with transition
weights = edge weight × (0.5 + evidence) when evidence is measured; `relates` both ways; damping 0.55; power
iteration; top 12 stored. No model, no tokens. (Chosen because PageRank over a concept graph is the retrieval core
of HippoRAG-style systems and needs nothing but the graph; embedding similarity could be added as a second signal
but needs a local embedding model, which this machine does not have set up.)

**Trace** (`trace.py`): candidates = the failed problem's primary block (origin), its `requires` blocks, and every
block reachable downward via needs/helps. `score = relation(origin → c) × weakness(c) × symptom(c)`, normalised;
weakness = 1 − p (0.6 if unseen); symptom = 1 + 1.5 × share of the attempt's symptom tags listed on the block;
`requires` blocks get a relation floor of 0.10; best 6 with score ≥ 0.03. `path` = strongest chain of blocks from
origin to suspect; `why` = a sentence generated from the edge reason, matched symptoms and the record.

**Symptoms** (`sqlrun.py`, `judge.py`; vocabulary in CONTRACT §6): derived mechanically from got vs expected:
wrong_columns, empty_result, missing_rows, extra_rows, duplicate_rows, wrong_order, rounding, null_vs_value,
inflated_aggregate, wrong_values, syntax_error, runtime_error, time_limit. Blocks list the tags that point at them
(plus label-only `tie_handling`, `date_boundary`).

**AI context** (`context.py pack()`): a token-budgeted (default 2,500, estimated as chars/4), deterministic text:
header (goal, legend, counts) → one line per block (`S3.2 Keep every entity | L2 | shaky .62 | needs S3.1 …`;
large tracks collapse unseen/unrelated blocks to per-chapter counts) → the focus block expanded (definition,
motivation, cues, propositions with premises, needs with reasons, problems with status) → nearest relations at
medium detail → the trace (attempt, suspects, trimmed code) → the problem (never the statement) → last 8 attempts.
Measured: SQL with a focus block ≈ 1,700 tokens before propositions existed.

**AI providers** (`ai.py`): `claude-cli` (default; verified live): `claude --print --output-format stream-json
--include-partial-messages --verbose --system-prompt-file <tmp> --tools "" --safe-mode --strict-mcp-config
--disable-slash-commands --no-session-persistence --model sonnet`, prompt on stdin, cwd an empty temp dir.
Also `codex-cli`, `anthropic` (ANTHROPIC_API_KEY), `openai` (OPENAI_API_KEY): written, parsers unit-tested, not
run live. Select with `BLOCKS_AI`, model with `BLOCKS_AI_MODEL`. `explain_trace` sends the failed code, verdict,
symptoms and the top 5 suspects' propositions, and expects JSON `{block_id, prop_id, summary, next_step}`.

**Judging**: local SQL run = the lc app's MySQL→SQLite translation, ported (11 of the owner's 11 finished SQL
solutions pass locally). Expected outputs are parsed from the statement's example. Local Python run covers ordinary
function problems; design-class, interactive and LeetCode-driver problems return `unknown` and must run on
LeetCode. LeetCode Run (`interpret_solution`) and Submit use the owner's login, found at run time from: env
`LEETCODE_SESSION`+`LEETCODE_CSRF`, `~/.config/lc/cookies.json`, `~/.cache/lc2/login-last.json`,
`~/.cache/lc/login-last.json`, then the browser cookie store. Tokens are never printed, logged or stored.

## 6. HTTP API and pages

Exact payloads are in `docs/CONTRACT.md` §4. Summary:
`GET /api/tracks` · `GET /api/graph?track=` · `GET /api/props?track=` (propositions and premise links) · `GET /api/block/{id}` · `GET /api/trace/{id}` ·
`POST /api/trace/{id}/confirm` · `POST /api/trace/{id}/explain` · `GET /api/problem/{slug}` · `PUT /api/code/{slug}` ·
`POST /api/run {slug, code, where: local|leetcode}` · `POST /api/submit` · `POST /api/attempt` ·
`GET /api/ai/status` · `POST /api/chat` (Server-Sent Events: `delta`, `done`, `error`) · `GET /api/chat/{thread}` ·
`GET /api/health`.

Pages (hash routes): `#/sql` map · `#/sql/b/S3.2` map with a block open · `#/sql/t/12` map with a trace lit ·
`#/p/<slug>` workspace. Map: blocks as rectangles in rows by level (level 0 at the bottom, reasoning upward),
coloured by mastery (gray unseen, red weak, amber shaky, green solid, plus a glyph), "open" marker on blocks whose
needs are all solid; edges needs solid / helps dashed / relates dotted. Right panel tabs: Block and Ask AI.

## 7. The template and the curriculum file

`template/TEMPLATE.md` is self-contained (works pasted into ChatGPT). Nine stages: (1) fix the goal and the unit of
evidence, (2) survey every task and find its crux + requires, (3) form blocks, (4) links needs/helps/relates,
(5) propositions and chains, (6) motivation, cues, symptoms, (7) problem sets and tiers, (8) verify (validator +
judgement checks + execute claims), (9) emit. Swarm mode: shard the survey, two blind passes for crux labels and
needs-links, adjudicate, one coordinator owns the block list and the merge. Role briefs in `template/prompts/`.

File format (`template/curriculum.schema.json`): `{format: 1, track{id,name,goal,context,lang,symptoms},
chapters[{id,name}], blocks[{id,chapter,name,short,kind,definition,motivation,cues[],symptoms[],effort,weight,
props[{id,kind,text,from[],why,example}]}], edges[{from,to,kind,why,weight,evidence}],
problems[{slug,primary,requires[],tier,cue,trap}]}`.
Check: `uv run python -m blocks validate <file>` (errors) and `uv run python -m blocks.curriculum lint <file>`
(quality warnings). Load: `uv run python -m blocks load <track>`.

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
- The graph view's animations: the owner's Mac has Reduce Motion on, so only the reduced-motion path was seen.
- codex-cli, anthropic and openai providers (written, parsers unit-tested, never run live).
- The template's swarm mode run purely from `template/prompts/` and the `/curriculum` skill invoked live (the SQL
  build followed the same roles with hand-written briefs).

### Known issues and open decisions
- `engine.confirm_trace`: confirming a trace whose suspect rows were already removed by the 30-minute rule adds a
  second −1.0.
- PageRank mass adds across paths, so a shared foundation (S1.1) can outrank a direct prerequisite in a trace.
- Edge `evidence` is measured from problem labels, which leave out trivially obvious prerequisites (S3.1 → S3.2
  measures 0.0), and relation multiplies by (0.5 + evidence): core needs are somewhat under-weighted.
- Merger's notes for the block architect: S1.3 (ORDER BY / LIMIT) is not under S2.0; S3.2 bundles the LEFT JOIN
  definition with counting, which pushes S3.3 and S6.2 to level 5; S8.2 holds three ideas (split candidate).
- Schema: problem labels cannot carry `symptoms`; `track.symptoms` cannot mark a tag label-only.
- `workspace/` is git-ignored (imported DSA files carry statement text in docstrings). Remove the line from
  `.gitignore` to version your solutions.
- Nothing is committed beyond the first commit.
- DSA has no authored content (structure and labels only).

### Next steps
1. Commit.
2. Optional but valuable: run every proposition's example on a real MySQL 8 (a Docker image, about 600 MB
   download: needs the owner's OK), and fix what differs.
3. First real Submit from the workspace, by the owner.
4. Author the DSA curriculum with `template/` (149 blocks; section 8 describes the procedure used for SQL).
5. A teaching mode on top of the propositions (probe → predict → explain → check per proposition), as
   LearnHarness does; add an embedding signal to `relation` if wanted.

## 10. Rules that must keep holding

- `~/Projects/lc`, `~/.cache/lc2`, `~/.cache/lc`, `~/.config/lc`, `~/Projects/learn` are read-only.
- Never print, log, commit or store a LeetCode cookie, session or CSRF token.
- LeetCode content lives only under `data/` (git-ignored). Curricula, template, docs and tests refer to problems
  by slug and never contain statement text.
- Requests to leetcode.com: the owner's own login, one at a time, ≥ 1.5 s apart in loops, stop on 403/429.
- `engine.record_attempt` is the only writer of attempt / evidence / mastery / trace.
- While developing, use a copy: `cp data/blocks.db data/dev-main.db`, then
  `BLOCKS_DB=data/dev-main.db BLOCKS_WORKSPACE=data/dev-workspace uv run python -m blocks --port 8640`.
- Library calls come from the installed package's code or docs, not from memory.

## 11. Commands

```sh
uv sync                                   # install
uv run pytest -q                          # 266 tests
uv run python -m blocks init              # import problems from the lc cache, load every curriculum, rebuild
uv run python -m blocks load sql          # validate + load a curriculum, rebuild relations and mastery
uv run python -m blocks history           # import past attempts and solution files from the lc app
uv run python -m blocks testbank          # load open DSA test cases
uv run python -m blocks                   # start on http://127.0.0.1:8620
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
  `-- @lc lang=postgresql|mysql`; 316 of 323 problems offer PostgreSQL on LeetCode, the other 7 stay MySQL.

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
- Nothing is committed yet beyond the first commit (the owner decides).
- Not verified live: a real Submit (the code path is tested with mocked responses); the codex / anthropic /
  openai AI providers; the graph view's animations with Reduce Motion off.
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
  solid and its first unsolved problem).
- Problem rows gained `asks` and `planned` (from the lc app: `importer.import_asks`, run by `blocks history` / `init`).
- `GET /api/roadmap`; CLI `blocks roadmap <track> [--goal mK] [--md] [--out FILE]`; docs `docs/roadmaps/sql.md`,
  `docs/roadmaps/dsa.md` (generic, no personal data; regenerate after any curriculum change).
- Frontend: a Roadmap view (`#/<track>/roadmap[/<goal>]`) with goal tabs, stages, problems with status, "you are
  here", Continue, checkpoints, and "Show on map" drawing the path on the graph; a "Next step" card on the home panel.
- Tests: `tests/test_roadmap.py`.
