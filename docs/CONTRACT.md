# Contract

The single source of truth for every shape that crosses a module boundary. If you are building one part, build
against this file and `blocks/schema.sql`, not against another part's code. Do not rename anything here. If the
contract is wrong or missing something you need, say so in your final report and work around it inside the files
you own; do not edit another owner's files.

## 1. What this is

`blocks` is a local app (Python 3.12+, Starlette, SQLite, vanilla ES modules, no build step) on
`http://127.0.0.1:8620`. It holds curricula as graphs of **blocks**, lets the learner solve each block's LeetCode
problems in a workspace (run locally, run and submit on LeetCode with their own account), colours every block by
how they are doing, and when an attempt fails, **traces** the failure back to the earlier blocks it most plausibly
comes from. An "Ask AI" panel answers questions with a compact view of the map as context.

Two tracks exist: `sql` (LeetCode Database problems, MySQL) and `dsa` (LeetCode Algorithms, Python 3).

### Vocabulary

| Word | Meaning |
|---|---|
| track | one curriculum: `sql`, `dsa` |
| block | one rectangle: a concept that works on its own. Has propositions and a problem set. Id `sql:S3.2` (global) / `S3.2` (code, local to its track) |
| proposition (prop) | one claim inside a block. `axiom`/`definition` are accepted as they are; `derived` follows from premises in one step; `trap` is a tempting wrong belief stated as its correction |
| chain | the premises that jointly imply a proposition. Arrows run premise → conclusion |
| edge | block-level link `src → dst`: `src` is used by `dst`. `needs` (stuck without it), `helps` (easier with it), `relates` (cross-link, no order) |
| level | depth of a block: 0 with no `needs` into it, else 1 + the deepest prerequisite. Level 0 is drawn at the bottom; reasoning runs upward |
| primary block | the block at the crux of a problem's solution; exactly one per labelled problem |
| requires | other blocks a problem's solution also uses |
| tier | `learn` (first contact, plain cue), `practice` (varied or combined cue), `cold` (held back as an unseen test) |
| symptom | a failure signature from a fixed per-track vocabulary (`track.symptoms`), e.g. `fanout`. Blocks list the symptoms that point at them; the judge emits them from a failed run |
| mastery state | `unseen` (gray), `weak` (red), `shaky` (amber), `solid` (green) |
| trace | for one failed attempt: ranked suspect blocks with the path from the failed block down to each |

## 2. Files and owners

```
blocks/schema.sql        the database (fixed; read it)
blocks/config.py         paths, port (fixed)
blocks/db.py             connect(), rows(), one(), jload(), jdump(), meta_get/set (fixed)
blocks/curriculum.py     validate(doc) -> [errors], load(con, doc), load_file, levels()   (works; owner: template)
blocks/importer.py       upsert_question(), import_lc_cache()                             (works; owner: importer)
blocks/web.py            the Starlette app; mounts every blocks/api/*.py `routes` list    (fixed)
blocks/__main__.py       CLI: serve | init | load | validate | sync                        (fixed; commands dispatch into owners' modules)

blocks/engine.py         facade: record_attempt, graph, block_detail, get_trace, confirm_trace   owner: engine
blocks/mastery.py        mastery from evidence                                                   owner: engine
blocks/relation.py       personalized PageRank relatedness                                       owner: engine
blocks/trace.py          suspects for a failed attempt                                           owner: engine
blocks/api/graph.py      /api/tracks, /api/graph, /api/block, /api/trace                         owner: engine

blocks/leetcode.py       LeetCode client (login from the lc app's sources, fetch, run, submit)   owner: judge
blocks/sqlrun.py         run MySQL-dialect queries locally on example cases                      owner: judge
blocks/pyrun.py          run Python solutions locally on example / bank cases                    owner: judge
blocks/judge.py          run(), submit(), symptoms from a failure                                owner: judge
blocks/files.py          the workspace files (workspace/<track>/<num>. <title>.<ext>)            owner: judge
blocks/api/problems.py   /api/problem, /api/code, /api/run, /api/submit, /api/attempt            owner: judge

blocks/ai.py             provider adapter (Claude Code CLI, Codex CLI, Anthropic / OpenAI API)   owner: ai
blocks/context.py        pack(): the compact map context                                         owner: ai
blocks/api/chat.py       /api/chat, /api/ai/status, /api/trace/{id}/explain                      owner: ai

blocks/static/           index.html, app.css, js/*.js                                            owner: frontend
template/                TEMPLATE.md, curriculum.schema.json, prompts/, workflow                 owner: template
curricula/<track>/curriculum.json                                                                owner: content
tests/test_<area>.py     each owner tests their own area
```

