# Contract

The single source of truth for every shape that crosses a module boundary. If you are building one part, build
against this file and `blocks/schema.sql`, not against another part's code. Do not rename anything here. If the
contract is wrong or missing something you need, say so in your final report and work around it inside the files
you own; do not edit another owner's files.

## 1. What this is

`blocks` is a local app (Python 3.12+, Starlette, SQLite, vanilla ES modules, no build step) on
`http://127.0.0.1:8620`. It holds curricula as graphs of **blocks**, lets the learner solve each block's LeetCode
problems in a workspace (run locally, run and submit on LeetCode with their own account), grades every sitting,
colours every block and every proposition by how the learner stands on it, shows how far each proposition has
climbed (§13), recommends the path to a goal (§10), and when an attempt fails, **traces** the failure back to the
earlier blocks it most plausibly comes from. An "Ask AI" panel answers questions with a compact view of the map as
context.

Two tracks exist: `sql` (LeetCode Database problems, PostgreSQL by default and MySQL where LeetCode offers it, §9)
and `dsa` (LeetCode Algorithms, Python 3).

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
| link | a problem's propositions: the claims its solution has to apply on purpose and the traps it springs (`problems[].props`, table `problem_prop`, §11) |
| sitting | a solve together with the counted failures on the same problem in the `grades.SITTING_S` (3 h) before it, since the problem's previous solve: one evidence event. A failure no solve follows is an event of its own (§12) |
| grade | how a sitting ended: `clean`, `self_fixed`, `hint`, `fail` (blocks/grades.py, §12). `clean` and `self_fixed` are independent solves |
| miss, help | what was missing from a solve that is not clean (`idea`, `code`, `boundary`, `misread`, `time`); what was used before an attempt (`''`, `hint`, `solution`) |
| standing (mastery state) | `unseen` (gray), `weak` (red), `shaky` (amber), `solid` (green): of a block from its evidence rows, of a proposition from its record (§12, §13) |
| rung | how far a proposition has climbed, 0 to 5: Unseen, Met, Guided, Solo, Firm, Mastered. Never taken back (§13) |
| flag | a current concern on a proposition at Solo or above: `slipped`, `due` (§13) |
| done, open | a block is done when it is solid or the problems the path lists for it were last solved on your own; open when it is not done and every block it `needs` is done (§14). Not the same word as standing |
| trace | for one failed attempt: ranked suspect blocks with the path from the failed block down to each |

## 2. Files and owners

