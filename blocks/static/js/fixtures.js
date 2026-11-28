/* fixtures.js: answers the map's endpoints from /static/fixtures/*.json when the page URL has ?fixtures=1.
 * Loaded only then (api.js imports it on demand). The files are written by scripts/make_fixtures.py in the
 * contract's shapes; this module only routes paths to them and fakes the few writes so every state can be seen:
 *   ?fixtures=1          graph, props, block, trace, roadmap, climb, journey, grades, search, chat and AI status come from
 *                        here; other paths go to the server. The roadmap files hold the whole path (the last goal): a nearer
 *                        goal is the same path cut after its stage, with `next`, `review` and the totals worked out again as
 *                        the server does. The climb, the journey, the grades and search are worked out from the invented
 *                        solves ("activity" below); POST /api/attempt/{id}/grade changes one for this page session.
 *   ?fixtures=1&ai=off   /api/ai/status says unavailable (and /api/ai shows Claude as not installed)
 *   /api/ai (GET, PUT) and POST /api/ai/test answer from a canned catalogue; a choice lasts for this page session
 *   ?fixtures=1&milestones=off   every track as one without milestones (docs/CONTRACT.md section 8: none in
 *                        /api/graph, `milestone` '' on blocks, null in /api/block and {reached: null, next: null} in
 *                        /api/tracks; section 10: one stage, no goals, `goal` null, in /api/roadmap)
 */

const BASE = '/static/fixtures/';
const files = new Map();
const confirmed = new Map();          // trace id -> block id confirmed in this page session
const explained = new Set();
const noMilestones = new URLSearchParams(location.search).get('milestones') === 'off';

async function file(name) {
  if (!files.has(name)) {
    files.set(name, fetch(BASE + name).then((r) => {
      if (!r.ok) throw new Error(`Fixture ${name} is missing. Run: uv run python scripts/make_fixtures.py`);
      return r.json();
    }));
  }
  return structuredClone(await files.get(name));
}

const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const ok = (data) => ({ data });

function notFound(message, status = 404) {
  const err = new Error(message);
  err.status = status;
  throw err;
}

/** The track a request names, or the 400 / 404 the server gives (blocks/api/climb.py). */
function checkTrack(track) {
  if (!track) notFound('Say which track: ?track=sql', 400);
  if (!['sql', 'dsa'].includes(track)) notFound(`No such track: ${track}`);
  return track;
}

async function graph(track) {
  if (!['sql', 'dsa'].includes(track)) notFound(`No track named ${track}.`);
  const g = await file(`graph-${track}.json`);
  g.open_traces = g.open_traces.filter((t) => !confirmed.has(t.id));
  g.milestones ??= [];
  // `done` and `open` as blocks/api/graph.py marks them: the roadmap's rule (roadmap._done), here on the invented grades
  const marks = new Map((await decoratedRoadmap(track)).stages.flatMap((s) => s.blocks).map((b) => [b.code, b]));
  for (const b of g.blocks) {
    b.done = marks.get(b.code)?.done ?? b.state === 'solid';
    b.open = marks.get(b.code)?.open ?? false;
  }
  let reached = true;
  for (const m of g.milestones) {
    const mine = g.blocks.filter((b) => b.milestone === m.id);
    m.done = mine.filter((b) => b.done).length;
    reached = reached && m.done === mine.length;
    m.reached = reached;
  }
  if (noMilestones) {
    g.milestones = [];
    for (const b of g.blocks) b.milestone = '';
  }
  return g;
}

async function tracks() {
  const list = await file('tracks.json');
  for (const t of list) if (noMilestones || !t.milestone) t.milestone = { reached: null, next: null };
  return list;
}

async function block(id) {
  const sample = await file('block-sample.json');
  if (id === sample.id) return withActivity('sql', { ...sample, milestone: noMilestones ? null : sample.milestone ?? null });
  const track = id.split(':')[0];
  const g = await graph(track);
  const by = new Map(g.blocks.map((b) => [b.id, b]));
  const b = by.get(id);
  if (!b) notFound(`No block ${id}.`);
  const ms = g.milestones.find((m) => m.id === b.milestone);
  const link = (o, e) => ({ id: o.id, code: o.code, short: o.short, name: o.name, kind: e.kind, why: e.why, state: o.state });
  const rank = { needs: 0, helps: 1 };
  const needs = g.edges.filter((e) => e.dst === id && e.kind !== 'relates').map((e) => link(by.get(e.src), e));
  const unlocks = g.edges.filter((e) => e.src === id && e.kind !== 'relates').map((e) => link(by.get(e.dst), e));
  for (const list of [needs, unlocks]) list.sort((a, z) => rank[a.kind] - rank[z.kind]);
  const chapter = g.chapters.find((c) => c.id === b.chapter);
  return withActivity(track, {
    id, code: b.code, track, chapter: b.chapter, chapter_name: chapter?.name ?? '', name: b.name, short: b.short,
    milestone: ms ? { id: ms.id, name: ms.name } : null,
    kind: b.kind, definition: '', motivation: '', cues: [], symptoms: [], level: b.level, effort: b.effort,
    weight: b.weight,
    mastery: { state: b.state, p: b.p, n_pass: b.n_pass, n_fail: b.n_fail, last_ts: b.last_ts },
    props: [], needs, unlocks, related: [], problems: [], evidence: [],
  });                                 // withActivity fills props, problems, evidence and the climb
}

/** `next`, `review` and the totals of a path, as blocks/roadmap.py works them out: the first block not done that has a
 * problem to do (its recommended ones not solved yet, else one solved only with a hint), else the first not done. */
function walk(stages) {
  const path = stages.flatMap((s) => s.blocks);
  const named = (b) => `${b.code} ${b.short}`;
  const first = (b) => `${named(b)} is the first block on your path that is not done yet`;
  const pick = (b) => {
    const rec = [...b.problems.learn, ...b.problems.practice];
    const open = rec.find((p) => !solvedProblem(p));
    if (open) return [open, open.grade === 'fail' || open.status === 'failed' ? 'failed' : open.pool];
    const hinted = rec.find((p) => p.grade === 'hint');
    return hinted ? [hinted, 'hint'] : [null, ''];
  };
  const why = {
    '': (b) => `${first(b)}, and it has no problems to practise on: read its propositions.`,
    failed: (b) => `${first(b)}, and your last try at this problem did not solve it.`,
    learn: (b) => `${first(b)}, and this problem shows its idea plainly.`,
    practice: (b) => `You have solved the problems that teach ${named(b)}; this one is for practice.`,
    hint: (b) => `${first(b)}: solve this one again, on your own this time.`,
  };
  let here = null;
  for (const b of path.filter((x) => !x.done)) {
    const [p, kind] = pick(b);
    here ||= [b, p, kind];                 // the first block not done, if none has a problem to do
    if (p) { here = [b, p, kind]; break; }
  }
  const upto = here ? here[0].step : path.length + 1;
  const [b, p, kind] = here ?? [];
  return {
    next: here ? {
      block_id: b.id, code: b.code, short: b.short, step: b.step, slug: p?.slug ?? null, pool: p?.pool ?? null,
      why: why[kind](b),
      ...(p ? { num: p.num, title: p.title, diff: p.diff, premium: p.premium, status: p.status, grade: p.grade } : {}),
    } : null,
    review: path.filter((x) => x.step < upto && x.state === 'weak').map((x) => x.code).slice(0, 8),
    totals: {
      blocks: path.length,
      problems: path.reduce((n, x) => n + x.problems.learn.length + x.problems.practice.length, 0)
        + stages.reduce((n, s) => n + s.checkpoint.length, 0),
      minutes: stages.reduce((n, s) => n + s.minutes, 0),
      solid: path.filter((x) => x.state === 'solid').length,
      done: path.filter((x) => x.done).length,
      minutes_left: stages.reduce((n, s) => n + s.minutes_left, 0),
    },
  };
}