Rules for every owner:

- `~/Projects/lc`, `~/.cache/lc2`, `~/.cache/lc`, `~/.config/lc` and `~/Projects/learn` are **read-only**. Never
  write, move or delete anything there.
- Never print, log, store in the repo or put in the database a LeetCode cookie, session or CSRF token. Read them
  at run time, keep them in memory.
- LeetCode's content (statements, test cases) lives only in `data/` (git-ignored). Nothing under `curricula/`,
  `template/`, `docs/` or `tests/` may contain a problem statement; refer to problems by slug.
- Requests to leetcode.com are the user's own, with their own login, one at a time: no parallel fetching, at
  least 1.5 s between calls in any loop, stop on HTTP 403/429.
- Library calls come from the installed package, not from memory: read the code or docs in `.venv` first.
- A function that takes `con` never opens its own connection and never commits unless this contract says so.
- Time is `time.time()` seconds. `day` is the local date `YYYY-MM-DD`.
- Errors a user can cause return JSON `{"error": "<sentence>"}` with a 4xx status. No silent fallbacks.

## 3. Python interfaces

```python
# blocks/engine.py  (owner: engine)
def record_attempt(con, *, slug: str, origin: str, verdict: str, code: str = "", minutes: float = 0,
                   symptoms: list[str] | None = None, detail: dict | None = None, lc_id: str = "",
                   ts: float | None = None, counts: bool | None = None) -> dict:
    """Insert the attempt, write its evidence rows, recompute the mastery of every block touched, and, when the
    verdict is not 'accepted', build and store a trace. Commits. Returns
    {"attempt_id": int, "trace_id": int | None, "block_id": str | None,
     "mastery": [{"block_id", "state", "p", "was": <state before>}]}   # only blocks whose row changed
    origin: run_local | run_leetcode | submit | manual | legacy.  verdict: accepted | wrong | error | tle | mle | unknown.
    counts=None means the default: submit / manual / legacy count; a run counts only when it fails."""

def graph(con, track: str) -> dict            # the /api/graph payload
def block_detail(con, block_id: str) -> dict  # the /api/block/{id} payload
def get_trace(con, trace_id: int) -> dict     # the /api/trace/{id} payload
def confirm_trace(con, trace_id: int, block_id: str) -> dict   # move the failure's evidence onto block_id; commits
def rebuild(con, track: str | None = None) -> dict  # recompute relation + mastery from scratch (after a curriculum load)

# blocks/judge.py  (owner: judge)
def run(con, slug: str, code: str, where: str = "local") -> dict     # the /api/run payload; calls engine.record_attempt
def submit(con, slug: str, code: str) -> dict                         # the /api/submit payload; calls engine.record_attempt

# blocks/context.py  (owner: ai)
def pack(con, track: str, *, block_id: str | None = None, slug: str | None = None,
         trace_id: int | None = None, budget_tokens: int = 2500) -> str
    """The map as compact text for a model: one line per block (code|short|level|state p|needs codes), the focus
    block and its closest relations expanded to propositions, the trace if given, the last few attempts."""

# blocks/ai.py  (owner: ai)
def status() -> dict                                   # {"provider", "model", "available": bool, "why": str}
def stream(system: str, messages: list[dict]) -> Iterator[str]   # text deltas; raises AIUnavailable
def explain_trace(con, trace_id: int) -> dict          # fills trace.ai and returns it; commits
```