```
blocks/schema.sql        the database (fixed; read it)
blocks/config.py         paths, port (fixed)
blocks/db.py             connect(), rows(), one(), jload(), jdump(), meta_get/set (fixed)
blocks/curriculum.py     validate(doc) -> [errors], lint, load(con, doc), load_file, levels()   (works; owner: template)
blocks/importer.py       upsert_question(), import_lc_cache(), refresh_offers(), ...      (works; owner: importer)
blocks/web.py            the Starlette app; mounts the `routes` of api/graph, problems, chat, climb, grades, search   (fixed)
blocks/__main__.py       CLI: serve | init | load | validate | sync | history | testbank | recredit | regrade |
                         roadmap | refresh | link                                         (commands dispatch into owners' modules)

blocks/engine.py         facade: record_attempt, set_grade, recredit, regrade, graph, block_detail, get_trace,
                         confirm_trace                                                           owner: grades / engine
blocks/grades.py         the grade vocabulary and rules: derive, from_legacy, credit, check, catalog   owner: grades
blocks/mastery.py        the standing from evidence rows (estimate, compute, recompute, rebuild)  owner: engine
blocks/relation.py       personalized PageRank relatedness                                       owner: engine
blocks/trace.py          suspects for a failed attempt                                           owner: engine
blocks/climb.py          the climb of propositions, blocks, milestones; the journey (reads only) owner: climb
blocks/roadmap.py        the path to a goal; `_done` and `done_blocks` (the one rule for done)   owner: path
blocks/linker.py         `blocks link`: asks the AI which propositions each problem turns on     owner: integrator
blocks/api/graph.py      /api/tracks, /api/graph, /api/props, /api/block, /api/trace, /api/roadmap   owner: integrator
blocks/api/grades.py     /api/grades, /api/attempt/{id}/grade                                    owner: grades
blocks/api/climb.py      /api/climb, /api/journey                                                owner: climb
blocks/api/search.py     /api/search                                                             owner: search

blocks/leetcode.py       LeetCode client (login from the lc app's sources, fetch, run, submit)   owner: judge
blocks/sqlrun.py         run MySQL-dialect queries locally on example cases (SQLite translation) owner: judge
blocks/pgrun.py          run PostgreSQL queries locally on the app's own PostgreSQL (§9)         owner: judge
blocks/pyrun.py          run Python solutions locally on example / bank cases                    owner: judge
blocks/judge.py          run(), submit(), log(), next_problem(), symptoms from a failure         owner: judge
blocks/files.py          the workspace files (workspace/<track>/<num>. <title>.<ext>), their lang and help lines   owner: judge
blocks/api/problems.py   /api/problem, /api/code, /api/run, /api/submit, /api/attempt            owner: judge

blocks/ai.py             provider adapter (Claude Code CLI, Codex CLI, Anthropic / OpenAI API)   owner: ai
blocks/context.py        pack(): the compact map context                                         owner: ai
blocks/api/chat.py       /api/chat, /api/ai, /api/ai/test, /api/ai/status, /api/trace/{id}/explain   owner: ai

blocks/static/           index.html, app.css (design tokens), one .css per area, js/*.js         owner: frontend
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
# blocks/engine.py  (owner: grades / engine)
def record_attempt(con, *, slug: str, origin: str, verdict: str, code: str = "", minutes: float = 0,
                   symptoms: list[str] | None = None, detail: dict | None = None, lc_id: str = "",
                   ts: float | None = None, counts: bool | None = None, grade: str = "", miss: str = "",
                   help: str = "") -> dict:
    """Insert the attempt, grade it, write its evidence rows (the per-attempt rule, §12), recompute the mastery of
    every block touched, and, when its grade is `fail`, build and store a trace. Commits. Returns
    {"attempt_id": int, "trace_id": int | None, "block_id": str | None, "grade": str,
     "mastery": [{"block_id", "state", "p", "was": <state before>}]}   # only blocks whose row changed
    origin: run_local | run_leetcode | submit | manual | legacy.  verdict: accepted | wrong | error | tle | mle | unknown.
    counts=None means the default: submit / manual / legacy count; a run counts only when it fails.
    Every counted attempt is graded on its row: `grade` when given (graded = 1), else for origin 'legacy' the grade
    its `detail` records (graded = 1), else grades.derive (graded = 0). An attempt that does not count keeps grade ''.
    ValueError for an unknown origin, verdict, grade, miss or help; NotFound for an unknown problem."""

def set_grade(con, attempt_id: int, grade: str, miss: str = "") -> dict
    """The learner says how a sitting went: stores grade, miss, graded = 1, re-derives the evidence of every counted
    attempt on that problem in time order (traces kept), recomputes the blocks touched. Commits. Returns
    {"attempt": {"id", "slug", "track", "ts", "origin", "verdict", "block_id", "grade", "miss", "help", "graded"},
     "mastery": [...]}. NotFound for an unknown attempt; ValueError for a bad grade or miss, a miss on a clean
    solve, or an attempt that does not count (a passing run)."""
def recredit(con, track: str | None = None) -> dict   # replay every attempt, oldest first, against the current
                                                      # curriculum; keeps graded = 1 grades and confirmed blocks; commits
def regrade(con, track: str | None = None) -> dict    # grade every counted attempt that has none, then recredit; commits
def graph(con, track: str) -> dict            # the /api/graph payload (api/graph.py adds done / open, §14)
def props_graph(con, track: str) -> dict      # the /api/props payload
def block_detail(con, block_id: str) -> dict  # the /api/block/{id} payload (api/graph.py adds the climb, §13)
def get_trace(con, trace_id: int) -> dict     # the /api/trace/{id} payload
def confirm_trace(con, trace_id: int, block_id: str) -> dict   # move the failure's blame onto block_id; commits
def rebuild(con, track: str | None = None) -> dict  # recompute relation + mastery from scratch (after a curriculum load)

# blocks/mastery.py  (owner: engine)
def estimate(evidence: list[tuple[float, str, float]], now: float) -> dict   # (signal, reason, ts) rows ->
                                                      # {"state", "p", "n_pass", "n_fail", "last_ts"}; pure (§12)
def compute(con, block_id: str, now: float | None = None) -> dict           # estimate over a block's rows; reads only

# blocks/climb.py  (owner: climb; reads only, §13)
def track_view(con, track: str, now: float | None = None) -> dict   # the /api/climb payload
def block_view(con, block_id: str, now: float | None = None) -> dict  # what /api/block/{id} gains
def journey(con, track: str, now: float | None = None) -> dict      # the /api/journey payload

# blocks/roadmap.py  (owner: path; reads only)
def roadmap(con, track: str, goal: str | None = None, personal: bool = True) -> dict   # the /api/roadmap payload
def done_blocks(con, track: str) -> dict[str, bool]   # {block id: done}, by `_done` (§14)
def to_markdown(con, track: str) -> str               # docs/roadmaps/<track>.md

# blocks/judge.py  (owner: judge)
def run(con, slug: str, code: str, where: str = "local", lang: str | None = None, help: str | None = None) -> dict
    # the /api/run payload; calls engine.record_attempt
def submit(con, slug: str, code: str, lang: str | None = None, help: str | None = None) -> dict
    # the /api/submit payload; calls engine.record_attempt
def log(con, slug: str, verdict: str | None = None, minutes: float = 0, note: str = "", grade: str = "",
        miss: str = "", help: str | None = None) -> dict   # the /api/attempt payload (origin 'manual')
def next_problem(con, problem: dict) -> dict | None   # the one next problem once `problem` is solved

# blocks/linker.py  (owner: integrator; §11)
def link(track: str, *, only: list[str] | None = None, workers: int = 6, provider: str = "claude-cli",
         model: str = "sonnet", redo: bool = False, dry_run: bool = False, write: bool = True) -> dict

# blocks/context.py  (owner: ai)
def pack(con, track: str, *, block_id: str | None = None, slug: str | None = None,
         trace_id: int | None = None, prop_id: str | None = None, budget_tokens: int = 2500,
         now: float | None = None) -> str
    """The map as compact text for a model: a header (goal, counts and how many blocks are done, the climb's
    propositions by rung, one line per milestone by done blocks, the open edge by done), one line per block (code short | level and milestone | state p | needs codes), the
    focus block and its closest relations expanded to propositions (the focus block's with their rungs and its next
    step), the proposition in focus (IN FOCUS: its rung, what the next rung asks, its next step, its last solves),
    the trace if given, the last few attempts with their grades. `prop_id` must be in the block in focus and decides
    the focus block when `block_id` is not given. ValueError for anything that does not exist."""

# blocks/ai.py  (owner: ai)
def status() -> dict                                   # {"provider", "model", "available": bool, "why": str}
def stream(system: str, messages: list[dict]) -> Iterator[str]   # text deltas; raises AIUnavailable
def explain_trace(con, trace_id: int) -> dict          # fills trace.ai and returns it; commits
```

`engine.record_attempt`, `set_grade`, `confirm_trace`, `rebuild`, `recredit` and `regrade` are the only writers of
`attempt`, `evidence`, `mastery`, `trace` and `relation` (the importer's legacy rows go through `record_attempt` with
`origin='legacy'`). The rule for one attempt lives in one place, `engine._apply`, which all of them call.
`mastery.rebuild` also runs when the app starts (`web.refresh_mastery`), so a change of the rules in mastery.py
reaches the stored rows without a command.

## 4. HTTP API

All JSON. Field names as written. Global block ids (`sql:S3.2`) everywhere on the wire.

### Graph (owner: engine; api/graph.py: integrator)

`GET /api/tracks` →
```json
[{"id":"sql","name":"SQL","goal":"…","blocks":62,"problems":323,"labelled":323,
  "states":{"solid":9,"shaky":9,"weak":0,"unseen":44},"milestone":{"reached":null,"next":"m1"}}]
```
`states` counts blocks by standing; `milestone` is reached and next by the rule for done (§14).