async function roadmap(track, goal) {
  if (!track) notFound('Say which track: /api/roadmap?track=sql&goal=m2', 400);
  if (!['sql', 'dsa'].includes(track)) notFound(`No such track: ${track}`);
  const full = await decoratedRoadmap(track);
  if (noMilestones || !full.goals.length) {                // one stage: every block, in the order of the path
    const blocks = full.stages.flatMap((s) => s.blocks);
    const checkpoint = full.stages.flatMap((s) => s.checkpoint).slice(0, 5);
    const stage = {
      milestone: { id: '', name: full.track.name, description: '', bar: '', pos: 0, reached: false },
      blocks, checkpoint, minutes: full.stages.reduce((n, s) => n + s.minutes, 0),
      solid: blocks.filter((b) => b.state === 'solid').length, total: blocks.length,
      minutes_left: full.stages.reduce((n, s) => n + s.minutes_left, 0),
    };
    return { ...full, goal: null, goals: [], stages: [stage], ...walk([stage]) };
  }
  const ids = full.goals.map((g) => g.id);
  const want = goal ?? (full.goals.find((g) => !g.reached) ?? full.goals.at(-1)).id;
  if (!ids.includes(want)) notFound(`No such goal in ${track}: ${want} (the goals are ${ids.join(', ')})`);
  const stages = full.stages.slice(0, ids.indexOf(want) + 1);
  return { ...full, goal: want, stages, ...walk(stages) };
}

async function trace(id) {
  const t = await file('trace-sample.json');
  if (Number(id) !== t.id) notFound(`No trace ${id} in the fixtures (only ${t.id}).`);
  t.confirmed = confirmed.get(t.id) ?? '';
  if (explained.has(t.id)) {
    const top = t.suspects[0];
    t.ai = {
      block_id: top.block_id, prop_id: `${top.block_id}/p6`, model: 'fixture',
      summary: `The query filters the joined table in WHERE, so the padded rows of ${top.code} are dropped and the empty categories vanish.`,
      next_step: `Move the condition into ON, then redo one learn problem of ${top.code} before returning to this one.`,
    };
  }
  return t;
}

/* the AI model picker: GET /api/ai in the shape blocks/ai.py overview() gives, a choice kept for this page */
const aiOff = new URLSearchParams(location.search).get('ai') === 'off';
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max'];
const aiModel = (id, name, note, extra = {}) => ({ id, name, note, efforts: EFFORTS, default_effort: '', resolved: '', custom: false, ...extra });
const AI_PROVIDERS = [
  {
    name: 'claude-cli', label: 'Claude', account: 'Your Claude subscription, through the Claude Code CLI',
    available: !aiOff, why: aiOff ? 'The `claude` command is not on PATH. (fixture)' : '', note: '', default_model: 'sonnet',
    efforts: EFFORTS,
    models: [aiModel('fable', 'Fable', 'The latest Fable model'), aiModel('opus', 'Opus', 'The latest Opus model'),
      aiModel('sonnet', 'Sonnet', 'The latest Sonnet model', { resolved: 'claude-sonnet-5-5' }),
      aiModel('haiku', 'Haiku', 'The latest Haiku model')],
  },
  {
    name: 'codex-cli', label: 'ChatGPT', account: 'Your ChatGPT plan, through the Codex CLI', available: true, why: '',
    note: '', default_model: 'gpt-6.2-sol', efforts: [...EFFORTS, 'ultra'],
    models: [aiModel('gpt-6.2-sol', 'GPT-6.2-Sol', 'Fast, go-to model for coding and everyday work.', { default_effort: 'low' }),
      aiModel('gpt-6.2-astra', 'GPT-6.2-Astra', 'Our most capable model for complex coding and professional work.', { default_effort: 'low' }),
      aiModel('gpt-6-luna', 'GPT-6-Luna', 'Fast and affordable model for easier tasks.', { default_effort: 'medium' })],
  },
];
let aiChoice = null;                  // {provider, model, effort} after a PUT

function aiSelected() {
  if (aiChoice) return { ...aiChoice, source: 'choice' };
  return { provider: 'claude-cli', model: 'sonnet', effort: '', source: 'default' };
}

function aiPayload() {
  const selected = aiSelected();
  const p = AI_PROVIDERS.find((x) => x.name === selected.provider);
  return {
    status: { provider: selected.provider, model: selected.model, effort: selected.effort, available: p.available, why: p.why },
    selected, providers: structuredClone(AI_PROVIDERS),
  };
}

function aiChoose(body) {
  if (body?.reset === true) {
    aiChoice = null;
    return aiPayload();
  }
  const p = AI_PROVIDERS.find((x) => x.name === body?.provider);
  if (!p) notFound(`${JSON.stringify(body?.provider)} is not a provider; use one of: claude-cli, codex-cli.`, 400);
  if (!p.available) notFound(`${p.label} cannot be used here: ${p.why}`, 400);
  const model = (body.model || '').trim() || p.default_model;
  if (!/^[A-Za-z0-9._:/[\]][A-Za-z0-9._:/[\]-]{0,99}$/.test(model)) {
    notFound('A model id is 1 to 100 characters: letters, digits and . _ : / [ ] - (not a leading -).', 400);
  }
  let row = p.models.find((x) => x.id === model);
  if (!row) {
    row = aiModel(model, model, 'A model id you typed', { efforts: p.efforts, custom: true });
    p.models.push(row);
  }
  if (body.effort && !row.efforts.includes(body.effort)) {
    notFound(`${p.label} ${model} takes the effort ${row.efforts.join(', ')}, not '${body.effort}'.`, 400);
  }
  aiChoice = { provider: p.name, model, effort: body.effort || '' };
  return aiPayload();
}

async function aiTest() {
  await wait(700);
  const { status } = aiPayload();
  if (!status.available) return { ok: false, model: '', ms: 0, error: status.why };
  const row = AI_PROVIDERS.find((x) => x.name === status.provider).models.find((x) => x.id === status.model);
  return { ok: true, model: row?.resolved || status.model, ms: 700, error: '' };
}

