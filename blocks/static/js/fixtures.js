/* fixtures.js: answers the map's endpoints from /static/fixtures/*.json when the page URL has ?fixtures=1.
 * Loaded only then (api.js imports it on demand). The files are written by scripts/make_fixtures.py in the
 * contract's shapes; this module only routes paths to them and fakes the few writes so every state can be seen:
 *   ?fixtures=1          graph, props (none), block, trace, roadmap, chat and AI status come from here; other paths go to
 *                        the server. The roadmap files hold the whole path (the last goal): a nearer goal is the same
 *                        path cut after its stage, with `next`, `review` and the totals worked out again as the server does.
 *   ?fixtures=1&ai=off   /api/ai/status says unavailable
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

async function graph(track) {
  if (!['sql', 'dsa'].includes(track)) notFound(`No track named ${track}.`);
  const g = await file(`graph-${track}.json`);
  g.open_traces = g.open_traces.filter((t) => !confirmed.has(t.id));
  g.milestones ??= [];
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
  if (id === sample.id) return { ...sample, milestone: noMilestones ? null : sample.milestone ?? null };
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
  return {
    id, code: b.code, track, chapter: b.chapter, chapter_name: chapter?.name ?? '', name: b.name, short: b.short,
    milestone: ms ? { id: ms.id, name: ms.name } : null,
    kind: b.kind, definition: '', motivation: '', cues: [], symptoms: [], level: b.level, effort: b.effort,
    weight: b.weight,
    mastery: { state: b.state, p: b.p, n_pass: b.n_pass, n_fail: b.n_fail, last_ts: b.last_ts },
    props: [], needs, unlocks, related: [], problems: [], evidence: [],
  };
}

/** `next`, `review` and the totals of a path, as blocks/roadmap.py works them out. */
function walk(stages) {
  const path = stages.flatMap((s) => s.blocks);
  const here = path.find((b) => !b.done) ?? null;
  const todo = here ? [...here.problems.learn, ...here.problems.practice].find((p) => p.status !== 'accepted') : null;
  const upto = here ? here.step : path.length + 1;
  return {
    next: here ? {
      block_id: here.id, code: here.code, short: here.short, step: here.step, slug: todo?.slug ?? null, pool: todo?.pool ?? null,
      why: todo ? 'the first block on the path with a recommended problem not solved yet'
        : 'the first block on the path not done yet; it has no problems: read its propositions',
    } : null,
    review: path.filter((b) => b.step < upto && b.state === 'weak').map((b) => b.code).slice(0, 8),
    totals: {
      blocks: path.length,
      problems: path.reduce((n, b) => n + b.problems.learn.length + b.problems.practice.length, 0)
        + stages.reduce((n, s) => n + s.checkpoint.length, 0),
      minutes: stages.reduce((n, s) => n + s.minutes, 0),
      solid: path.filter((b) => b.state === 'solid').length,
      done: path.filter((b) => b.done).length,
    },
  };
}

async function roadmap(track, goal) {
  if (!track) notFound('Say which track: /api/roadmap?track=sql&goal=m2', 400);
  if (!['sql', 'dsa'].includes(track)) notFound(`No such track: ${track}`);
  const full = await file(`roadmap-${track}.json`);
  if (noMilestones || !full.goals.length) {                // one stage: every block, in the order of the path
    const blocks = full.stages.flatMap((s) => s.blocks);
    const checkpoint = full.stages.flatMap((s) => s.checkpoint).slice(0, 5);
    const stage = {
      milestone: { id: '', name: full.track.name, description: '', bar: '', pos: 0, reached: false },
      blocks, checkpoint, minutes: full.stages.reduce((n, s) => n + s.minutes, 0),
      solid: blocks.filter((b) => b.state === 'solid').length, total: blocks.length,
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

export async function handle(method, path, body) {
  const url = new URL(path, location.origin);
  const p = url.pathname;
  let m;
  if (method === 'GET') {
    if (p === '/api/tracks') return ok(await tracks());
    if (p === '/api/graph') return ok(await graph(url.searchParams.get('track')));
    if (p === '/api/props') return ok({ props: [], chains: [] });          // the fixtures carry no propositions graph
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