`GET /api/graph?track=sql` →
```json
{"track":{"id":"sql","name":"SQL","goal":"…","symptoms":{"fanout":"…"}},
 "chapters":[{"id":"1","name":"Selecting, filtering, NULL","pos":0}],
 "blocks":[{"id":"sql:S3.2","code":"S3.2","chapter":"3","name":"…","short":"Keep every entity","kind":"derived",
            "milestone":"m2","level":2,"effort":3,"weight":0.41,"state":"shaky","p":0.62,"n_pass":2,"n_fail":1,
            "last_ts":1795000000.0,"n_problems":10,"n_solved":3,"n_failed":1,"done":false,"open":true}],
 "edges":[{"src":"sql:S3.1","dst":"sql:S3.2","kind":"needs","weight":1.0,"why":"…"}],
 "open_traces":[{"id":12,"attempt_id":40,"origin":"sql:S6.1","slug":"…","ts":1795000000.0,"top":"sql:S3.2"}]}
```
`n_problems` counts the block's primary problems; `n_solved` those whose latest counted attempt is accepted;
`n_failed` those whose latest counted attempt is not (both by verdict, not by grade). `done` and `open` are added by
api/graph.py from `roadmap.done_blocks` (§14). `open_traces`: unconfirmed traces of failures recorded in this app
(not imported), graded as failures, that are the latest attempt on their problem; newest first, at most 10.

`GET /api/props?track=sql` → every proposition of the track and the premise links between them (for the
proposition-level graph): `{"props":[{"id":"sql:S3.2/p1","block_id":"sql:S3.2","kind":"definition","text":"…","pos":0,
"n_problems":4,"n_solved":1}], "chains":[{"premise":"sql:S3.1/p5","conclusion":"sql:S3.2/p2"}]}`. `n_problems` counts
the problems linked to the proposition (§11), `n_solved` those of them whose latest counted attempt is accepted.
404 for an unknown track.

`GET /api/block/{id}` →
```json
{"id":"sql:S3.2","code":"S3.2","track":"sql","chapter":"3","chapter_name":"…","name":"…","short":"…","kind":"derived",
 "definition":"…","motivation":"…","cues":["…"],"symptoms":["fanout"],"level":2,"effort":3,"weight":0.41,
 "mastery":{"state":"shaky","p":0.62,"n_pass":2,"n_fail":1,"last_ts":1795000000.0},
 "milestone":{"id":"m2","name":"Screening"},
 "props":[{"id":"sql:S3.2/p1","kind":"axiom","text":"…","example":"","why":"","from":["sql:S3.1/p2"],"climb":{…}}],
 "needs":[{"id":"sql:S3.1","code":"S3.1","short":"…","name":"…","kind":"needs","why":"…","state":"solid"}],
 "unlocks":[{"id":"sql:S6.1","code":"S6.1","short":"…","name":"…","kind":"needs","why":"…","state":"unseen"}],
 "related":[{"id":"sql:S1.2","code":"S1.2","short":"…","score":0.21,"state":"solid"}],
 "problems":[{"slug":"combine-two-tables","num":175,"title":"Combine Two Tables","diff":"E","premium":0,
              "role":"primary","tier":"learn","cue":"","trap":"","status":"accepted","last_ts":1795000000.0,"have":true,
              "props":["sql:S3.2/p1"],"home":"S3.2","grade":"clean","solved_ts":1795000000.0}],
 "evidence":[{"attempt_id":40,"ts":1795000000.0,"slug":"…","signal":-0.4,"reason":"suspect","grade":"fail"}],
 "climb":{…}}
```
`needs` lists incoming `needs` and `helps` edges; `unlocks` outgoing ones; `related` the top 6 of `relation`
that are not already in `needs`/`unlocks`. `problems` holds the block's primary problems and the problems of other
blocks that require it (`role`). Problem `status`: `unseen | accepted | failed` from the verdict of the latest counted
attempt; `grade` the grade of that attempt (`''` when none); `solved_ts` the ts of its latest clean, self-fixed or
hinted solve (0 when none); `props` the ids of this block's propositions it turns on, most decisive first (§11);
`home` the code of its primary block. `have`: the problem's statement is in the database. `evidence`: the newest 12
rows, each with the grade of its attempt. `climb` (on the block and on each proposition) is §13's `block_view`,
merged in by api/graph.py; it is `null` when the climb could not be built (the block is still served).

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
Any block may be confirmed, a suspect or not: the failure's whole blame (−1.0) moves onto it. A failure whose evidence
a later solve of its sitting dropped has no blame to move; only the confirmed block is stored, so `recredit` gives the
same evidence.

### Problems and judging (owner: judge)