/* ───────────────────────── activity: solves, grades, the climb, the journey, search ─────────────────────────
 * What the learner did, invented once per page and per track, from which every endpoint below is worked out the way
 * blocks/climb.py, blocks/grades.py, blocks/roadmap.py and blocks/api/search.py work it out from the database:
 *   GET /api/climb, /api/journey, /api/grades, /api/search, /api/props; POST /api/attempt/{id}/grade;
 *   `climb`, `grade`, `solved_ts`, `home`, `props` and the evidence grades on /api/block; `done` / `open` on
 *   /api/graph; `grade`, `state_why`, `minutes_left` and the fuller `next` on /api/roadmap.
 * A solve is {id, slug, ts, grade, miss, graded, minutes, verdict}. Every solve the roadmap file calls accepted or
 * failed is one (a grade of the invented pattern below); a few more are written out by hand in PROPS. POSTing a grade
 * changes the solve in memory, so the roadmap, the block, the climb and the journey show it until the page reloads.
 * Times are relative to the moment the page first asks (`now`), so "due", "waiting" and the weeks always look right.
 */

const DAY = 86400;
const GRADE_IDS = ['clean', 'self_fixed', 'hint', 'fail'];
const MISS_IDS = ['idea', 'code', 'boundary', 'misread', 'time'];
const independent = (g) => g === 'clean' || g === 'self_fixed';
const CREDIT = { clean: 1, self_fixed: 0.8, hint: 0.4, fail: 0 };
const GRADE_WORDS = {                 // GET /api/grades: blocks/grades.py catalog(), word for word
  grades: [
    { id: 'clean', label: 'Clean', explain: 'From scratch, right the first time, no help.', credit: 1 },
    { id: 'self_fixed', label: 'Self-fixed', explain: 'From scratch and without help; a wrong submission first, which you found and fixed yourself.', credit: 0.8 },
    { id: 'hint', label: 'With a hint', explain: 'Right after reading a hint.', credit: 0.4 },
    { id: 'fail', label: 'Not solved', explain: 'Not solved on your own: wrong at the end, given up, or written again from a solution.', credit: 0 },
  ],
  misses: [
    { id: 'idea', label: 'The idea', explain: 'You did not see which idea the problem calls for.' },
    { id: 'code', label: 'The code', explain: 'You had the idea and could not turn it into correct code.' },
    { id: 'boundary', label: 'A boundary case', explain: 'The main case was right; an edge case, a NULL, a tie or an off-by-one was not.' },
    { id: 'misread', label: 'Misread it', explain: 'You solved a different problem from the one stated.' },
    { id: 'time', label: 'Too slow', explain: 'You got there, but not within the time the problem should take.' },
  ],
};
const RUNGS = [                       // blocks/climb.py RUNGS, FLAGS and WHY, word for word
  { id: 0, key: 'unseen', name: 'Unseen', test: 'No problem on it tried yet.' },
  { id: 1, key: 'met', name: 'Met', test: 'Tried, but not solved yet, not even with a hint.' },
  { id: 2, key: 'guided', name: 'Guided', test: 'Solved with a hint.' },
  { id: 3, key: 'solo', name: 'Solo', test: 'Solved on your own: clean, or a mistake you fixed yourself.' },
  { id: 4, key: 'firm', name: 'Firm', test: 'Solo, and shown once more: solved on your own 7 days or more after you last worked on it, or on a second problem with a less plain cue.' },
  { id: 5, key: 'mastered', name: 'Mastered', test: 'Both: it held after 7 days or more, and it carried over to another problem.' },
];
const FLAGS = [
  { id: 'slipped', name: 'Slipped', explain: 'A try on it needed a hint or did not work. A solve on your own clears it: another problem, or the same one a day or more later.' },
  { id: 'due', name: 'Due', explain: 'Its review date has passed. The first review comes 14 days after you solve it on your own. Each solve after a break of 7 days or more doubles the wait, up to 180 days.' },
  { id: 'climb', name: 'Next step', explain: 'The problem that takes it up a rung.' },
];
const WHY = {
  slipped: 'Solve it again on your own. The last try needed a hint or did not work.',
  first: 'Your first problem on it. Solving it on your own shows you can use it.',
  solo: 'Solve one with no hint. That shows you can use it on your own.',
  carry: 'A different problem, with the cue less plain: shows it carries over.',
  carry_plain: 'A second, different problem: shows it carries over to another problem.',
  keep: 'It has been 7 days or more since you last worked on it. Solving it again now shows it held.',
  due: 'Still there? Solve it again. Its review date has passed.',
  block: 'The next problem of this block that you have not solved yet.',
};

/* Propositions the fixtures know besides S3.2's six (those are in block-sample.json, which this fills in by position).
 * One entry per proposition, in block order. `record` is its solves, oldest first: [slug, days ago, grade, miss,
 * graded]; the same slug and day is one solve everywhere it appears. `n` is how many problems turn on it, `top` the
 * highest rung they allow, `next` its next step [slug, WHY key, rung aimed at, fresh], `waits` that the next step
 * opens only after the 7-day gap. Rung, flags, kept, carried and the due date are worked out from the record. */
