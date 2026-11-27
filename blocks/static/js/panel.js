/* panel.js: the "Block" tab. Renders /api/block/{id} for the selected block, or the track overview when
 * nothing is selected. Everything is built with el(): no HTML strings.
 *
 *   ctx: {graph, open: Set, memory: Map (kept between renders), focus: milestone id the map is focused on | null,
 *         onFocus(id): focus the map on that milestone, or leave the focus when it is the one focused,
 *         roadmap: the track's default roadmap, {data: /api/roadmap payload} | {error: sentence} | null (none yet)}
 * On a track with milestones the block shows its milestone and that milestone's bar; the overview starts with the
 * next step on the roadmap (its block and problem, and the way to the roadmap), then a card for the next milestone
 * (or the one in focus), and lists the open blocks of the earliest unreached one first.
 */
import { el, svg, STATE, stateDot, ago, milestoneInfo, milestoneColour, msTag, msBar } from './ui.js';
import { chapterHue } from './map.js';
import { nextProblem } from './roadmap.js';

const KIND = {
  axiom: ['A', 'axiom'],
  definition: ['D', 'definition'],
  derived: ['⊢', 'derived'],
  trap: ['!', 'trap'],
};
const TIERS = [
  ['learn', 'Learn', 'first contact, plain cue'],
  ['practice', 'Practice', 'varied or combined cue'],
  ['cold', 'Cold', 'held back as an unseen test'],
];
const REASON = {
  primary_pass: 'solved', required_pass: 'used in a solve', suspect: 'suspected', confirmed: 'confirmed cause', cleared: 'cleared',
};
const CAP = 40;                 // rows shown per tier before "show all"

const blockHref = (id) => `#/${id.split(':')[0]}/b/${encodeURIComponent(id.split(':').slice(1).join(':'))}`;
const section = (title, count, ...body) => el('section.sec',
  el('h3', title, count != null ? el('span.n', count) : null), ...body);

function masteryBox(d, isOpen) {
  const m = d.mastery ?? { state: 'unseen', p: 0.5, n_pass: 0, n_fail: 0, last_ts: 0 };
  const st = STATE[m.state] ? m.state : 'unseen';
  const seen = st !== 'unseen';
  return el('div.mastery', { dataset: { state: st } },
    el('span.lab', stateDot(st), STATE[st].label),
    el('span.meter', { role: 'meter', 'aria-label': 'Estimated probability the block is held',
      'aria-valuemin': 0, 'aria-valuemax': 1, 'aria-valuenow': seen ? m.p : 0, title: seen ? `p = ${m.p}` : 'no evidence yet' },
    el('i.p', { style: { width: `${seen ? Math.round(m.p * 100) : 0}%` } })),
    el('span.nums', seen ? `p ${Number(m.p).toFixed(2)} · ${m.n_pass}✓ ${m.n_fail}✕` : 'no evidence yet'),
    isOpen ? el('span.open-note', el('i'), 'Open: everything it needs is solid. Ready to learn.') : null,
    seen && m.last_ts ? el('span.open-note', `Last evidence ${ago(m.last_ts)}`) : null);
}

/** ms: {id, index} to show the block's milestone mark at the end of the row */
function linkRow(o, { showKind = true, ms = null } = {}) {
  return el('a.link-row', { href: blockHref(o.id), title: o.name ?? o.short },
    stateDot(o.state ?? 'unseen'),
    el('span.mono', o.code),
    el('span.nm', o.short || o.name),
    el('span.end',
      ms ? msTag(ms.id, ms.index) : null,
      showKind && o.kind ? el('span.kind', { class: o.kind }, o.kind)
        : o.score != null ? el('span.sc', Number(o.score).toFixed(2)) : null),
    o.why ? el('span.why', o.why) : null);
}

const STATUS = { reached: '✓ reached', next: 'next' };

/** The block's milestone under its name: a toggle that focuses the map on it, then its bar as one quiet line
 *  that opens to the whole sentence. Nothing for a track without milestones. */