`GET /api/problem/{slug}` →
```json
{"slug":"…","num":1280,"title":"…","diff":"E","premium":0,"track":"sql","lang":"postgresql",
 "langs":["postgresql","mysql"],"local_langs":["postgresql","mysql"],"url":"https://leetcode.com/problems/…/",
 "content":"<p>…</p>","code":"select …","path":"workspace/sql/1280. Students and Examinations.sql",
 "examples":[{"id":17,"input":{…},"expected":{…}}],
 "blocks":{"primary":{"id":"sql:S6.1","code":"S6.1","short":"…","name":"…","tier":"learn","cue":"…","trap":"…"},
           "requires":[{"id":"sql:S3.2","code":"S3.2","short":"…","name":"…"}]},
 "attempts":[{"id":40,"ts":1795000000.0,"origin":"submit","verdict":"accepted","counts":true,"grade":"clean",
              "miss":"","graded":false,"help":"","trace_id":null}],
 "login":{"ok":true,"user":"…","why":""},
 "help":"",
 "turns_on":[{"id":"sql:S6.1/p3","block_id":"sql:S6.1","code":"S6.1","short":"…","label":"p3","kind":"derived",
              "text":"…","href":"#/sql/b/S6.1/p3"}],
 "next":{"slug":"…","num":1407,"title":"…","diff":"E","block":"S6.1","why":"…"}}
```
`blocks.primary` is `null` for an unlabelled problem. `code` is the workspace file's solution region, or the
LeetCode snippet for the file's language when there is no file yet. For SQL an example's `input` is
`{"headers":{table:[cols]},"rows":{table:[[…]]}}` and `expected` `{"headers":[cols],"values":[[…]]}` or `null`;
for DSA `input` is a list of argument strings and `expected` a string or `null`. `attempts`: the newest 30, each with
whether it counts and its grade. `help`: what the current sitting has used so far, from the file's header
(`-- @lc help=hint`; `''` for none). `turns_on`: the propositions the problem turns on (§11), most decisive first, for
the hint ladder; `href` opens the block with that proposition in focus. `next`: the next problem
(`judge.next_problem`) when the latest counted attempt was accepted, else `null`.
A slug not in the database is fetched from LeetCode once (the user's login), stored, then served; 404 if LeetCode has none.

`PUT /api/code/{slug}` `{"code":"…","lang":"postgresql","help":"hint"}` → `{"ok":true,"path":"workspace/sql/…","lang":"postgresql","code":"…","help":"hint"}`
(writes the workspace file; `lang` optional, SQL only: switching the dialect of a file that holds only the untouched
snippet swaps in the other dialect's snippet, returned as `code`; `help` optional: `''`, `hint` or `solution`,
recorded in the file's header for the sitting, `''` removes the line).

`POST /api/run` `{"slug":"…","code":"…","where":"local"|"leetcode","lang":"postgresql"|"mysql","help":""}` (`lang`
and `help` optional; without `help` the file's is used) →
```json
{"verdict":"wrong","where":"local","lang":"postgresql",
 "cases":[{"id":17,"pass":false,"input":{…},"got":{"headers":[…],"values":[[…]]},"expected":{…},"error":""}],
 "symptoms":["missing_rows"],"message":"1 of 2 examples failed",
 "attempt_id":41,"trace_id":13,"mastery":[{"block_id":"sql:S6.1","state":"weak","p":0.31,"was":"shaky"}],
 "grade":"fail","miss":"","graded":false,"counts":true,"help":"","next":null}
```
An accepted run does not count toward mastery (`counts=0`, grade `''`) and returns `"trace_id": null`. `error` holds
the database or interpreter message for a case that could not run. A verdict of `unknown` (nothing could be judged
here) records no attempt.

`POST /api/submit` `{"slug":"…","code":"…","lang":"…","help":""}` →
```json
{"verdict":"accepted","message":"Accepted","lc_id":"1234567","runtime":"312 ms","memory":"0 MB",
 "passed":14,"total":14,"failed_case":null,
 "symptoms":[],"attempt_id":42,"trace_id":null,"mastery":[…],
 "grade":"clean","miss":"","graded":false,"counts":true,"help":"","next":{…}}
```
On a wrong answer `failed_case` is `{"input":…,"got":…,"expected":…}` when LeetCode shows it; it is also stored as a
`testcase` of kind `failed`. A missing or expired login returns 401 `{"error":"…what to do…"}`.

`POST /api/attempt` `{"slug":"…","verdict":"accepted"|"wrong","grade":"self_fixed","miss":"boundary","help":"",
"minutes":12,"note":"…"}` → `{attempt_id, trace_id, mastery, grade, miss, graded, counts, help, next}` (a manual log,
`origin='manual'`; `judge.log`). `verdict` or `grade` is required; a grade alone decides the verdict (`fail`: wrong,
the others: accepted); `miss` needs a grade.

What run, submit and attempt add to their answer (`judge._record`): the stored `grade`, `miss`, `graded` and `counts`
of the attempt; `help`, what the file now records (an accepted attempt that counts ends the sitting and clears the
line); `next`, after such an accept, the one next problem: an unsolved learn or practice problem of the problem's own
primary block first, else the path's next step (§10), else `null`.

### Grades (owner: grades; §12)

`GET /api/grades` → `{"grades":[{"id":"clean","label":"Clean","explain":"…","credit":1.0}, …],
"misses":[{"id":"idea","label":"The idea","explain":"…"}, …]}` from blocks/grades.py, so the screens never repeat
the words.

`POST /api/attempt/{id}/grade` `{"grade":"self_fixed","miss":"boundary"}` (`miss` optional) → 200 `engine.set_grade`'s
result; 400 `{"error": sentence}` for a body that is not JSON, an unknown grade or miss, a miss on a clean solve, or an
attempt that does not count; 404 for an unknown attempt.

### Climb, journey, search

`GET /api/climb?track=`, `GET /api/journey?track=`: §13. `GET /api/search?track=&q=`: §15. Each answers 400
without a track and 404 for an unknown one.

### AI (owner: ai)

`GET /api/ai/status` → `{"provider":"claude-cli","model":"sonnet","effort":"","available":true,"why":""}`: the
selection chat and pinpoint use (the stored choice, else `BLOCKS_AI` / `BLOCKS_AI_MODEL`, else the default).
`effort` `""` means the model's own default.

`GET /api/ai` → the model picker's data, built without a network call:
`{"status": {…as /api/ai/status}, "selected": {"provider","model","effort","source": "choice"|"env"|"default"},
"providers": [{"name":"claude-cli","label":"Claude","account":"Your Claude subscription, through the Claude Code CLI",
"available":true,"why":"","note":"","default_model":"sonnet","efforts":["low","medium","high","xhigh","max"],
"models":[{"id":"sonnet","name":"Sonnet","note":"The latest Sonnet model","efforts":[…],"default_effort":"",
"resolved":"claude-sonnet-5-5","custom":false}, …]}, …]}`. Providers: `claude-cli` (aliases fable, opus, sonnet,
haiku; `resolved` is the id the alias answered as last time, `""` until it has run), `codex-cli` (the models Codex
lists in its own cache, `note` says why when that list is missing), `anthropic` / `openai` only while their key is
set. `custom` rows are ids the owner typed (the last 5 per provider) or set by `BLOCKS_AI_MODEL`.

`PUT /api/ai` `{"provider":"codex-cli","model":"gpt-6-luna","effort":"low"}` (`model` / `effort` `""` or left out:
the default) stores the choice; `{"reset":true}` forgets it. Both answer like `GET /api/ai`; a refused choice is
400 `{"error":"<a sentence>"}`. A model id is 1 to 100 of `A-Z a-z 0-9 . _ : / [ ] -`, not starting with `-`.

`POST /api/ai/test` → `{"ok":true,"model":"claude-haiku-5-5","ms":3330,"error":""}`: one short line through the
current selection, at most 60 seconds; `model` is the id that answered.

`POST /api/chat` `{"thread":"t1","message":"…","track":"sql","block_id":"sql:S3.2"|null,"slug":null,"trace_id":null,
"prop_id":"sql:S3.2/p4"|null}` → `text/event-stream`: `event: delta` / `data: {"text":"…"}` repeated, then
`event: done` / `data: {"id":77,"tokens_in":812,"tokens_out":240,"model":"claude-sonnet-5-5"}`; on failure
`event: error` / `data: {"error":"…"}` (a CLI's usage-limit or login message, with what to do). Both messages are
stored in `chat`, with the focus. `prop_id` (the proposition in focus) must be in `block_id` when that is given, and
decides the focus block when it is not; a focus that does not exist is a 400.

`GET /api/chat/{thread}` → `[{"id":76,"ts":…,"role":"user","content":"…","focus":{…}}, …]`

`POST /api/trace/{id}/explain` → the trace payload with `ai` filled.

### Pages (owner: frontend)

`GET /` → `blocks/static/index.html`, a single page. Client-side routes by hash:
`#/sql/roadmap` and `#/sql/roadmap/m2` (the Path page: the path to the next goal or to m2, §10; the app opens here:
`#/` and an unknown track go to it), `#/sql` (the map of a track), `#/sql/b/S3.2` (map with a block open in the side
panel), `#/sql/b/S3.2/p7` (the same with proposition p7 in focus), `#/sql/journey` (the Journey page, §13),
`#/p/<slug>` (the workspace for a problem), `#/sql/t/12` (map with trace 12 lit), `#/sql/path` and `#/sql/path/m2`
(the path drawn on the map: "Show on map" on the Path page). Static files are served under `/static/`.
The top bar holds the track switch, Path, Map, Journey, a Continue button (the path's next problem, or its block
when it has none), the search box and the AI status.

## 5. Design decisions already made

- **Mastery** (the standing) is a pure function of a block's `evidence` rows (signal, reason, and their order in
  time; not their age). It is recomputed, never incremented. Time alone changes no standing; time acts only through
  the climb's `due` (§12, §13; the reasoning is in docs/MASTERY.md and data/work/calibration.md).
- **One sitting is one evidence event**, and what it proves depends on its grade (§12).
- **A failure is blamed on the problem's own blocks**: its primary block and the blocks it requires, in proportion
  to how little each is known. Never on a block it merely leans on (§12).
- **Relation** is personalized PageRank on the block graph, walking *down* from a block toward what it uses
  (`needs` 1.0, `helps` 0.4, `relates` 0.25, each scaled by measured `evidence` where there is any), computed once
  per curriculum load into `relation`. No model, no tokens.
- **Trace** ranks suspects by relation to the failed block × how weak or unproven the suspect is × whether the
  failure's symptoms point at it. It costs no tokens. It is what the learner sees and can confirm; it does not decide
  the evidence (the blame rule does, until the learner confirms a block). The AI step is optional and gets only the
  failed code, the failure summary and the top suspects' propositions.
- **The climb** says what has been shown on each proposition and is never taken back; the standing says how it
  stands now. They are two words and stay apart (§13). So are standing and **done** (§14).
- **Cold problems are unseen tests**: the path never lists them under a block nor offers one as its next step, and
  the side panel does not name the proposition an untried cold problem turns on.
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
  example inputs; the `sql` curriculum with 62 blocks, 450 propositions, 224 edges, 323 labelled problems and 1,079
  problem-to-proposition links; the `dsa` curriculum with 152 blocks, 1,048 propositions, 420 edges, 3,187 labelled
  problems and 5,717 links). Read it freely (`sqlite3` URI `file:data/blocks.db?mode=ro`); **never write activity
  into it** while building. For manual testing copy it (`cp data/blocks.db data/dev-<area>.db`) and set
  `BLOCKS_DB=data/dev-<area>.db`. Tests use a temporary database.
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
"weak": 1,"unseen": 5,"share": 0.31,"done": 6,"reached": false}]` (`share`: the summed `weight` of its blocks as a
fraction of the track's total; `done`: how many of its blocks are done; `reached`: every block of this and every
earlier milestone is done, §14; changed 2026-11-28, it was "solid") and each block object gets
`"milestone": "m2"`. `/api/tracks` adds `"milestone": {"reached": "m1" | null, "next": "m2" | null}`, by the same rule.
`/api/block/{id}` adds `"milestone": {"id","name"}`. (`engine.milestones` alone still computes `reached` as "every
block solid"; api/graph.py overwrites it with the rule for done, and the AI context uses done too. The roadmap's
`goals[].reached` and default goal still use the solid rule: HANDOFF §14, known limits.)

## 9. SQL dialect: PostgreSQL (changed 2026-11-27)

The `sql` track is PostgreSQL. `track.lang` is `postgresql`; LeetCode Run and Submit send `lang: "postgresql"`;
a new workspace file starts from LeetCode's PostgreSQL snippet. 316 of the 323 Database problems offer PostgreSQL
on LeetCode; the 7 that do not (534, 1076, 1543, 2082, 2253, 2494, 2893; checked again with LeetCode on 2026-11-28)
are written in PostgreSQL here all the same (changed 2026-11-28): every SQL problem's default dialect is
`postgresql`, and PostgreSQL code always runs locally. What LeetCode accepts and what runs here are two lists:
- `files.langs` / `"langs"`: what LeetCode accepts (its Run and Submit), from the problem's snippets:
  `["postgresql", "mysql"]`, or `["mysql"]` for the 7. `files.local_langs` / `"local_langs"`: what can be written
  and run here, `langs` plus `postgresql`: `["postgresql", "mysql"]` for every SQL problem, `["python3"]` for DSA.
- A dialect in `local_langs` but not in `langs` runs locally only. `/api/run` with `"where": "leetcode"` and
  `/api/submit` refuse it with 400 and a sentence ("LeetCode has no PostgreSQL judge for this problem, so PostgreSQL
  code runs here only; switch to MySQL to run it on LeetCode or submit it."), before writing the file or reaching
  LeetCode. The workspace shows the PostgreSQL | MySQL switch for these problems too; while PostgreSQL is chosen,
  Run on LeetCode and Submit are disabled and that sentence stands under the title; "Log it myself" works in either.
  Its new file starts from `-- Write your PostgreSQL query statement below` (LeetCode's own first line).
- A workspace SQL file records its dialect in its header: `-- @lc lang=postgresql`. A file with no such line is
  `mysql` (the files imported from the lc app). `/api/problem` returns `"lang"` (the file's dialect, or the
  problem's default when there is no file), `"langs"` and `"local_langs"`; `/api/run`, `/api/submit` and
  `/api/code` accept an optional `"lang"` (one of `local_langs`, else 400) and write it to the file header.
- `importer.refresh_offers(con, track="sql", slugs=None, limit=0, dry_run=False)` asks LeetCode again (login,
  read-only, one question at a time, 1.5 s apart, stops at the first 403 / 429) what it offers for the problems
  stored without the track's language, or for `slugs`, and stores new `snippets` and `meta` (statement and examples
  untouched). A problem that gains PostgreSQL on LeetCode then has it in `langs`.
- Local runs of PostgreSQL code execute on a real PostgreSQL: a private cluster owned by the app under
  `data/pg` (binaries from `config.PG_BIN`, default `/opt/homebrew/opt/postgresql@18/bin`; port `config.PG_PORT`,
  default 5442; started on first use; never the machine's own server on 5432, never `~/Projects/learn`'s). Each
  run gets a fresh schema that is dropped afterwards, a statement timeout, and no access to anything else.
  Tables are created from the problem's `meta.database_schema` (MySQL type names mapped to PostgreSQL types),
  with LeetCode's PostgreSQL DDL types where it has some, and the example's headers and values. Names are folded to
  lower case, except the columns of a table the schema does not declare (only 2253, whose store columns change
  from one test case to the next and are data the answer reports: they keep their case, e.g. `LC_Store`).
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
                                                 "asks": 0.0123, "pool": "learn", "status": "accepted", "grade": "clean"}],
                                      "practice": [], "total": 8, "cold_held_back": 3},
                         "minutes": 55, "state": "shaky", "p": 0.61, "state_why": "Shaky: …", "done": false,
                         "open": true}],
             "checkpoint": [{"slug": "…", "num": 1241, "title": "…", "diff": "E", "premium": 0, "asks": 0.0,
                             "status": "unseen", "grade": ""}],
             "minutes": 700, "minutes_left": 520, "solid": 3, "total": 10}],
 "next": {"block_id": "sql:S1.1", "code": "S1.1", "short": "Row filter", "step": 1, "slug": "…", "pool": "learn",
          "why": "…", "num": 1757, "title": "…", "diff": "E", "premium": 0, "status": "unseen", "grade": ""},
 "review": ["S1.0"],
 "totals": {"blocks": 34, "problems": 118, "minutes": 3060, "solid": 6, "done": 8, "minutes_left": 2400}}
```
`status` is `accepted | failed | unseen` (the verdict of the latest counted attempt) and `grade` that attempt's grade
(`''` when none). A problem is solved when that grade is `clean`, `self_fixed` or `hint`, or, for an attempt not graded
yet, when it was accepted (an accept graded `fail` does not solve it). Each block recommends up to 2 learn and 3
practice problems, the most asked first (`pool`: `learn` or `practice`). Cold problems are never listed under a block
and never offered as the next step: they are only counted (`cold_held_back`), and the checkpoint draws from them, at
most one per block and five per stage, listed without their blocks.
`state_why` is one plain sentence on why a block that has evidence is not solid (`''` for unseen and solid blocks).
`done` and `open` follow §14. `next` is where you are: the first block on the path that is not done and has a
problem to do (else the first not done), and the problem to do there (`roadmap._next_in`: its recommended problems
not solved yet, then its other learn and practice problems not solved, then one solved only with a hint, then the
one solved longest ago, to solve again on your own), with its number, title and difficulty, and `why` (one
sentence). `review` lists the codes of weak blocks before `next` (at most 8). `minutes_left` (per stage and in
`totals`) is the rough time of what is not done: the reading and the unsolved recommended problems of every block
not done, and the unsolved checkpoint problems. `state`, `p`, `state_why`, `open`, `done`, `status`, `grade`,
`reached`, `solid`, `minutes_left`, `review` and `next` are personal fields. `minutes` are rough estimates (Easy 15,
Medium 30, Hard 45, plus 10 minutes of reading per block). A milestone's `reached` here, and the default goal, still
follow `engine.milestones` (every block solid), not §14. 404 for an unknown track or goal; 400 without a track.