const PROPS = {
  'sql:S1.1': [
    { kind: 'axiom', text: 'WHERE keeps a row exactly when its condition is TRUE: a row for which it is FALSE or NULL is dropped.',
      n: 2, top: 4, state: 'solid', p: 0.86, next: null,
      record: [['recyclable-and-low-fat-products', 30, 'clean'], ['big-countries', 22, 'clean']] },
    { kind: 'trap', text: 'a OR b AND c means a OR (b AND c): AND binds tighter, so an OR part that is meant as one condition needs parentheses.',
      n: 2, top: 5, state: 'shaky', p: 0.66, next: ['not-boring-movies', 'carry', 4, true],
      record: [['big-countries', 22, 'clean']] },
  ],
  'sql:S2.2': [
    { kind: 'axiom', text: 'COUNT(DISTINCT x) counts each different non-NULL value of x once, however many rows hold it; COUNT(x) counts the rows where x is not NULL.',
      n: 3, top: 5, state: 'solid', p: 0.9, next: ['reported-posts', 'carry', 5, true],
      record: [['number-of-unique-subjects-taught-by-each-teacher', 33, 'clean'], ['daily-leads-and-partners', 7, 'clean']] },
  ],
  'sql:S3.2': [                       // the texts are block-sample.json's
    { n: 3, top: 5, state: 'solid', p: 0.84, next: ['calculate-product-final-price', 'carry', 5, true],
      record: [['combine-two-tables', 20.5, 'clean'], ['replace-employee-id-with-the-unique-identifier', 13, 'self_fixed']] },
    { n: 3, top: 5, state: 'solid', p: 0.9, next: null,                      // kept and carried on one solve: mastered
      record: [['combine-two-tables', 20.5, 'clean'], ['employee-bonus', 6, 'clean']] },
    { n: 3, top: 5, state: 'shaky', p: 0.5, next: ['count-apples-and-oranges', 'slipped', 3, false],   // slipped
      record: [['replace-employee-id-with-the-unique-identifier', 13, 'self_fixed'], ['count-apples-and-oranges', 5, 'fail', 'idea', 1]] },
    { n: 1, top: 4, state: 'shaky', p: 0.58, next: ['combine-two-tables', 'keep', 4, false],             // due, top below 5
      record: [['combine-two-tables', 20.5, 'clean']] },
    { n: 1, top: 4, state: 'shaky', p: 0.62, next: null, waits: true,                                    // waiting for the gap
      record: [['employee-bonus', 6, 'clean']] },
    { n: 2, top: 5, state: 'unseen', p: 0.5, next: ['calculate-the-influence-of-each-salesperson', 'first', 3, true], record: [] },
  ],
  'sql:S6.1': [
    { kind: 'axiom', text: 'A scaffold is a table with one row for every key the answer must list; LEFT JOIN the facts onto it, so a key with no facts still gets its row.',
      n: 1, top: 4, state: 'weak', p: 0.2, next: ['students-and-examinations', 'solo', 3, false],
      record: [['students-and-examinations', 2, 'fail', 'misread', 0]] },
    { kind: 'trap', text: 'A condition on the facts table in WHERE, after the LEFT JOIN, throws the padded rows away again: it belongs in ON.',
      n: 0, top: 0, state: 'unseen', p: 0.5, next: null, record: [] },
  ],
  'sql:S7.1': [
    { kind: 'axiom', text: 'A subquery or CTE is a table with its own grain: name the one row it stands for before using it.',
      n: 2, top: 5, state: 'shaky', p: 0.6, next: ['the-winner-university', 'carry_plain', 4, false],
      record: [['the-winner-university', 9, 'hint'], ['find-overbooked-employees', 4, 'self_fixed']] },
    { kind: 'trap', text: 'Joining two staged results on a key that is not unique in one of them repeats the rows of the other.',
      n: 0, top: 0, state: 'unseen', p: 0.5, next: null, record: [] },
  ],
  'sql:S7.3': [
    { kind: 'axiom', text: 'The first event of each entity is the row with the smallest time per entity: MIN(ts) with GROUP BY gives the time, not the row.',
      n: 1, top: 4, state: 'shaky', p: 0.5, next: ['game-play-analysis-i', 'solo', 3, false],
      record: [['game-play-analysis-i', 9, 'hint']] },
  ],
};
/* Solves of the five attempts that block-sample.json's evidence rows name (so those rows and the climb agree). */
const SAMPLE_ATTEMPTS = {
  'employee-bonus': 36, 'count-apples-and-oranges': 37, 'replace-employee-id-with-the-unique-identifier': 38,
  'combine-two-tables': 39, 'students-and-examinations': 40,
};
/* The grades of the other solves, which are clean unless said otherwise: [grade, miss, graded]. */
const PATTERN = {
  'first-letter-capitalization': ['self_fixed', '', 0], 'find-expensive-cities': ['self_fixed', '', 1],
  'calculate-special-bonus': ['hint', '', 0], 'bikes-last-time-used': ['hint', '', 0],
  'monthly-transactions-ii': ['fail', 'idea', 1], 'second-day-verification': ['fail', 'boundary', 1],
  'bank-account-summary-ii': ['fail', 'code', 0],
};
const BURSTS = [[80, 66, 0.3], [40, 26, 0.35], [13, 0, 0.35]];     // [days ago from, to, share]: weeks 3 to 5 stay empty

const worlds = new Map();             // track -> Promise<world>
const world = (track) => (worlds.has(track) ? worlds : worlds.set(track, buildWorld(track))).get(track);
const sum = (list) => list.reduce((a, b) => a + b, 0);
const hash = (text) => sum([...text].map((c) => c.charCodeAt(0)));

async function buildWorld(track) {
  const now = Date.now() / 1000;
  const full = await file(`roadmap-${track}.json`);
  const sample = track === 'sql' ? await file('block-sample.json') : null;
  const info = new Map();             // slug -> {slug, num, title, diff, premium, home (code of its primary block), tier, status}
  const put = (p, home, tier) => {
    const old = info.get(p.slug);
    const status = p.status && p.status !== 'unseen' ? p.status : old?.status ?? 'unseen';
    info.set(p.slug, { slug: p.slug, num: p.num, title: p.title, diff: p.diff, premium: !!p.premium,
      home: old?.home ?? home, tier: old?.tier ?? tier, status });
  };
  for (const s of full.stages) {
    for (const b of s.blocks) for (const pool of ['learn', 'practice']) for (const p of b.problems[pool]) put(p, b.code, pool);
    for (const p of s.checkpoint) put(p, '', 'cold');
  }
  for (const p of sample?.problems ?? []) put(p, p.role === 'primary' ? sample.code : '', p.tier);

  const solves = [];
  const bySlugDay = new Map();
  let ids = 100;
  const add = (slug, days, grade, miss = '', graded = 0, id = null) => {
    const key = `${slug}@${days}`;
    if (bySlugDay.has(key)) return bySlugDay.get(key);
    const s = { id: id ?? ids++, slug, ts: now - days * DAY, grade, miss, graded, minutes: 4 + (hash(slug) % 25),
      verdict: grade === 'fail' ? 'failed' : 'accepted' };
    solves.push(s);
    bySlugDay.set(key, s);
    return s;
  };
  const props = [];                   // {id, block_id, pos, kind, text, example, why, from, def, record: [solve]}
  const blockProps = (id) => {
    const sampleProps = id === sample?.id ? sample.props : [];
    return (PROPS[id] ?? []).map((def, i) => ({ def, sample: sampleProps[i] }));
  };
  const blockIds = new Set([...Object.keys(PROPS)]);
  for (const id of blockIds) {
    if (!id.startsWith(`${track}:`)) continue;
    blockProps(id).forEach(({ def, sample: sp }, i) => {
      const record = def.record.map(([slug, days, grade, miss = '', graded = 0]) =>
        add(slug, days, grade, miss, graded, SAMPLE_ATTEMPTS[slug] ?? null));
      props.push({ id: `${id}/p${i + 1}`, block_id: id, pos: i, kind: sp?.kind ?? def.kind, text: sp?.text ?? def.text,
        example: sp?.example ?? '', why: sp?.why ?? '', from: sp?.from ?? [], def, record });
    });
  }
  const have = new Set(solves.map((s) => s.slug));
  const todo = [...info.values()].filter((p) => p.status !== 'unseen' && !have.has(p.slug));
  let at = 0;                         // the others come in path order, older blocks earlier, in three bursts
  BURSTS.forEach(([from, to, share], k) => {
    const n = k === BURSTS.length - 1 ? todo.length - at : Math.round(todo.length * share);
    for (let j = 0; j < n; j++, at++) {
      const p = todo[at];
      const days = from - ((from - to) * (j + 0.5)) / n;
      const k = at + 1;                   // a hint now and then, a self-fixed one, a miss that varies
      const [grade, miss, graded] = p.status === 'failed' ? ['fail', MISS_IDS[k % 5], k % 2]
        : k % 13 === 0 ? ['hint', '', 0] : k % 9 === 0 ? ['self_fixed', '', 0] : ['clean', '', 0];
      add(p.slug, Math.round(days * 10) / 10, ...(PATTERN[p.slug] ?? [grade, miss, graded]),
        SAMPLE_ATTEMPTS[p.slug] ?? null);
    }
  });
  solves.sort((a, b) => a.ts - b.ts || a.id - b.id);
  return { track, now, info, solves, props };
}