`engine.record_attempt` is the only writer of `attempt`, `evidence`, `mastery` and `trace` (besides
`confirm_trace`, `rebuild` and the importer's legacy rows, which go through `record_attempt` with `origin='legacy'`).

## 4. HTTP API

All JSON. Field names as written. Global block ids (`sql:S3.2`) everywhere on the wire.

### Graph (owner: engine)

`GET /api/tracks` →
```json
[{"id":"sql","name":"SQL","goal":"…","blocks":68,"problems":323,"labelled":179,
  "states":{"solid":3,"shaky":5,"weak":2,"unseen":58}}]
```

`GET /api/graph?track=sql` →
```json
{"track":{"id":"sql","name":"SQL","goal":"…","symptoms":{"fanout":"…"}},
 "chapters":[{"id":"1","name":"Selecting, filtering, NULL","pos":0}],
 "blocks":[{"id":"sql:S3.2","code":"S3.2","chapter":"3","name":"…","short":"Keep every entity","kind":"derived",
            "level":2,"effort":3,"weight":0.41,"state":"shaky","p":0.62,"n_pass":2,"n_fail":1,"last_ts":1795000000.0,
            "n_problems":10,"n_solved":3,"n_failed":1}],
 "edges":[{"src":"sql:S3.1","dst":"sql:S3.2","kind":"needs","weight":1.0,"why":"…"}],
 "open_traces":[{"id":12,"attempt_id":40,"origin":"sql:S6.1","slug":"…","ts":1795000000.0,"top":"sql:S3.2"}]}
```
`n_problems` counts the block's primary problems; `n_solved` those whose latest counted attempt is accepted;
`n_failed` those whose latest counted attempt is not. `open_traces`: traces without `confirmed`, newest first, at most 10.

`GET /api/props?track=sql` → every proposition of the track and the premise links between them (for the
proposition-level graph): `{"props":[{"id":"sql:S3.2/p1","block_id":"sql:S3.2","kind":"definition","text":"…","pos":0}],
"chains":[{"premise":"sql:S3.1/p5","conclusion":"sql:S3.2/p2"}]}`. 404 for an unknown track.

`GET /api/block/{id}` →
```json
{"id":"sql:S3.2","code":"S3.2","track":"sql","chapter":"3","chapter_name":"…","name":"…","short":"…","kind":"derived",
 "definition":"…","motivation":"…","cues":["…"],"symptoms":["fanout"],"level":2,"effort":3,"weight":0.41,
 "mastery":{"state":"shaky","p":0.62,"n_pass":2,"n_fail":1,"last_ts":1795000000.0},
 "props":[{"id":"sql:S3.2/p1","kind":"axiom","text":"…","example":"","why":"","from":["sql:S3.1/p2"]}],
 "needs":[{"id":"sql:S3.1","code":"S3.1","short":"…","name":"…","kind":"needs","why":"…","state":"solid"}],
 "unlocks":[{"id":"sql:S6.1","code":"S6.1","short":"…","name":"…","kind":"needs","why":"…","state":"unseen"}],
 "related":[{"id":"sql:S1.2","code":"S1.2","short":"…","score":0.21,"state":"solid"}],
 "problems":[{"slug":"combine-two-tables","num":175,"title":"Combine Two Tables","diff":"E","premium":0,
              "role":"primary","tier":"learn","cue":"","trap":"","status":"accepted","last_ts":1795000000.0,"have":true}],
 "evidence":[{"attempt_id":40,"ts":1795000000.0,"slug":"…","signal":-0.4,"reason":"suspect"}]}
```
`needs` lists incoming `needs` and `helps` edges; `unlocks` outgoing ones; `related` the top 6 of `relation`
that are not already in `needs`/`unlocks`. Problem `status`: `unseen | accepted | failed` from the latest counted
attempt. `have`: the problem's statement is in the database. `evidence`: the newest 12 rows.

`GET /api/trace/{id}` →
```json
{"id":12,"created":1795000000.0,"origin":"sql:S6.1","confirmed":"",
 "attempt":{"id":40,"slug":"students-and-examinations","title":"…","num":1280,"verdict":"wrong","origin":"run_local",
            "symptoms":["missing_rows"],"ts":1795000000.0},
 "suspects":[{"block_id":"sql:S3.2","code":"S3.2","short":"…","name":"…","state":"shaky","score":0.44,
              "relation":0.31,"weakness":0.38,"symptom":1.0,"why":"…","path":["sql:S6.1","sql:S3.2"]}],
 "ai":null}
```
`ai` is `null` or `{"block_id":"sql:S3.2","prop_id":"sql:S3.2/p3","summary":"…","next_step":"…","model":"…"}`.
`path` is a chain of blocks from the origin down to the suspect along `needs`/`helps` edges (origin first; a
suspect that is the origin has `path: [origin]`).

`POST /api/trace/{id}/confirm` `{"block_id":"sql:S3.2"}` → the trace payload, plus `"mastery":[…]` as in `record_attempt`.

### Problems and judging (owner: judge)

`GET /api/problem/{slug}` →
```json
{"slug":"…","num":1280,"title":"…","diff":"E","premium":0,"track":"sql","lang":"mysql","url":"https://leetcode.com/problems/…/",
 "content":"<p>…</p>","code":"select …","path":"workspace/sql/1280. Students and Examinations.sql",
 "examples":[{"id":17,"input":{…},"expected":{…}}],
 "blocks":{"primary":{"id":"sql:S6.1","code":"S6.1","short":"…","name":"…","tier":"learn","cue":"…","trap":"…"},
           "requires":[{"id":"sql:S3.2","code":"S3.2","short":"…","name":"…"}]},
 "attempts":[{"id":40,"ts":1795000000.0,"origin":"submit","verdict":"accepted","trace_id":null}],
 "login":{"ok":true,"user":"…","why":""}}
```
`blocks.primary` is `null` for an unlabelled problem. `code` is the workspace file's solution region, or the
LeetCode snippet for the track's language when there is no file yet. For SQL an example's `input` is
`{"headers":{table:[cols]},"rows":{table:[[…]]}}` and `expected` `{"headers":[cols],"values":[[…]]}` or `null`;
for DSA `input` is a list of argument strings and `expected` a string or `null`.
A slug not in the database is fetched from LeetCode once (the user's login), stored, then served; 404 if LeetCode has none.

`PUT /api/code/{slug}` `{"code":"…","lang":"postgresql"}` → `{"ok":true,"path":"workspace/sql/…","lang":"postgresql","code":"…"}` (writes the workspace file; `lang` optional, SQL only: switching the dialect of a file that holds only the untouched snippet swaps in the other dialect's snippet, returned as `code`).

`POST /api/run` `{"slug":"…","code":"…","where":"local"|"leetcode","lang":"postgresql"|"mysql"}` (`lang` optional; the response carries `"lang"` too) →
```json
{"verdict":"wrong","where":"local",
 "cases":[{"id":17,"pass":false,"input":{…},"got":{"headers":[…],"values":[[…]]},"expected":{…},"error":""}],
 "symptoms":["missing_rows"],"message":"1 of 2 examples failed",
 "attempt_id":41,"trace_id":13,"mastery":[{"block_id":"sql:S6.1","state":"weak","p":0.31,"was":"shaky"}]}
```
An accepted run does not count toward mastery (`counts=0`) and returns `"trace_id": null`. `error` holds the
database or interpreter message for a case that could not run.

`POST /api/submit` `{"slug":"…","code":"…"}` →
```json
{"verdict":"accepted","message":"Accepted","lc_id":"1234567","runtime":"312 ms","memory":"0 MB",
 "passed":14,"total":14,"failed_case":null,
 "symptoms":[],"attempt_id":42,"trace_id":null,"mastery":[…]}
```
On a wrong answer `failed_case` is `{"input":…,"got":…,"expected":…}` when LeetCode shows it; it is also stored as a
`testcase` of kind `failed`. A missing or expired login returns 401 `{"error":"…what to do…"}`.

`POST /api/attempt` `{"slug":"…","verdict":"accepted"|"wrong","minutes":12,"note":"…"}` → `{attempt_id, trace_id, mastery}`
(a manual log, `origin='manual'`).

### AI (owner: ai)

`GET /api/ai/status` → `{"provider":"claude-cli","model":"…","available":true,"why":""}`

`POST /api/chat` `{"thread":"t1","message":"…","track":"sql","block_id":"sql:S3.2"|null,"slug":null,"trace_id":null}`
→ `text/event-stream`: `event: delta` / `data: {"text":"…"}` repeated, then `event: done` /
`data: {"id":77,"tokens_in":812,"tokens_out":240}`; on failure `event: error` / `data: {"error":"…"}`.
Both messages are stored in `chat`.

`GET /api/chat/{thread}` → `[{"id":76,"ts":…,"role":"user","content":"…","focus":{…}}, …]`

`POST /api/trace/{id}/explain` → the trace payload with `ai` filled.

### Pages (owner: frontend)

`GET /` → `blocks/static/index.html`, a single page. Client-side routes by hash:
`#/sql` (the map of a track), `#/sql/b/S3.2` (map with a block open), `#/p/<slug>` (the workspace for a problem),
`#/sql/t/12` (map with trace 12 lit), `#/sql/roadmap` and `#/sql/roadmap/m2` (the roadmap to the next goal or to
m2, section 10), `#/sql/path` and `#/sql/path/m2` (the same path drawn on the map). Static files are served under `/static/`.

## 5. Design decisions already made

- **Mastery** is a pure function of a block's `evidence` rows (signal, age). It is recomputed, never incremented.
- **Relation** is personalized PageRank on the block graph, walking *down* from a block toward what it uses
  (`needs` 1.0, `helps` 0.4, `relates` 0.25, each scaled by measured `evidence` where there is any), computed once
  per curriculum load into `relation`. No model, no tokens.
- **Trace** ranks suspects by relation to the failed block × how weak or unproven the suspect is × whether the
  failure's symptoms point at it. It costs no tokens. The AI step is optional and gets only the failed code, the
  failure summary and the top suspects' propositions.
- **AI context** is never the whole database: one line per block for the track, propositions only for the focus
  block and its nearest relations.
- A local run is fast feedback on the statement's examples; only LeetCode's verdict (`submit`) proves a solution.

## 6. Symptom vocabularies

The judge emits these tags from a failed run; curriculum blocks list the tags that point at them; the trace
matches the two. Tags marked *label-only* cannot be detected mechanically: blocks and problem labels may use them,
the judge never emits them.

### sql

| Tag | The learner sees |
|---|---|
| `missing_rows` | fewer rows than expected (entities with no match, or zero-count groups, dropped) |
| `extra_rows` | more distinct rows than expected (a filter is too loose or missing) |
| `duplicate_rows` | a correct row repeated (fan-out, or a missing DISTINCT / GROUP BY) |
| `inflated_aggregate` | right rows, but a count or sum is larger than expected (a join multiplied rows before aggregating) |
| `wrong_values` | right rows and shape, a value differs for another reason |
| `null_vs_value` | NULL where a value (often 0) is expected, or the reverse |
| `rounding` | values differ only in decimals or precision (ROUND, integer division) |
| `wrong_order` | the right rows in the wrong order, on a problem that fixes the order |
| `wrong_columns` | column names, count or order differ from the expected header |
| `empty_result` | no rows where rows (or one NULL row) are expected |
| `syntax_error` | the query did not parse |
| `runtime_error` | it parsed but failed: unknown column or function, invalid use of an aggregate or window |
| `time_limit` | too slow |
| `tie_handling` | *label-only*: differs only in how ties are kept or ranked |
| `date_boundary` | *label-only*: off by one at a date or range boundary |

### dsa

| Tag | The learner sees |
|---|---|
| `wrong_answer` | a wrong result on some case |
| `edge_empty` | wrong or crashing on an empty, single-element or minimal input |
| `time_limit` | too slow: the complexity is too high |
| `memory_limit` | too much memory |
| `runtime_error` | an exception: index, key, recursion depth, type |
| `syntax_error` | it did not parse |
| `index_error` | an IndexError (a list or string indexed outside its bounds) |
| `key_error` | a KeyError (a dict read with a key it does not hold) |
| `recursion_depth` | a RecursionError (recursion deeper than Python allows) |
| `wrong_on_large` | the small cases pass and every failing case has a larger input |
| `off_by_one` | *label-only*: a boundary is one off |
| `overflow_or_precision` | *label-only*: integer or floating-point limits |
| `duplicates_mishandled` | *label-only*: equal values are double-counted or lost |
| `visited_state_missing` | *label-only*: a search revisits states it should have marked |
| `greedy_counterexample` | *label-only*: a locally best choice that is not globally best |

## 7. Working alongside other builders

Several builders work in this checkout at the same time, each on their own files (§2).
- Touch only the files you own. Do not run `git` commands that change state (commit, checkout, stash, reset).
- `data/blocks.db` is the shared, already-populated database (323 SQL and 3,705 DSA problems with statements and
  example inputs; the `sql` curriculum with 68 blocks, 248 edges, 179 labelled problems; the `dsa` curriculum with
  149 blocks). Read it freely; **never write activity into it** while building. For manual testing copy it
  (`cp data/blocks.db data/dev-<area>.db`) and set `BLOCKS_DB=data/dev-<area>.db`. Tests use a temporary database.
- Do not start anything on port 8620. Use the port in your brief.
- Run things with `uv run …` from the repository root. Add a dependency only if you must, and say so in your report.

## 8. Milestones (added 2026-11-27)

A track has an ordered list of milestones; every block belongs to exactly one: the earliest milestone at which
it is needed. Both tracks use the same four:

| id | name | Reached means |
|---|---|---|
| `m1` | Fundamentals | the base everything else stands on; Easy problems fall out |
| `m2` | Screening | you pass an online assessment or a phone screen: the patterns asked most often |
| `m3` | Fair chance | a fair chance in an onsite loop at a strong company: almost every common Medium |
| `m4` | Confident | confident at FAANG / Anthropic level: the hard and rare patterns too, proven on unseen problems |

Curriculum file: top-level `"milestones": [{"id": "m1", "name": "Fundamentals", "description": "…", "bar": "what
you can do when it is reached, concretely"}]` in order, and each block has `"milestone": "m2"`. Rules the
validator enforces: every block names an existing milestone when the file has milestones; a block's `needs`
are all in the same or an earlier milestone. A file without `milestones` stays valid (blocks then have none).

Database: `milestone(track, id, name, description, bar, pos)` and `block.milestone TEXT NOT NULL DEFAULT ''`.

API: `/api/graph` adds `"milestones": [{"id","name","description","bar","pos","blocks": 14,"solid": 3,"shaky": 5,
"weak": 1,"unseen": 5,"share": 0.31,"reached": false}]` (`share`: the summed `weight` of its blocks as a
fraction of the track's total; `reached`: every block of this and every earlier milestone is solid) and each
block object gets `"milestone": "m2"`. `/api/tracks` adds `"milestone": {"reached": "m1" | null, "next": "m2" | null}`.
`/api/block/{id}` adds `"milestone": {"id","name"}`.

## 9. SQL dialect: PostgreSQL (changed 2026-11-27)

The `sql` track is PostgreSQL. `track.lang` is `postgresql`; LeetCode Run and Submit send `lang: "postgresql"`;
a new workspace file starts from LeetCode's PostgreSQL snippet. 316 of the 323 Database problems offer PostgreSQL
on LeetCode; the 7 that do not (534, 1076, 1543, 2082, 2253, 2494, 2893) stay MySQL: a problem's dialect is
`postgresql` when its snippets include it, else `mysql`.
- A workspace SQL file records its dialect in its header: `-- @lc lang=postgresql`. A file with no such line is
  `mysql` (the files imported from the lc app). `/api/problem` returns `"lang"` (the file's dialect, or the
  problem's default when there is no file) and `"langs": ["postgresql", "mysql"]` (what LeetCode offers);
  `/api/run`, `/api/submit` and `/api/code` accept an optional `"lang"` and write it to the file header.
- Local runs of PostgreSQL code execute on a real PostgreSQL: a private cluster owned by the app under
  `data/pg` (binaries from `config.PG_BIN`, default `/opt/homebrew/opt/postgresql@18/bin`; port `config.PG_PORT`,
  default 5442; started on first use; never the machine's own server on 5432, never `~/Projects/learn`'s). Each
  run gets a fresh schema that is dropped afterwards, a statement timeout, and no access to anything else.
  Tables are created from the problem's `meta.database_schema` (MySQL type names mapped to PostgreSQL types).
  MySQL code keeps running through `sqlrun.py` (the SQLite translation).

## 10. Roadmaps (added 2026-11-27)

A roadmap is the recommended path through a track to a goal (a milestone): one stage per milestone up to the goal;
inside a stage the blocks in learning order, from the most fundamental up (by depth, then chapter by chapter, then
the curriculum's own order inside a chapter; a block always comes after everything it needs); per block its learn
problems and its most-asked practice problems; per stage a blind checkpoint of cold problems listed without their
blocks. Built by `blocks/roadmap.py` (`roadmap(con, track, goal=None, personal=True)`, `to_markdown(con, track)`);
generic Markdown in `docs/roadmaps/<track>.md` (`uv run python -m blocks roadmap <track> --md`).

`GET /api/roadmap?track=sql&goal=m2&personal=1` (`goal` optional: default the next milestone not reached, or the
last; `personal=0` leaves out every personal field) →
```json
{"track": {"id": "sql", "name": "SQL", "goal": "…", "lang": "postgresql"},
 "goal": "m2",
 "goals": [{"id": "m1", "name": "Fundamentals", "bar": "…", "reached": false}],
 "personal": true,
 "stages": [{"milestone": {"id": "m1", "name": "Fundamentals", "description": "…", "bar": "…", "pos": 0, "reached": false},
             "blocks": [{"step": 1, "id": "sql:S1.1", "code": "S1.1", "short": "Row filter", "name": "…",
                         "chapter": "1", "chapter_name": "…", "level": 0, "effort": 1, "weight": 0.93,
                         "what": "the definition's first sentence", "needs": ["S1.0"],
                         "problems": {"learn": [{"slug": "…", "num": 1757, "title": "…", "diff": "E", "premium": 0,
                                                 "asks": 0.0123, "status": "accepted"}],
                                      "practice": [], "total": 8, "cold_held_back": 3},
                         "minutes": 55, "state": "shaky", "p": 0.61, "open": true}],
             "checkpoint": [{"slug": "…", "num": 1241, "title": "…", "diff": "E", "premium": 0, "asks": 0.0, "status": "unseen"}],
             "minutes": 700, "solid": 3, "total": 10}],
 "next": {"block_id": "sql:S1.1", "code": "S1.1", "short": "Row filter", "step": 1, "slug": "…", "why": "…"},
 "totals": {"blocks": 34, "problems": 118, "minutes": 3060, "solid": 6}}
```
`status` is `accepted | failed | unseen` (latest counted attempt). Each recommended problem has `pool`: `learn`,
`practice`, or `unseen` (practice topped up from the block's most-asked unseen problems when it has fewer than three
practice problems; at least two unseen problems always stay held back, and the checkpoint draws only from those).
A block is `done` when it is solid or every problem recommended for it is solved; `next` is the first block on the
path not done (`next.slug` its first unsolved recommended problem, `next.pool` that problem's pool); `review` lists
the codes of weak blocks before `next`; `totals.done` counts done blocks. `state`, `p`, `open`, `done`, `status`,
`reached`, `solid`, `review` and `next` are personal fields. `minutes` are rough estimates (Easy 15, Medium 30, Hard 45, plus 10 minutes
of reading per block). 404 for an unknown track or goal; 400 without a track.

Problem rows now carry `asks` (share of six-month interview asks, from the lc app) and `planned` (in the owner's lc
plan): `importer.import_asks` fills them; `blocks history` and `blocks init` run it.