Problem rows now carry `asks` (share of six-month interview asks, from the lc app) and `planned` (in the owner's lc
plan): `importer.import_asks` fills them; `blocks history` and `blocks init` run it.

## 11. Problems linked to propositions (added 2026-11-28)

A problem label names blocks; a link names the propositions inside them that the problem turns on: the claims its
solution has to apply on purpose and the traps it springs. With links, every proposition leads to problems, and the
climb (§13) has a record per proposition.

Curriculum file: `problems[].props`, a list of proposition ids, most decisive first: at most 3 of the primary block's,
then at most 2 for each block in `requires`, in the order of `requires` (template/curriculum.schema.json; optional).
Validator: every id exists and sits in the problem's primary block or in a block it requires. Linter, only once the
file has any links: `trap-unsprung` (a trap proposition no problem turns on), `problem-unlinked` (a problem that turns
on no proposition, while its primary block has propositions).

Database: `problem_prop(slug, prop_id → prop(id) ON DELETE CASCADE, pos)`, primary key (slug, prop_id); `pos` is the
place in the problem's list. `curriculum.load` writes the rows (a load replaces the track's propositions, and the old
links go with them) and returns `"links"`. Readers: `/api/props` (`n_problems`, `n_solved`), `/api/block/{id}`
(`problems[].props`), `/api/problem/{slug}` (`turns_on`), blocks/climb.py, blocks/context.py.