const latest = (w, slug) => w.solves.filter((s) => s.slug === slug).at(-1);
const gradeOf = (w, slug) => latest(w, slug)?.grade ?? '';
const statusOf = (w, slug) => latest(w, slug)?.verdict === 'failed' ? 'failed' : latest(w, slug) ? 'accepted' : 'unseen';
const solvedTs = (w, slug) => w.solves.filter((s) => s.slug === slug && s.grade !== 'fail').at(-1)?.ts ?? 0;
const homeOf = (w, slug) => w.info.get(slug)?.home ?? '';
const titleOf = (slug) => slug.split('-').map((x, i) => (i ? x : x[0].toUpperCase() + x.slice(1))).join(' ');
const problemRef = (w, slug) => { const p = w.info.get(slug); return { num: p?.num ?? 0, title: p?.title ?? titleOf(slug), diff: p?.diff ?? '' }; };

/** The solves of the propositions' climb, as blocks/climb.py _replay reads them (the rule is the file's). */
function replay(record, plain) {
  const alone = new Map();
  let hinted = false, carried = false, spaced = 0, newest = 0, prev = null, slips = [], rung = 0, how = null;
  const by = {};
  for (const s of record) {
    if (independent(s.grade)) {
      if (prev !== null && s.ts >= prev + 7 * DAY) spaced++;
      alone.set(s.slug, plain(s.slug));
      newest = s.ts;
      if (!slips.some(([slug, ts]) => slug === s.slug && s.ts < ts + DAY)) slips = [];
    } else {
      slips.push([s.slug, s.ts]);
    }
    prev = s.ts;
    hinted ||= s.grade === 'hint';
    carried ||= alone.size >= 2 && [...alone.values()].some((v) => !v);
    const kept = spaced > 0;
    const reached = kept && carried ? 5 : kept || carried ? 4 : alone.size ? 3 : hinted ? 2 : 1;
    if (rung < 4 && reached >= 4) how = carried ? 'carried' : 'kept';
    for (let k = rung + 1; k <= reached; k++) by[k] = s;
    rung = Math.max(rung, reached);
  }
  return { rung, by, how, kept: spaced > 0, carried, spaced, newest, slips, alone: alone.size };
}

/** {id: climb entry} of every proposition of the world, as climb.track_view lists them (private fields start with _). */
function climbsOf(w) {
  const out = new Map();
  for (const p of w.props) {
    const code = p.block_id.split(':')[1];
    const st = replay(p.record, (slug) => homeOf(w, slug) === code && w.info.get(slug)?.tier === 'learn');
    const dueAt = st.rung < 3 ? 0 : st.newest + Math.min(180, 14 * 2 ** st.spaced) * DAY;
    const flags = [];
    if (st.rung >= 3 && st.slips.length) flags.push('slipped');
    if (dueAt && w.now > dueAt) flags.push('due');
    const [slug, why, rung, fresh] = p.def.next ?? [];
    out.set(p.id, {
      rung: st.rung, top: p.def.top, state: p.def.state, p: p.def.p, kept: st.kept, carried: st.carried, flags,
      n_problems: p.def.n, n_solo: st.alone, next: slug ? { slug, why: WHY[why], rung, fresh } : null,
      wait_until: p.def.waits ? p.record.at(-1).ts + 7 * DAY : 0, due_at: dueAt,
      _st: st, _record: p.record,
    });
  }
  return out;
}
const publicClimb = (c) => Object.fromEntries(Object.entries(c).filter(([k]) => !k.startsWith('_')));

/** {dist, testable, rung, floor, next} of one block, as climb._block works it out from its propositions. */
function blockEntry(w, code, climbs) {
  const mine = w.props.filter((p) => p.block_id.endsWith(`:${code}`)).map((p) => [p, climbs.get(p.id)]).filter(([, c]) => c.top > 0);
  const dist = RUNGS.map(() => 0);
  for (const [, c] of mine) dist[c.rung]++;
  const reached = mine.map(([, c]) => c.rung).sort((a, b) => b - a);
  const moving = mine.filter(([, c]) => c.next)
    .sort(([p, a], [q, b]) => (a.flags.includes('slipped') ? 0 : 1) - (b.flags.includes('slipped') ? 0 : 1) || a.rung - b.rung || p.pos - q.pos);
  let next = null;
  if (moving.length) {
    next = { ...moving[0][1].next, prop: moving[0][0].id };
  } else {
    const slug = [...w.info.values()].find((p) => p.home === code && p.tier !== 'cold' && !solvedTs(w, p.slug))?.slug;
    if (slug) next = { slug, why: WHY.block, rung: null, fresh: !latest(w, slug), prop: null };
  }
  return { dist, testable: mine.length, rung: reached.length ? reached[Math.ceil(reached.length / 2) - 1] : null,
    floor: reached.length ? reached.at(-1) : null, next };
}

async function climbView(track) {
  const w = await world(track);
  const g = await graph(track);
  const climbs = climbsOf(w);
  const blocks = {};
  const empty = () => ({ dist: RUNGS.map(() => 0), testable: 0 });
  const add = (into, e) => { into.dist = into.dist.map((n, i) => n + e.dist[i]); into.testable += e.testable; };
  const milestones = Object.fromEntries((g.milestones.length ? g.milestones : []).map((m) => [m.id, empty()]));
  const totals = empty();
  for (const b of g.blocks) {
    blocks[b.id] = blockEntry(w, b.code, climbs);
    add(totals, blocks[b.id]);
    if (milestones[b.milestone]) add(milestones[b.milestone], blocks[b.id]);
  }
  return { track, rungs: structuredClone(RUNGS), flags: structuredClone(FLAGS),
    props: Object.fromEntries([...climbs].map(([id, c]) => [id, publicClimb(c)])), blocks, milestones, totals };
}

/** What /api/block/{id} gains: `climb` on the block and on each proposition (with `ladder` and `solves`), and on each
 * problem `grade`, `solved_ts`, `home` and `props`; on each evidence row `grade`. Fills a block the files leave bare. */