function milestoneLine(d, ctx) {
  const info = milestoneInfo(ctx.graph);
  const id = d.milestone?.id;
  if (!id) return null;
  const m = info.byId.get(id) ?? { id, name: d.milestone.name ?? id, bar: '' };
  const status = info.status(id);
  return el('div.bp-ms',
    el('button.ms-chip', {
      type: 'button', 'aria-pressed': String(ctx.focus === id), dataset: { focusKey: 'ms-chip' },
      title: `Milestone ${id}: ${m.name}. Focus the map on it (again to show every block).`,
      onclick: () => ctx.onFocus?.(id),
    }, msTag(id, info.pos.get(id) ?? 0), el('span.nm', m.name), STATUS[status] ? el('span.ms-status', STATUS[status]) : null),
    m.bar ? el('details.ms-barline', el('summary', el('span.lab', 'Bar'), ' ', m.bar)) : null);
}

/* Propositions as an ordered list; the chains inside the block are drawn in the left gutter as arcs from each
 * premise to its conclusion. Premises that live in other blocks are links to those blocks. */
function propsSection(d) {
  const props = d.props ?? [];
  if (!props.length) {
    return section('Propositions', null,
      el('p.empty', 'No propositions written for this block yet. The definition and the problem set below are what there is for now.'));
  }
  const local = new Map(props.map((p, i) => [p.id, i]));
  const label = (id) => `p${id.split('/p').pop()}`;
  const chain = svg('svg.chain', { 'aria-hidden': 'true' });
  const rows = props.map((p, i) => {
    const [mark, word] = KIND[p.kind] ?? ['·', p.kind];
    const from = (p.from ?? []).map((id) => {
      if (local.has(id)) return el('span.p', { dataset: { premise: id } }, label(id));
      const [block] = id.split('/');
      return el('a.p', { href: blockHref(block), title: `Premise in ${block.split(':')[1]}: open that block` },
        `${block.split(':')[1]}·${label(id)}`);
    });
    const row = el('li.prop', { class: `k-${p.kind}`, dataset: { id: p.id } },
      el('span.k', `${mark} ${label(p.id)}`, el('small', word)),
      el('span'),
      el('p.t', p.text),
      from.length ? el('div.from', 'from', from, el('span', { 'aria-hidden': 'true' }, '→')) : null,
      p.why ? el('p.why', p.why) : null,
      p.example ? el('pre', p.example) : null);
    const light = (on) => {
      for (const id of p.from ?? []) rows[local.get(id)]?.classList.toggle('premise-on', on);
      for (const path of chain.querySelectorAll(`[data-to="${CSS.escape(p.id)}"]`)) path.classList.toggle('on', on);
    };
    row.addEventListener('pointerenter', () => light(true));
    row.addEventListener('pointerleave', () => light(false));
    return row;
  });
  const ol = el('ol', rows);
  const list = el('div.props', chain, ol);

  const draw = () => {
    if (!list.isConnected) return;
    const base = list.getBoundingClientRect();
    const mid = rows.map((r) => { const b = r.getBoundingClientRect(); return b.top - base.top + Math.min(b.height / 2, 22); });
    const arcs = [];
    props.forEach((p, i) => (p.from ?? []).forEach((id) => { if (local.has(id) && local.get(id) !== i) arcs.push([local.get(id), i, p.id]); }));
    arcs.sort((a, b) => Math.abs(a[1] - a[0]) - Math.abs(b[1] - b[0]));
    const lanes = [];                                         // shortest arcs innermost; a lane holds arcs that do not overlap
    const out = [];
    for (const [a, b, to] of arcs) {
      const [lo, hi] = a < b ? [a, b] : [b, a];
      let lane = lanes.findIndex((spans) => spans.every(([l, h]) => hi <= l || lo >= h));
      if (lane < 0) { lane = lanes.length; lanes.push([]); }
      lanes[lane].push([lo, hi]);
      const x = 30 - Math.min(26, 8 + lane * 6);
      const y1 = mid[a] + 5;
      const y2 = mid[b] - 3;
      out.push(svg('path', { d: `M32 ${y1}H${x + 5}Q${x} ${y1} ${x} ${y1 + Math.sign(y2 - y1) * 5}V${y2 - Math.sign(y2 - y1) * 5}Q${x} ${y2} ${x + 5} ${y2}H27`, dataset: { to } }));
      out.push(svg('path.head', { d: `M32 ${y2}l-6 -3.5v7z`, dataset: { to } }));
    }
    chain.replaceChildren(...out);
  };
  const ro = new ResizeObserver(draw);
  ro.observe(list);
  requestAnimationFrame(draw);
  return section('Propositions', props.length, list);
}