Producer: `uv run python -m blocks link <track>` (blocks/linker.py). Block by block, in slices of at most 40
problems, it sends the model the block's name, definition and propositions and, for each problem that uses the block
(primary or requires), its slug, role, difficulty, title, cue and trap (the opening of its statement, up to 480
characters, only when it has neither cue nor trap), and asks for `{"<slug>": ["p3", "p7"]}`. Answers are checked
(only labels of the block, no repeats, cut to 3 or 2; a question that leaves out more than a fifth of its problems is
asked again, up to 3 times) and kept in `data/work/links/<track>/<block>.<part>.json` under the hash of the question,
so a second run asks only what changed. The result is validated and written into
`curricula/<track>/curriculum.json`; then `blocks load <track>` puts it in the app. Options: `--dry-run` (print the
questions and their size; asks nothing), `--block S2.1` (repeatable; the other blocks keep their links), `--jobs 6`,
`--provider claude-cli`, `--model sonnet`, `--redo` (ignore the cache), `--no-write`.

State on 2026-11-28: sql 1,079 links; all 323 problems linked; 337 of 450 propositions and 80 of 103 traps have a
problem. dsa 5,717 links; 3,103 of 3,187 problems linked; 949 of 1,048 propositions and 239 of 254 traps have a
problem. Lint: sql 23 `trap-unsprung` (and the 11 older `learn-reaches-out`); dsa 15 `trap-unsprung`, 84
`problem-unlinked`.