async function withActivity(track, d) {
  const w = await world(track);
  const climbs = climbsOf(w);
  const code = d.code;
  const mineProps = w.props.filter((p) => p.block_id === d.id);
  const ref = (s) => ({ slug: s.slug, ...problemRef(w, s.slug), ts: s.ts, grade: s.grade });
  d.props = mineProps.map((p) => {
    const c = climbs.get(p.id);
    const ladder = RUNGS.slice(1).map((r) => ({ rung: r.id, key: r.key, name: r.name, test: r.test, reached: c.rung >= r.id,
      by: c._st.by[r.id] ? ref(c._st.by[r.id]) : null, ...(r.id === 4 ? { how: c._st.how } : {}) }));
    const solves = [...c._record].slice(-12).reverse().map((s) => ({ ...ref(s), miss: s.miss, home: homeOf(w, s.slug),
      tier: w.info.get(s.slug)?.tier ?? '', role: homeOf(w, s.slug) === code ? 'primary' : 'requires' }));
    return { id: p.id, kind: p.kind, text: p.text, example: p.example, why: p.why, from: p.from,
      climb: { ...publicClimb(c), ladder, solves } };
  });
  const turns = (slug) => mineProps.filter((p) => p.record.some((s) => s.slug === slug) || p.def.next?.[0] === slug).map((p) => p.id);
  const fill = (p) => ({ ...p, home: homeOf(w, p.slug), props: turns(p.slug), status: statusOf(w, p.slug) === 'unseen' ? p.status : statusOf(w, p.slug),
    last_ts: latest(w, p.slug)?.ts ?? p.last_ts ?? 0, grade: gradeOf(w, p.slug), solved_ts: solvedTs(w, p.slug) });
  if (d.problems.length) {
    d.problems = d.problems.map(fill);
  } else {                            // a block the files leave bare: the problems the roadmap recommends for it
    d.problems = [...w.info.values()].filter((p) => p.home === code && p.tier !== 'cold').map((p) => fill({
      slug: p.slug, num: p.num, title: p.title, diff: p.diff, premium: p.premium ? 1 : 0, role: 'primary', tier: p.tier,
      cue: '', trap: '', have: true, status: p.status }));
  }
  if (d.evidence.length) {
    d.evidence = d.evidence.map((e) => {
      const s = w.solves.find((x) => x.id === e.attempt_id);
      return { ...e, ts: s?.ts ?? e.ts, grade: s?.grade ?? '' };
    }).sort((a, b) => b.ts - a.ts);
  } else {
    d.evidence = w.solves.filter((s) => homeOf(w, s.slug) === code).sort((a, b) => b.ts - a.ts).map((s) => ({
      attempt_id: s.id, ts: s.ts, slug: s.slug, signal: s.grade === 'fail' ? -1 : CREDIT[s.grade],
      reason: s.grade === 'fail' ? 'confirmed' : independent(s.grade) ? 'primary_pass' : 'hinted_pass', grade: s.grade }));
  }
  d.climb = blockEntry(w, code, climbs);
  return d;
}

const isoWeek = (date) => {           // 2026-W48, as climb._iso
  const t = new Date(Date.UTC(date.getFullYear(), date.getMonth(), date.getDate()));
  t.setUTCDate(t.getUTCDate() + 4 - (t.getUTCDay() || 7));
  const week = Math.ceil(((t - Date.UTC(t.getUTCFullYear(), 0, 1)) / (DAY * 1000) + 1) / 7);
  return `${t.getUTCFullYear()}-W${String(week).padStart(2, '0')}`;
};
const monday = (ts) => { const d = new Date(ts * 1000); return new Date(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() + 6) % 7)); };

/** GET /api/journey, as climb.journey: counts, 12 weeks, the newest solves, what to solve again, the climb's totals. */
async function journey(track) {
  const w = await world(track);
  const g = await graph(track);
  const climbs = climbsOf(w);
  const view = await climbView(track);
  const counts = Object.fromEntries(GRADE_IDS.map((x) => [x, 0]));
  const weeks = [];
  for (let k = 11; k >= 0; k--) {
    const m = monday(w.now);
    m.setDate(m.getDate() - 7 * k);
    weeks.push({ week: isoWeek(m), start: m.getTime() / 1000, ...counts });
  }
  const byWeek = new Map(weeks.map((x) => [x.week, x]));
  for (const s of w.solves) {
    counts[s.grade]++;
    const wk = byWeek.get(isoWeek(monday(s.ts)));
    if (wk && s.ts >= weeks[0].start) wk[s.grade]++;
  }
  const recent = [...w.solves].reverse().slice(0, 40).map((s) => ({ attempt_id: s.id, slug: s.slug, ...problemRef(w, s.slug),
    ts: s.ts, grade: s.grade, miss: s.miss, graded: s.graded, block: homeOf(w, s.slug), minutes: s.minutes }));
  // what to solve again: slipped first, then due, then the next steps of what has been started (climb._again)
  const days = (ts) => Math.max(0, Math.floor((w.now - ts) / DAY));
  const groups = { slipped: [], due: [], climb: [] };
  for (const p of w.props) {
    const c = climbs.get(p.id);
    if (!c.next || c.rung === 0) continue;
    const place = [g.blocks.findIndex((b) => b.id === p.block_id), p.pos];
    if (c.flags.includes('slipped')) groups.slipped.push([[-c._st.slips.at(-1)[1], ...place], p, days(c._st.slips.at(-1)[1])]);
    else if (c.flags.includes('due')) groups.due.push([[c.due_at, ...place], p, days(c._st.newest)]);
    else groups.climb.push([[c.rung, -c._record.at(-1).ts, ...place], p, days(c._record.at(-1).ts)]);
  }
  const again = [];
  const seen = new Set();
  for (const [kind, cap] of [['slipped', 10], ['due', 8], ['climb', 25]]) {
    let taken = 0;
    const lex = (a, b) => { for (let i = 0; i < a.length; i++) if (a[i] !== b[i]) return a[i] - b[i]; return 0; };
    for (const [, p, since] of groups[kind].sort((a, b) => lex(a[0], b[0]))) {
      const slug = climbs.get(p.id).next.slug;
      if (taken === cap || again.length === 25) break;
      if (seen.has(slug)) continue;
      seen.add(slug);
      taken++;
      again.push({ slug, ...problemRef(w, slug), block: p.block_id.split(':')[1], prop: p.id, label: p.id.split('/')[1],
        why: climbs.get(p.id).next.why, flag: kind, since_days: since });
    }
  }
  return { track, flags: structuredClone(FLAGS), counts, weeks, recent, again,
    climb: { totals: view.totals, milestones: g.milestones.map((m) => ({ id: m.id, name: m.name, ...view.milestones[m.id] })) } };
}