function problemRow(p) {
  return el('a.prob', {
    href: `#/p/${encodeURIComponent(p.slug)}`, class: p.have === false ? 'missing' : null,
    title: [p.cue && `Cue: ${p.cue}`, p.trap && `Punishes: ${p.trap}`, p.have === false && 'The statement is fetched from LeetCode when you open it',
      p.last_ts ? `Last attempt ${ago(p.last_ts)}` : ''].filter(Boolean).join('\n') || p.title,
  },
  stateDot(p.status ?? 'unseen', { accepted: 'Accepted', failed: 'Failed', unseen: 'Not attempted' }[p.status] ?? 'Not attempted'),
  el('span.num', p.num || '–'),
  el('span.ttl', p.title || p.slug),
  p.premium ? el('span.prem', { title: 'LeetCode Premium' }, 'premium') : el('span'),
  el('span.diff', { dataset: { d: p.diff }, title: { E: 'Easy', M: 'Medium', H: 'Hard' }[p.diff] ?? '' }, p.diff ?? ''));
}

function problemList(list) {
  const box = el('div.problems', list.slice(0, CAP).map(problemRow));
  if (list.length <= CAP) return [box];
  const more = el('button.btn.small.more', { type: 'button', onclick: () => {
    box.append(...list.slice(CAP).map(problemRow));
    more.remove();
  } }, `Show all ${list.length}`);
  return [box, more];
}

function problemsSection(d, memory) {
  const primary = (d.problems ?? []).filter((p) => p.role !== 'requires');
  const requires = (d.problems ?? []).filter((p) => p.role === 'requires');
  const out = [];
  if (!primary.length) {
    out.push(section('Problems', null, el('p.empty', 'No problems are labelled with this block yet.')));
  } else {
    const done = primary.filter((p) => p.status === 'accepted').length;
    const tiers = TIERS.map(([tier, name, hint]) => {
      const list = primary.filter((p) => (p.tier || 'practice') === tier);
      if (!list.length) return null;
      const solved = list.filter((p) => p.status === 'accepted').length;
      const key = `tier.${tier}`;
      const details = el('details.tier', { open: memory.get(key) ?? tier !== 'cold' },
        el('summary', name, el('span.hint', hint), el('span.n', `${solved}/${list.length}`)),
        problemList(list));
      details.addEventListener('toggle', () => memory.set(key, details.open));
      return details;
    });
    out.push(section('Problems', `${done}/${primary.length} solved`, tiers));
  }
  if (requires.length) {
    out.push(section('Also used by', requires.length,
      el('p.faint', 'Problems of other blocks whose solution needs this one.'),
      el('div.tier', problemList(requires))));
  }
  return out;
}

function evidenceSection(d) {
  const ev = d.evidence ?? [];
  if (!ev.length) return null;
  return section('Recent evidence', ev.length, el('ul.evidence', ev.map((e) => el('li',
    el('span.sig', { class: e.signal >= 0 ? 'pos' : 'neg' }, `${e.signal >= 0 ? '+' : '−'}${Math.abs(e.signal).toFixed(1)}`),
    el('a.slug', { href: `#/p/${encodeURIComponent(e.slug)}` }, e.slug),
    el('span.why', REASON[e.reason] ?? e.reason),
    el('time', ago(e.ts))))));
}