## 12. Grades and evidence (added 2026-11-28)

**Grades** (blocks/grades.py; columns `attempt.grade`, `miss`, `help`, `graded`). One sitting on one problem ends in
one grade:

| grade | label | meaning | credit |
|---|---|---|---|
| `clean` | Clean | from scratch, right the first time, no help | 1.0 |
| `self_fixed` | Self-fixed | from scratch and without help; a wrong submission first, found and fixed by the learner | 0.8 |
| `hint` | With a hint | right after reading a hint (the app's cue or trap, a proposition, LeetCode's hints, the AI) | 0.4 |
| `fail` | Not solved | wrong at the end, given up, or written again from a solution | 0 |

`clean` and `self_fixed` are independent solves; `hint` is assisted; `fail` proves nothing. A grade that is not clean
may carry a `miss`: `idea`, `code`, `boundary`, `misread`, `time`. `help` is what was used before an attempt: `''`,
`hint`, `solution`; the workspace records it in the file's header (`-- @lc help=hint`, `# @lc help=hint` in Python)
when a hint is opened, and the server clears it after an accepted attempt that counts. `graded` is 1 when the learner
set the grade or it came with an imported record, 0 when derived. The words are the owner's earlier app's (lc.db
`attempts.result`): 1,021 of the 1,025 imported attempts carry them in `detail` as `{"result", "miss", "mode"}`
(`grades.from_legacy`).

Derivation when the learner has not graded (`grades.derive(verdict, help, wrong_before)`): a failed attempt, or an
accept after `solution`, is `fail`; an accept after `hint` is `hint`; an accept with wrong SUBMISSIONS (submit,
manual, legacy) before it in the same sitting is `self_fixed`; otherwise `clean`. A failed local run is the learner
testing their code: it never makes a solve `self_fixed`.

**Evidence: the per-attempt rule** (`engine._apply`, used by record_attempt, set_grade, recredit and regrade). An
attempt that does not count writes nothing and keeps grade `''`. For a counted attempt:
- The grade: kept when `graded` = 1; else for origin `legacy` the one in `detail` (graded = 1); else derived
  (graded = 0). A problem with no primary block is graded and writes no evidence and no trace.
- Solved (`clean`, `self_fixed`, `hint`), whatever the verdict: first the evidence of the failures of its sitting is
  dropped (the attempt and trace rows stay), so one sitting is one event; then the primary block gets `PRIMARY_PASS`
  1.0, each required block `REQUIRED_PASS` 0.5 (or, when the problem requires none, each direct `needs` of the
  primary block `IMPLIED_PASS` 0.25), every signal times `grades.credit(grade)`. Reasons: `primary_pass` (the proof
  `solid` needs), `hinted_pass` on the primary block of a hinted solve (not proof), `required_pass`, `implied_pass`.
  A second solve of the same problem within `SITTING_S` of an earlier one is a `repeat`: it keeps its grade and
  credits nothing of its own.
- `fail`, whatever the verdict: a failure. Earlier failures on the problem within `FAILURE_WINDOW` (30 min) lose
  their evidence (they count once); a trace is built; `FAILURE` −1.0 goes on the confirmed block when there is one,
  else it is shared among the problem's own blocks (`engine._blame`): its primary block and the blocks it requires,
  each in proportion to 1 − p as the block stood just before the attempt (0.5 for a block without evidence); a
  problem that requires nothing puts all of it on its primary block. Reason `suspect`, or `confirmed`.

`engine.set_grade` stores the learner's grade (graded = 1) and replays that problem's attempts with this rule.
`engine.recredit` replays every attempt of a track (after a curriculum load) and never overwrites a grade with
graded = 1. `engine.regrade` grades every counted attempt that has none, then recredits; `blocks load`, `blocks init`
and `blocks regrade [track]` run it.

**The standing** (blocks/mastery.py, `estimate`). Over a block's evidence rows, newest first, each row weighs
|signal| × `DECAY` ** (the summed |signal| of the rows newer than it), `DECAY` = 0.8; rows with the same ts do not age
each other. With P the summed weight of the positive rows and N of the negative ones, p = (1 + P) / (2 + P + N): 0.5
with no evidence. `solid`: p ≥ `SOLID_P` 0.70 and at least `PROOF_COUNT` 2 rows with reason `primary_pass`; `weak`:
p < `WEAK_P` 0.45; else `shaky`; `unseen`: no rows. Time alone changes nothing (changed 2026-11-28: it was a 30-day
half-life and one proof). Why: docs/MASTERY.md and data/work/calibration.md section 6.

## 13. The climb (added 2026-11-28)

A read model (blocks/climb.py; no tables of its own), computed from the counted attempts with their grade and from
`problem_prop`. Every word the screens show about it (rung names and tests, flag words, the `why` of a step) comes
from climb.py through the payloads.