/** GET /api/props: the propositions the fixtures have, with how many problems turn on each and how many are solved. */
async function propsView(track) {
  const w = await world(track);
  const climbs = climbsOf(w);
  const ids = new Set(w.props.map((p) => p.id));
  return {
    props: w.props.map((p) => ({ id: p.id, block_id: p.block_id, kind: p.kind, text: p.text, pos: p.pos,
      n_problems: climbs.get(p.id).n_problems, n_solved: new Set(p.record.filter((s) => s.grade !== 'fail').map((s) => s.slug)).size })),
    chains: w.props.flatMap((p) => p.from.filter((q) => ids.has(q)).map((q) => ({ premise: q, conclusion: p.id }))),
  };
}

/** POST /api/attempt/{id}/grade: blocks/api/grades.py, with the change kept in memory. */
async function setGrade(id, body) {
  const grade = body?.grade;
  const miss = body?.miss || '';
  if (typeof grade !== 'string' || !grade) notFound('The body must say the grade: {"grade": "clean", "miss": ""}', 400);
  if (!GRADE_IDS.includes(grade)) notFound(`Unknown grade '${grade}'; expected one of ${GRADE_IDS.join(', ')}.`, 400);
  if (miss && !MISS_IDS.includes(miss)) notFound(`Unknown miss '${miss}'; expected one of ${MISS_IDS.join(', ')}, or nothing.`, 400);
  if (miss && grade === 'clean') notFound('A clean solve has nothing missing: leave the miss empty.', 400);
  for (const track of ['sql', 'dsa']) {
    const w = await world(track);
    const s = w.solves.find((x) => x.id === Number(id));
    if (!s) continue;
    Object.assign(s, { grade, miss, graded: 1, verdict: grade === 'fail' ? 'failed' : 'accepted' });
    const home = homeOf(w, s.slug);
    return { attempt: { id: s.id, slug: s.slug, track, ts: s.ts, origin: 'submit', verdict: s.verdict,
      block_id: home ? `${track}:${home}` : null, grade, miss, help: '', graded: 1 }, mastery: [] };
  }
  return notFound(`No such attempt: ${id}`);
}

/* GET /api/search: blocks/api/search.py in small: case, accents and typographic marks ignored; rank 0 exact, 1 every
 * query word starts a word of the item (or the query starts its code or number), 2 every word is found somewhere. */
const fold = (text) => String(text).normalize('NFKD').replace(/[̀-ͯ]/g, '').replace(/[‘’‚‛′]/g, "'")
  .replace(/[“”„″]/g, '"').replace(/[‐-―−]/g, '-').toLowerCase().split(/\s+/).filter(Boolean).join(' ');