/** The detail of one block (ctx: see the top of this file). */
export function renderBlock(root, d, ctx) {
  const chapters = ctx.graph?.chapters ?? [];
  const ci = chapters.findIndex((c) => c.id === d.chapter);
  const needs = d.needs ?? [];
  const unlocks = d.unlocks ?? [];
  const symptoms = ctx.graph?.track?.symptoms ?? {};
  const keepOpen = root.querySelector('.ms-barline')?.open && root.querySelector('.bp')?.dataset.id === d.id;
  root.replaceChildren(el('article.bp', { dataset: { id: d.id } },
    el('header.bp-head',
      el('div.line1',
        el('span.code', d.code),
        el('span.ch', { style: { '--ch-h': chapterHue(Math.max(0, ci)) } }, el('i'), d.chapter_name || `Chapter ${d.chapter}`),
        el('span.tag', `level ${d.level}`),
        d.kind === 'foundation' ? el('span.tag', 'foundation') : null,
        el('span.tag', { title: 'Effort, 1 to 5' }, `effort ${d.effort}`)),
      el('h2', d.name),
      milestoneLine(d, ctx)),
    masteryBox(d, ctx.open?.has(d.id)),
    d.definition ? section('Definition', null, el('p.prose', d.definition)) : null,
    d.motivation ? section('Why it exists', null, el('p.prose', d.motivation)) : null,
    d.cues?.length ? section('Cues', null, el('ul.cues', d.cues.map((c) => el('li', c)))) : null,
    d.symptoms?.length ? section('Failures that point here', null,
      el('div.symptoms', d.symptoms.map((s) => el('span.tag.mono', { title: symptoms[s] ?? '' }, s)))) : null,
    propsSection(d),
    section('Builds on', needs.length, needs.length
      ? el('div.links', needs.map((o) => linkRow(o)))
      : el('p.faint', 'Nothing: this block stands on its own. A place to start.')),
    section('Unlocks', unlocks.length, unlocks.length
      ? el('div.links', unlocks.map((o) => linkRow(o)))
      : el('p.faint', 'Nothing is built on this block yet.')),
    d.related?.length ? section('Related', null, el('div.links', d.related.map((o) => linkRow(o, { showKind: false })))) : null,
    problemsSection(d, ctx.memory),
    evidenceSection(d)));
  if (keepOpen) root.querySelector('.ms-barline')?.setAttribute('open', '');      // a refresh keeps the bar open
}

const ORDER = ['solid', 'shaky', 'weak', 'unseen'];

/** The card at the top of the overview: the milestone in focus, else the next one (the last when every one is
 *  reached). Its description, its bar, how its blocks stand, and its open blocks. */
function milestoneCard(g, info, open, ctx) {
  if (!info.has) return null;
  const focused = ctx.focus ? info.byId.get(ctx.focus) : null;
  const m = focused ?? info.next ?? info.list.at(-1);
  const i = info.pos.get(m.id);
  const status = info.status(m.id);
  const mine = open.filter((b) => b.milestone === m.id);
  const waiting = m.blocks - m.solid - mine.length;
  const kicker = focused ? 'Milestone in focus' : info.next ? 'Next milestone' : 'Every milestone reached';
  const msRow = (b) => linkRow({ ...b, kind: null, score: b.weight }, { showKind: false });
  return el('section.sec.ms-card', { style: { '--ms-c': milestoneColour(i) }, 'aria-labelledby': 'ms-card-h' },
    el('h3#ms-card-h', kicker),
    el('div.msc-head',
      el('p.msc-name', msTag(m.id, i), el('b', m.name), STATUS[status] ? el('span.ms-status', STATUS[status]) : null),
      el('button.btn.small', {
        type: 'button', 'aria-pressed': String(ctx.focus === m.id), dataset: { focusKey: 'ms-card-focus' },
        title: 'Step back every block outside this milestone (press again, or Esc, to show every block)',
        onclick: () => ctx.onFocus?.(m.id),
      }, 'Focus the map')),
    m.description ? el('p.msc-desc', m.description) : null,
    m.bar ? el('p.msc-bar', el('span.lab', 'Bar'), ' ', m.bar) : null,
    el('div.msc-progress',
      msBar(m),
      el('p.msc-nums',
        el('span.sr-only', `Of its ${m.blocks} blocks: ${ORDER.map((s) => `${m[s]} ${s}`).join(', ')}.`),
        ORDER.map((s) => el('span', { 'aria-hidden': 'true' }, stateDot(s), el('b', m[s]), ` ${s}`)),
        el('span.faint', { 'aria-hidden': 'true' }, `of ${m.blocks}`))),
    m.reached ? null : mine.length
      ? [el('p.faint', `Open in ${m.id}, ready to learn:`), el('div.links', mine.slice(0, 8).map(msRow)),
        mine.length > 8 ? el('p.faint', `And ${mine.length - 8} more in Open now below.`) : null]
      : el('p.faint', 'None of its blocks is open yet: they wait on blocks of earlier milestones.'),
    !m.reached && mine.length && waiting > 0
      ? el('p.faint', waiting === 1 ? 'One more of its blocks waits on prerequisites.' : `${waiting} more of its blocks wait on prerequisites.`)
      : null);
}

/** The overview's first card: where the default roadmap says you are (its block and its next problem, as links),
 *  weak blocks before it to review, and the way to the roadmap. */