**The record** of a proposition: the solves of the problems that turn on it, oldest first, one per sitting (failures a
later accept fixed within its sitting are part of that accept; failures within 30 min of each other count once; a
second accept within 3 h of the problem's previous solve is the same sitting). A problem is *plain* for a
proposition when its primary block is the proposition's block and its tier is `learn`.

**Rungs** (never taken back):

| id | key | name | earned by |
|---|---|---|---|
| 0 | `unseen` | Unseen | no solve in its record |
| 1 | `met` | Met | solves, but none on your own or with a hint |
| 2 | `guided` | Guided | the best grade so far is `hint` |
| 3 | `solo` | Solo | at least one independent solve |
| 4 | `firm` | Firm | Solo, and *kept* or *carried* |
| 5 | `mastered` | Mastered | kept and carried |

*Kept*: a spaced solve exists, an independent solve at least `RETAIN_GAP_DAYS` (7) after the solve before it in the
record (the same problem counts). *Carried*: independent solves of at least 2 different problems, at least one of them
not plain. `top`, the highest rung its problems allow: 0 with no problem, 5 when it has two or more problems and one
is not plain, else 4.

**Standing of a proposition**: `mastery.estimate` (§12) over one row per solve in its record: a pass gives
+ credit(grade), times 1.0 when the proposition is in the problem's primary block and `OTHER_BLOCK` 0.5 otherwise
(reason `primary_pass` for an independent solve, else `hinted_pass`); a fail gives −1.0 split equally among the
propositions the problem turns on, or among those of the block its trace was confirmed on, or all of it to the
proposition the trace's AI answer named when that proposition's block was the one confirmed. So a proposition needs
two independent solves to be `solid`.

**Flags** (current concerns; they never move the rung): `slipped`, rung ≥ 3 and a fail or a hint in the record not
cleared yet (an independent solve clears it, unless it is a redo of the slipped problem less than `SLIP_GAP_DAYS` (1)
after it); `due`, rung ≥ 3 and now is past `due_at` = the newest independent solve + `REVIEW_FIRST_DAYS` (14) doubled
for each spaced solve in the record, at most `REVIEW_MAX_DAYS` (180).

**Next step** of a proposition (`next`: `{"slug", "why", "rung" (the rung it aims at), "fresh"}` or null;
`wait_until`: ts or 0). Candidates are the problems that turn on it; `fresh` = never attempted. Slipped: the slipped
problem again (or another problem when the redo is too soon). Rung ≤ 2: a problem without an independent solve,
fresh first, plain first, tier learn, practice, cold, own block first, least recently tried; target Solo. Rung 3:
a different problem with a less plain cue when `top` is 5 (target Firm), else wait `RETAIN_GAP_DAYS` after the
newest solve and solve one again. Rung 4: whichever of carried or kept is missing. Rung 5, or at its top: only when
`due`, the least recently solved candidate.

**Blocks, milestones, track**: testable propositions are those with at least one problem. A block: `dist` = how many of
its testable propositions stand at each rung `[n0, …, n5]`; `testable`; `rung` = the highest rung that at least half
of them have reached; `floor` = the lowest; `next` = a slipped proposition's step first, then the step of the lowest
rung (then by position), with `prop` added; when none has a step, the block's own first unsolved primary problem
(`prop` and `rung` null). Milestones and the track: summed `dist` and `testable`.

Payloads:
- `GET /api/climb?track=sql` → `{"track", "rungs": [{"id", "key", "name", "test"}] (6), "flags": [{"id", "name",
  "explain"}] (slipped, due, climb), "props": {"<prop id>": {"rung", "top", "state", "p", "kept", "carried", "flags",
  "n_problems", "n_solo", "next", "wait_until", "due_at"}}, "blocks": {"<block id>": {"dist", "testable", "rung",
  "floor", "next"}}, "milestones": {"<id>": {"dist", "testable"}}, "totals": {"dist", "testable"}}`.
- `/api/block/{id}` gains `climb` (the block's entry) and each proposition gains `climb`: its entry plus `"ladder":
  [{"rung", "key", "name", "test", "reached", "by": {"slug", "num", "title", "ts", "grade"} | null}]` (rungs 1 to 5;
  `by` is the solve that earned it; rung 4 also has `"how": "kept" | "carried" | null`) and `"solves": [{"slug",
  "num", "title", "ts", "grade", "miss", "home", "tier", "role"}]` (its record, newest first, at most 12).
- `GET /api/journey?track=sql` → `{"track", "flags", "counts": {grade: n} (every solve of the track), "weeks":
  [{"week": "2026-W47", "start", "clean", "self_fixed", "hint", "fail"}] (the last 12 local weeks, the current one
  last), "recent": [{"attempt_id", "slug", "num", "title", "diff", "ts", "grade", "miss", "graded", "block",
  "minutes"}] (the newest 40 solves), "again": [{"slug", "num", "title", "diff", "block", "prop", "label", "why",
  "flag": "slipped" | "due" | "climb", "since_days"}] (at most 25, one row per problem: up to 10 slipped, then up to 8
  due, then the next steps of propositions already started, rungs 1 to 4), "climb": {"totals", "milestones": [{"id",
  "name", "dist", "testable"}]}}`.

The climb's candidates include cold problems (tier order learn, practice, cold), so a step or an `again` row can name
an untried cold problem: HANDOFF §14, known limits.

## 14. Done (added 2026-11-28)

"Done" is decided in one place, `roadmap._done`: a block is done when it is solid, or when every problem the path
recommends for it (its learn and practice problems, §10) was last solved on your own (clean or self-fixed; an accept
not graded yet counts). The second half lets the path move on from a block whose own work is finished while its
standing is held down by failures on harder problems that were blamed on it. `roadmap.done_blocks(con, track)` gives
`{block id: done}` for every block of the track (the roadmap to the last goal).

Users of the rule: the path (`done`, `open`, `next`, `totals.done`); `/api/graph` (api/graph.py `_with_done`): each
block's `done`, and `open` = not done and every block it `needs` is done; each milestone's `done` (how many of its
blocks are) and `reached` (every block of it and of every earlier milestone is done); `/api/tracks` `milestone`. The
map's open ring, the side panel's "Open" note and the milestone strip read these fields. Standing (unseen, weak, shaky,
solid) stays a separate word: a done block can be shaky, and the legend says so.

## 15. Search (added 2026-11-28)

`GET /api/search?track=sql&q=1407` (blocks/api/search.py) →
`{"q": "1407", "blocks": [{"id", "code", "name", "short", "state"}], "problems": [{"slug", "num", "title", "diff",
"premium", "status", "block"}], "props": [{"id", "block", "label", "kind", "text"}]}`: at most 8 of each, best first.
400 without a track, 404 for an unknown track; a query under 2 characters (trimmed) answers three empty lists.
Searched: blocks by code, short label and name; the track's problems (those with a primary block in it; one not
fetched yet by the title made from its slug) by number, title and slug; propositions by text. Case, accents,
typographic quotes and dashes are ignored. Rank 0: the query is a problem's number (`1407`, `#1407`), a block's code,
or a whole title, name or text; 1: it starts a code or number, or every query word starts a word of the item; 2:
every word appears somewhere. Within a rank, code or number matches first in code order, then items whose title,
name or text starts with the query, then the rest. One in-memory index per database file and track, rebuilt when
the track's `loaded_at` or the problem table's row count or highest rowid changes; states and statuses are read per
request. The top bar's box (js/search.js, `/` focuses it) matches blocks from the graph as you type and the rest
from this endpoint; a block opens in the side panel, a problem in the workspace, a proposition as its block with it
in focus.