function rank(q, words, texts, key = '') {
  let best = null;
  for (const raw of texts) {
    const t = fold(raw);
    const wordsOf = t.split(/[^a-z0-9.#']+/).filter(Boolean);
    const r = t === q || key === q ? 0
      : key.startsWith(q) || words.every((x) => wordsOf.some((y) => y.startsWith(x))) ? 1
        : words.every((x) => t.includes(x)) ? 2 : null;
    if (r !== null && (best === null || r < best.r)) best = { r, first: key.startsWith(q) || t.startsWith(q) ? 0 : 1 };
    else if (r !== null && r === best.r && (key.startsWith(q) || t.startsWith(q))) best.first = 0;
  }
  return best;
}

async function search(track, query) {
  if (!track) notFound('Say which track: /api/search?track=sql&q=top', 400);
  if (!['sql', 'dsa'].includes(track)) notFound(`No such track: ${track}`);
  const q = fold(query ?? '').replace(/^#(?=\d)/, '');
  const out = { q: (query ?? '').trim(), blocks: [], problems: [], props: [] };
  if (q.length < 2) return out;
  const words = q.split(' ');
  const w = await world(track);
  const g = await graph(track);
  const pick = (items) => items.filter((x) => x.hit).sort((a, b) => a.hit.r - b.hit.r || a.hit.first - b.hit.first || a.at - b.at).slice(0, 8);
  const inMapOrder = [...g.blocks].sort((a, b) => a.level - b.level || a.code.localeCompare(b.code, undefined, { numeric: true }));
  out.blocks = pick(inMapOrder.map((b, at) => ({ at, hit: rank(q, words, [b.code, b.short, b.name], fold(b.code)),
    row: { id: b.id, code: b.code, name: b.name, short: b.short, state: b.state } }))).map((x) => x.row);
  out.problems = pick([...w.info.values()].filter((p) => p.home).map((p) => ({ at: p.num,
    hit: rank(q, words, [String(p.num), p.title, p.slug.replaceAll('-', ' ')], String(p.num)),
    row: { slug: p.slug, num: p.num, title: p.title, diff: p.diff, premium: p.premium, block: p.home, status: statusOf(w, p.slug) } }))).map((x) => x.row);
  out.props = pick(w.props.map((p, at) => ({ at, hit: rank(q, words, [p.text]),
    row: { id: p.id, block: p.block_id.split(':')[1], label: p.id.split('/')[1], kind: p.kind, text: p.text } }))).map((x) => x.row);
  return out;
}

/* The roadmap's activity, in the file's own blocks: each problem's status and grade, each block's `done` (solid, or
 * every recommended problem solved on your own: roadmap._done), `open`, `state_why` and what is left, per stage too. */
const MINUTES = { E: 15, M: 30, H: 45 };
const solvedProblem = (p) => p.status === 'accepted' && p.grade !== 'fail';

function stateWhy(state, own, fails) {          // roadmap._state_why; `own` the grades of its own solves, newest first
  if (state === 'solid' || state === 'unseen') return '';
  const tries = `${fails} failed ${fails === 1 ? 'try' : 'tries'} in the last 30 days ${fails === 1 ? 'points' : 'point'} here`;
  if (state === 'weak') {
    return fails ? `Weak: ${tries}; solve one of its own problems on your own.`
      : 'Weak: older failed tries still outweigh your solves; solve one of its own problems on your own.';
  }
  const proof = own.some(independent);
  const hints = own.slice(0, 3).filter((x) => x === 'hint').length;
  if (!own.length) return 'Shaky: it was credited through problems of other blocks; solve one of its own.';
  if (!proof) return 'Shaky: your solves of its own problems needed a hint; solve one on your own.';
  if (hints >= 2) return `Shaky: ${hints} of your last ${Math.min(3, own.length)} solves of its problems needed a hint.`;
  if (fails) return `Shaky: ${tries}; solve one of its problems on your own.`;
  return 'Shaky: not enough recent solves on your own yet; solve one of its problems again.';
}

async function decoratedRoadmap(track) {
  const w = await world(track);
  const full = await file(`roadmap-${track}.json`);
  const mark = (p) => Object.assign(p, { status: statusOf(w, p.slug) === 'unseen' ? p.status : statusOf(w, p.slug), grade: gradeOf(w, p.slug) });
  const state = new Map(full.stages.flatMap((s) => s.blocks).map((b) => [b.code, b.state]));
  const finished = new Map();
  for (const s of full.stages) {
    let left = 0;
    for (const b of s.blocks) {
      const rec = [...b.problems.learn, ...b.problems.practice].map(mark);
      const own = w.solves.filter((x) => homeOf(w, x.slug) === b.code).reverse();
      const fails = own.filter((x) => x.grade === 'fail' && w.now - x.ts < 30 * DAY).length;
      b.state_why = stateWhy(b.state, own.map((x) => x.grade), fails);
      b.done = b.state === 'solid' || (rec.length > 0 && rec.every((p) => independent(p.grade)));
      finished.set(b.code, b.done);
      b.open = !b.done && b.needs.every((n) => finished.get(n) ?? state.get(n) === 'solid');
      if (!b.done) left += 10 + sum(rec.filter((p) => !solvedProblem(p)).map((p) => MINUTES[p.diff] ?? 30));
    }
    s.checkpoint.forEach(mark);
    s.minutes_left = left + sum(s.checkpoint.filter((p) => !solvedProblem(p)).map((p) => MINUTES[p.diff] ?? 30));
  }
  return full;
}

export async function handle(method, path, body) {
  const url = new URL(path, location.origin);
  const p = url.pathname;
  let m;
  if (method === 'GET' && p === '/api/ai') return ok(aiPayload());
  if (method === 'PUT' && p === '/api/ai') return ok(aiChoose(body));
  if (method === 'POST' && p === '/api/ai/test') return ok(await aiTest());
  if (method === 'GET' && p === '/api/ai/status' && aiChoice) return ok(aiPayload().status);
  if (method === 'GET') {
    if (p === '/api/tracks') return ok(await tracks());
    if (p === '/api/graph') return ok(await graph(url.searchParams.get('track')));
    if (p === '/api/props') return ok(await propsView(url.searchParams.get('track')));   // the few propositions the fixtures have
    if (p === '/api/climb') return ok(await climbView(checkTrack(url.searchParams.get('track'))));
    if (p === '/api/journey') return ok(await journey(checkTrack(url.searchParams.get('track'))));
    if (p === '/api/grades') return ok(structuredClone(GRADE_WORDS));
    if (p === '/api/search') return ok(await search(url.searchParams.get('track'), url.searchParams.get('q')));
    if (p === '/api/roadmap') return ok(await roadmap(url.searchParams.get('track'), url.searchParams.get('goal') || null));
    if ((m = /^\/api\/block\/(.+)$/.exec(p))) return ok(await block(decodeURIComponent(m[1])));
    if ((m = /^\/api\/trace\/(\d+)$/.exec(p))) return ok(await trace(m[1]));
    if ((m = /^\/api\/chat\/(.+)$/.exec(p))) return ok([]);
    if (p === '/api/ai/status') {
      const off = new URLSearchParams(location.search).get('ai') === 'off';
      return ok(off
        ? { provider: 'claude-cli', model: '', available: false, why: 'The claude command was not found on PATH (fixture).' }
        : { provider: 'fixture', model: 'canned-answers', available: true, why: '' });
    }
  }
  if (method === 'POST') {
    if ((m = /^\/api\/attempt\/(\d+)\/grade$/.exec(p))) return ok(await setGrade(m[1], body));
    if ((m = /^\/api\/trace\/(\d+)\/confirm$/.exec(p))) {
      const t = await trace(m[1]);
      const s = t.suspects.find((x) => x.block_id === body?.block_id);
      confirmed.set(t.id, body?.block_id ?? '');
      t.confirmed = body?.block_id ?? '';
      t.mastery = s ? [{ block_id: s.block_id, state: 'weak', p: 0.31, was: s.state }] : [];
      return ok(t);
    }
    if ((m = /^\/api\/trace\/(\d+)\/explain$/.exec(p))) {
      await wait(900);
      await trace(m[1]);
      explained.add(Number(m[1]));
      return ok(await trace(m[1]));
    }
  }
  return null;                        // not a fixture path: api.js asks the server
}

function cannedAnswer(body) {
  const code = body.block_id ? body.block_id.split(':')[1] : null;
  const parts = [];
  if (body.trace_id) {
    parts.push(`**Trace ${body.trace_id}.** The failed run lost rows, and the nearest unproven idea under the failed block is S3.2: `
      + 'an inner join (or a `WHERE` on the joined table) drops the entities that have no match.');
    parts.push('Check, in this order:\n\n1. Is the join a `LEFT JOIN` from the full population?\n2. Is every condition on the right table in `ON`, not `WHERE`?\n3. Do you count a right-table column, not `COUNT(*)`?');
  } else if (code) {
    parts.push(`**${code}** is coloured from its evidence: each accepted submit adds to it, each failure traced here takes away, and old evidence fades.`);
    parts.push(`To move it:\n\n- redo one *learn* problem of ${code} cold\n- then take a *practice* problem that hides the cue\n- if it fails again, open the trace and look at what sits under it (S3.1, S1.2, S2.2)`);
  } else {
    parts.push('Your open edge is small. I would take **S3.2** next: three of its prerequisites are solid and it unlocks S3.3 and S6.1.');
    parts.push('Then:\n\n- S2.2 is shaky and sits under four blocks: one more accepted problem makes it solid\n- leave S6.1 until S3.2 holds');
  }
  parts.push('```sql\nSELECT c.id, COUNT(o.id) AS orders\nFROM customers c\nLEFT JOIN orders o ON o.customer_id = c.id AND o.status = \'paid\'\nGROUP BY c.id;\n```');
  parts.push(`(Fixture answer to “${body.message}”. No model was called.)`);
  return parts.join('\n\n');
}

export async function stream(path, body, signal) {
  if (path !== '/api/chat') return null;
  const off = new URLSearchParams(location.search).get('ai') === 'off';
  const text = cannedAnswer(body);
  const enc = new TextEncoder();
  const frames = [];
  if (off) {
    frames.push(`event: error\ndata: ${JSON.stringify({ error: 'No AI provider is available (fixture).' })}\n\n`);
  } else {
    for (let i = 0; i < text.length; i += 14) {
      frames.push(`event: delta\ndata: ${JSON.stringify({ text: text.slice(i, i + 14) })}\n\n`);
    }
    frames.push(`event: done\ndata: ${JSON.stringify({ id: 77, tokens_in: 812, tokens_out: Math.round(text.length / 4) })}\n\n`);
  }
  const wire = frames.join('');
  let at = 0;
  const body$ = new ReadableStream({
    async pull(controller) {
      if (signal?.aborted) return controller.error(new DOMException('Aborted', 'AbortError'));
      await wait(28);
      if (at >= wire.length) return controller.close();
      const n = 23 + ((at * 7) % 31);                  // uneven chunks: frames are split mid-line on purpose
      controller.enqueue(enc.encode(wire.slice(at, at + n)));
      at += n;
    },
  });
  return new Response(body$, { status: 200, headers: { 'Content-Type': 'text/event-stream' } });
}
