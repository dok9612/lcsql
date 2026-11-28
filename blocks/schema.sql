-- blocks: one SQLite database (data/blocks.db). Three layers:
--   1. curriculum  (track, chapter, milestone, block, prop, chain, edge)   loaded from curricula/<track>/curriculum.json
--   2. problems    (problem, testcase, block_problem, problem_prop)   LeetCode's content, fetched with your own account, local only
--   3. activity    (attempt, evidence, mastery, trace, relation, chat)   what you did and what it implies
-- Conventions: ids are text and track-prefixed ('sql:S3.2'); JSON columns hold JSON text; ts is Unix seconds (REAL).

CREATE TABLE IF NOT EXISTS meta (
    key   TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

-- ───────────────────────── 1. curriculum ─────────────────────────

CREATE TABLE IF NOT EXISTS track (
    id        TEXT PRIMARY KEY,            -- 'sql', 'dsa'
    name      TEXT NOT NULL,
    goal      TEXT NOT NULL DEFAULT '',    -- the goal understanding the curriculum was compiled for
    lang      TEXT NOT NULL DEFAULT '',    -- default submit language: 'mysql', 'python3'
    symptoms  TEXT NOT NULL DEFAULT '{}',  -- JSON {tag: description}: the track's failure-signature vocabulary
    version   INTEGER NOT NULL DEFAULT 1,
    loaded_at REAL NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS chapter (
    track TEXT NOT NULL REFERENCES track(id) ON DELETE CASCADE,
    id    TEXT NOT NULL,                   -- '3'
    name  TEXT NOT NULL,
    pos   INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (track, id)
);

-- The stages of a track on the way to its goal, in order. Every block belongs to exactly one: the earliest
-- milestone at which it is needed. A track loaded from a file without milestones has no rows here.
CREATE TABLE IF NOT EXISTS milestone (
    track       TEXT NOT NULL REFERENCES track(id) ON DELETE CASCADE,
    id          TEXT NOT NULL,             -- 'm1'
    name        TEXT NOT NULL,             -- 'Fundamentals'
    description TEXT NOT NULL DEFAULT '',
    bar         TEXT NOT NULL DEFAULT '',  -- what the learner can do when it is reached, concretely
    pos         INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (track, id)
);

-- A block is one rectangle on the map: a concept that works on its own and is wired to others.
CREATE TABLE IF NOT EXISTS block (
    id         TEXT PRIMARY KEY,           -- '<track>:<code>', e.g. 'sql:S3.2'
    track      TEXT NOT NULL REFERENCES track(id) ON DELETE CASCADE,
    code       TEXT NOT NULL,              -- 'S3.2'
    chapter    TEXT NOT NULL DEFAULT '',
    name       TEXT NOT NULL,
    short      TEXT NOT NULL DEFAULT '',   -- <= 20 characters, the label on the rectangle
    kind       TEXT NOT NULL DEFAULT 'derived',  -- foundation | derived
    definition TEXT NOT NULL DEFAULT '',
    motivation TEXT NOT NULL DEFAULT '',   -- the problem that sends you down this road
    cues       TEXT NOT NULL DEFAULT '[]', -- JSON [str]: features of a task that should bring this block to mind
    symptoms   TEXT NOT NULL DEFAULT '[]', -- JSON [tag]: failure signatures that point at this block
    effort     INTEGER NOT NULL DEFAULT 2, -- 1..5
    weight     REAL NOT NULL DEFAULT 0,    -- importance toward the goal, 0..1 (e.g. share of interview asks)
    level      INTEGER NOT NULL DEFAULT 0, -- depth: 0 = no hard prerequisite, else 1 + max(level of needs). Computed on load.
    pos        INTEGER NOT NULL DEFAULT 0,
    milestone  TEXT NOT NULL DEFAULT ''    -- milestone.id within the track; '' when the track has no milestones.
                                           -- Last on purpose: databases made before milestones get it by ALTER TABLE (db.py).
);
CREATE INDEX IF NOT EXISTS block_track ON block (track, level, pos);

-- A proposition: one claim inside a block.
CREATE TABLE IF NOT EXISTS prop (
    id       TEXT PRIMARY KEY,             -- '<block id>/p<k>', e.g. 'sql:S3.2/p1'
    block_id TEXT NOT NULL REFERENCES block(id) ON DELETE CASCADE,
    pos      INTEGER NOT NULL DEFAULT 0,
    kind     TEXT NOT NULL,                -- axiom | definition | derived | trap
    text     TEXT NOT NULL,
    example  TEXT NOT NULL DEFAULT '',     -- optional short code / worked case
    why      TEXT NOT NULL DEFAULT ''      -- for derived / trap: the one reasoning step from its premises
);
CREATE INDEX IF NOT EXISTS prop_block ON prop (block_id, pos);

-- A reasoning chain: the premises that jointly imply a proposition. Arrows run premise -> conclusion.
CREATE TABLE IF NOT EXISTS chain (
    conclusion TEXT NOT NULL REFERENCES prop(id) ON DELETE CASCADE,
    premise    TEXT NOT NULL REFERENCES prop(id) ON DELETE CASCADE,
    PRIMARY KEY (conclusion, premise)
);
CREATE INDEX IF NOT EXISTS chain_premise ON chain (premise);

-- Block-level links. Direction is the direction of reasoning: src is used by dst (src -> dst, drawn upward).
CREATE TABLE IF NOT EXISTS edge (
    src      TEXT NOT NULL REFERENCES block(id) ON DELETE CASCADE,
    dst      TEXT NOT NULL REFERENCES block(id) ON DELETE CASCADE,
    kind     TEXT NOT NULL,                -- needs (stuck without it) | helps (easier with it) | relates (cross-link, no order)
    why      TEXT NOT NULL DEFAULT '',
    weight   REAL NOT NULL DEFAULT 1,      -- 0..1 strength of the link
    evidence REAL,                         -- measured: share of dst's problems that also required src (NULL = not measured)
    PRIMARY KEY (src, dst, kind)
);
CREATE INDEX IF NOT EXISTS edge_dst ON edge (dst);

-- ───────────────────────── 2. problems ─────────────────────────

CREATE TABLE IF NOT EXISTS problem (
    slug       TEXT PRIMARY KEY,           -- LeetCode titleSlug
    track      TEXT NOT NULL,              -- 'sql' | 'dsa' (not a foreign key: problems exist before a curriculum does)
    num        INTEGER NOT NULL DEFAULT 0, -- frontend id
    qid        TEXT NOT NULL DEFAULT '',   -- LeetCode's internal questionId (needed to run / submit)
    title      TEXT NOT NULL,
    diff       TEXT NOT NULL DEFAULT 'M',  -- E | M | H
    premium    INTEGER NOT NULL DEFAULT 0,
    content    TEXT NOT NULL DEFAULT '',   -- statement HTML, as LeetCode served it
    meta       TEXT NOT NULL DEFAULT '{}', -- LeetCode metaData JSON (SQL: schema DDL per dialect; DSA: function signature)
    snippets   TEXT NOT NULL DEFAULT '[]', -- JSON [{langSlug, code}]
    ordered    INTEGER NOT NULL DEFAULT 0, -- SQL: 1 if the statement fixes the row order
    fetched_at REAL NOT NULL DEFAULT 0,
    source     TEXT NOT NULL DEFAULT '',   -- 'lc-cache' | 'leetcode'
    asks       REAL NOT NULL DEFAULT 0,    -- share of six-month interview asks (from the lc app's company lists); 0 = none
    planned    INTEGER NOT NULL DEFAULT 0  -- 1 if the owner's lc study plan lists it
                                           -- (asks and planned are last on purpose: older databases get them by ALTER TABLE)
);
CREATE INDEX IF NOT EXISTS problem_track ON problem (track, num);

CREATE TABLE IF NOT EXISTS testcase (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    slug     TEXT NOT NULL REFERENCES problem(slug) ON DELETE CASCADE,
    kind     TEXT NOT NULL,                -- example (from the statement) | bank (open dataset) | failed (LeetCode showed it on a wrong submit) | custom
    pos      INTEGER NOT NULL DEFAULT 0,
    input    TEXT NOT NULL,                -- SQL: JSON {"headers":{table:[cols]},"rows":{table:[[...]]}}; DSA: LeetCode's newline-separated arguments
    expected TEXT NOT NULL DEFAULT '',     -- SQL: JSON {"headers":[cols],"values":[[...]]} or ''; DSA: the expected output as LeetCode prints it
    source   TEXT NOT NULL DEFAULT '',
    UNIQUE (slug, kind, input)
);
CREATE INDEX IF NOT EXISTS testcase_slug ON testcase (slug, kind, pos);

-- Which blocks a problem exercises, and where it sits in a block's problem set.
CREATE TABLE IF NOT EXISTS block_problem (
    block_id TEXT NOT NULL REFERENCES block(id) ON DELETE CASCADE,
    slug     TEXT NOT NULL,                -- may name a problem not fetched yet
    role     TEXT NOT NULL,                -- primary (the block at the crux) | requires (also needed)
    tier     TEXT NOT NULL DEFAULT 'practice',  -- learn | practice | cold   (meaningful for role = primary)
    pos      INTEGER NOT NULL DEFAULT 0,
    cue      TEXT NOT NULL DEFAULT '',     -- what in this statement should trigger the block
    trap     TEXT NOT NULL DEFAULT '',     -- what this problem punishes
    PRIMARY KEY (block_id, slug)
);
CREATE INDEX IF NOT EXISTS block_problem_slug ON block_problem (slug);

-- Which propositions a problem turns on: the claims its solution has to apply on purpose and the traps it springs.
-- From the curriculum file (problems[].props). Every proposition is in the problem's primary block or in a block it
-- requires, so each row has a block_problem row beside it. Rows go when their proposition goes (a curriculum load).
CREATE TABLE IF NOT EXISTS problem_prop (
    slug    TEXT NOT NULL,                 -- may name a problem not fetched yet
    prop_id TEXT NOT NULL REFERENCES prop(id) ON DELETE CASCADE,
    pos     INTEGER NOT NULL DEFAULT 0,    -- place in the problem's list: the most decisive first
    PRIMARY KEY (slug, prop_id)
);
CREATE INDEX IF NOT EXISTS problem_prop_prop ON problem_prop (prop_id);

-- ───────────────────────── 3. activity ─────────────────────────

CREATE TABLE IF NOT EXISTS attempt (
    id       INTEGER PRIMARY KEY AUTOINCREMENT,
    ts       REAL NOT NULL,
    day      TEXT NOT NULL,                -- local date 'YYYY-MM-DD'
    track    TEXT NOT NULL,
    slug     TEXT NOT NULL,
    block_id TEXT,                         -- the problem's primary block at the time
    origin   TEXT NOT NULL,                -- run_local | run_leetcode | submit | manual | legacy
    verdict  TEXT NOT NULL,                -- accepted | wrong | error | tle | mle | unknown
    counts   INTEGER NOT NULL DEFAULT 1,   -- 1 if this attempt moves mastery (a submit, a manual log, a legacy row; a local run counts only when it fails)
    minutes  REAL NOT NULL DEFAULT 0,
    code     TEXT NOT NULL DEFAULT '',
    symptoms TEXT NOT NULL DEFAULT '[]',   -- JSON [tag] the judge derived from the failure
    detail   TEXT NOT NULL DEFAULT '{}',   -- JSON: per-case results, LeetCode's status payload, legacy fields
    lc_id    TEXT NOT NULL DEFAULT '',     -- LeetCode submission id, if any
    grade    TEXT NOT NULL DEFAULT '',     -- how the solve went (blocks/grades.py): clean | self_fixed | hint | fail; '' = not graded
    miss     TEXT NOT NULL DEFAULT '',     -- what was missing when it was not clean: idea | code | boundary | misread | time; '' = not said
    help     TEXT NOT NULL DEFAULT '',     -- help used before this attempt: '' (none recorded) | hint | solution
    graded   INTEGER NOT NULL DEFAULT 0    -- 1 when the grade was set by the learner (or came with an imported record), 0 when derived
                                           -- (grade, miss, help, graded are last on purpose: older databases get them by ALTER TABLE)
);
CREATE INDEX IF NOT EXISTS attempt_slug ON attempt (slug, ts);
CREATE INDEX IF NOT EXISTS attempt_block ON attempt (block_id, ts);

-- Credit assignment: how much one attempt says about one block. The mastery of a block is a function of its evidence rows only.
CREATE TABLE IF NOT EXISTS evidence (
    attempt_id INTEGER NOT NULL REFERENCES attempt(id) ON DELETE CASCADE,
    block_id   TEXT NOT NULL,
    signal     REAL NOT NULL,              -- > 0 supports mastery, < 0 counts against it; |signal| <= 1
    reason     TEXT NOT NULL DEFAULT '',   -- primary_pass | hinted_pass (a solve that needed a hint: not proof) |
                                           -- required_pass | implied_pass | suspect (a failure's share on one of the problem's own blocks) | confirmed
    PRIMARY KEY (attempt_id, block_id)
);
CREATE INDEX IF NOT EXISTS evidence_block ON evidence (block_id);

CREATE TABLE IF NOT EXISTS mastery (
    block_id TEXT PRIMARY KEY,
    state    TEXT NOT NULL,                -- unseen (gray) | weak (red) | shaky (amber) | solid (green)
    p        REAL NOT NULL DEFAULT 0.5,    -- estimated probability the block is held, 0..1
    n_pass   INTEGER NOT NULL DEFAULT 0,
    n_fail   INTEGER NOT NULL DEFAULT 0,
    last_ts  REAL NOT NULL DEFAULT 0,
    updated  REAL NOT NULL DEFAULT 0
);

-- A trace: for one failed attempt, the earlier blocks the failure most plausibly comes from.
CREATE TABLE IF NOT EXISTS trace (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    attempt_id INTEGER NOT NULL REFERENCES attempt(id) ON DELETE CASCADE,
    created    REAL NOT NULL,
    origin     TEXT NOT NULL,              -- block id the failed problem belongs to
    suspects   TEXT NOT NULL,              -- JSON [{block_id, score, relation, weakness, symptom, why, path:[block ids origin..suspect]}], best first
    ai         TEXT NOT NULL DEFAULT '',   -- JSON {block_id, prop_id, summary, next_step, model} once explained, else ''
    confirmed  TEXT NOT NULL DEFAULT ''    -- block id the learner (or the AI, accepted by the learner) confirmed
);
CREATE INDEX IF NOT EXISTS trace_attempt ON trace (attempt_id);

-- Relatedness of blocks, precomputed (personalized PageRank over the weighted block graph). a -> b, top-k per a.
CREATE TABLE IF NOT EXISTS relation (
    a     TEXT NOT NULL,
    b     TEXT NOT NULL,
    score REAL NOT NULL,
    PRIMARY KEY (a, b)
);

CREATE TABLE IF NOT EXISTS chat (
    id         INTEGER PRIMARY KEY AUTOINCREMENT,
    thread     TEXT NOT NULL,
    ts         REAL NOT NULL,
    role       TEXT NOT NULL,              -- user | assistant
    content    TEXT NOT NULL,
    focus      TEXT NOT NULL DEFAULT '{}', -- JSON {track, block_id, slug, trace_id} the message was sent with
    tokens_in  INTEGER,
    tokens_out INTEGER
);
CREATE INDEX IF NOT EXISTS chat_thread ON chat (thread, id);