function nextCard(g, ctx) {
  const r = ctx.roadmap;
  if (!r) return null;
  const track = g.track.id;
  const head = (...extra) => el('h3#next-card-h', 'Next step', extra);
  const open = el('a.nc-open', { href: `#/${track}/roadmap` }, 'Open the roadmap', el('span', { 'aria-hidden': 'true' }, ' →'));
  const card = (...body) => el('section.sec.next-card', { 'aria-labelledby': 'next-card-h' }, ...body);
  if (r.error) return card(head(), el('p.faint', `The roadmap could not be loaded: ${r.error}`), open);
  const d = r.data;
  const goal = (d.goals ?? []).find((x) => x.id === d.goal);
  const n = d.next;
  if (!n) {
    return card(head(), el('p.nc-done', goal ? `Every block on the path to ${goal.id} ${goal.name} is done.` : 'Every block of the track is done.'), open);
  }
  const blocks = d.stages.flatMap((s) => s.blocks);
  const b = blocks.find((x) => x.id === n.block_id) ?? { id: n.block_id, code: n.code, short: n.short, state: 'unseen' };
  const p = nextProblem(d);
  const review = (d.review ?? []).map((code) => blocks.find((x) => x.code === code)).filter(Boolean);
  return card(
    head(el('span.n', `step ${n.step} of ${d.totals?.blocks ?? blocks.length}${goal ? ` · to ${goal.id}` : ''}`)),
    el('div.links', linkRow({ id: b.id, code: b.code, short: b.short, name: b.name, state: b.state }, { showKind: false })),
    p ? el('div.problems.nc-prob', problemRow(p))
      : el('p.faint', `${b.code} has no problems to solve: read its propositions.`),
    p?.pool === 'unseen' ? el('p.faint', 'From the unseen pool: one of the block’s held-back problems.') : null,
    review.length ? el('p.nc-review', el('span.lab', 'Review'), ' ',
      review.map((x, i) => [i ? ', ' : null, el('a', { href: `#/${track}/b/${encodeURIComponent(x.code)}`, title: `${x.name}: weak` }, x.code)]),
      ' (weak, before your step)') : null,
    open);
}

/** Nothing selected: the track's goal and the open edge, best first. */
export function renderOverview(root, ctx) {
  const g = ctx.graph;
  if (!g) {
    root.replaceChildren(el('div.bp', el('p.empty', 'Loading the map…')));
    return;
  }
  const info = milestoneInfo(g);
  const stage = (b) => info.pos.get(b.milestone) ?? info.list.length;     // open blocks are never in a reached one
  const open = g.blocks.filter((b) => ctx.open.has(b.id))
    .sort((a, b) => stage(a) - stage(b) || (b.state !== 'unseen') - (a.state !== 'unseen') || b.weight - a.weight || a.level - b.level);
  const traces = g.open_traces ?? [];
  const msOf = (b) => (info.pos.has(b.milestone) ? { id: b.milestone, index: info.pos.get(b.milestone) } : null);
  root.replaceChildren(el('article.bp',
    el('header.bp-head', el('div.line1', el('span.code', g.track.id), `${g.blocks.length} blocks`), el('h2', g.track.name)),
    nextCard(g, ctx),
    milestoneCard(g, info, open, ctx),
    g.track.goal ? section('Goal', null, el('p.goal', g.track.goal)) : null,
    section('Open now', open.length,
      el('p.faint', info.has
        ? 'Blocks whose prerequisites are all solid: your edge. The earliest milestone not reached comes first; within it, started ones, then by weight toward the goal.'
        : 'Blocks whose prerequisites are all solid: your edge. Started ones first, then by weight toward the goal.'),
      open.length ? el('div.links', open.slice(0, 14).map((b) => linkRow({ ...b, kind: null, score: b.weight }, { showKind: false, ms: msOf(b) })))
        : el('p.empty', 'Nothing is open. Every block is either solid or waiting on a prerequisite.')),
    traces.length ? section('Failures to look at', traces.length, el('div.links', traces.map((t) => el('a.link-row', { href: `#/${g.track.id}/t/${t.id}` },
      stateDot('failed'), el('span.mono', `#${t.id}`), el('span.nm', t.slug), el('span.sc', ago(t.ts)))))) : null,
    el('p.faint', 'Select a block on the map to see what it claims, what it stands on and its problems.')));
}

export function renderBlockError(root, message, retry) {
  root.replaceChildren(el('div.bp', el('p.empty', message), retry ? el('div', el('button.btn', { type: 'button', onclick: retry }, 'Try again')) : null));
}
