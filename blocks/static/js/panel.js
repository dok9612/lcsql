/* panel.js: the "Block" tab. Renders /api/block/{id} for the selected block, or the track overview when
 * nothing is selected. Everything is built with el(): no HTML strings.
 *
 *   ctx: {graph, open: Set, memory: Map (kept between renders), focus: milestone id the map is focused on | null,
 *         onFocus(id): focus the map on that milestone, or leave the focus when it is the one focused,
 *         roadmap: the track's default roadmap, {data: /api/roadmap payload} | {error: sentence} | null (none yet),
 *         climb: the /api/climb payload of the track | null (`rungs` name the rungs; `totals` is the track's climb),
 *         prop: the id of the proposition in focus | null,
 *         onFocusProp(id | null): put that proposition in focus, or leave the focus (absent: nothing can be focused)}
 * On a track with milestones the block shows its milestone and that milestone's bar; the overview starts with the
 * next step on the roadmap (its block and problem, and the way to the roadmap), then a card for the next milestone
 * (or the one in focus), the track's climb, and lists the open blocks of the earliest unreached one first.
 *
 * A block is laid out in the order it is used: what to solve next, then a bar that jumps between its parts (Idea,
 * Propositions, Problems, Links, History; it stays at the top and marks the part in view), then the parts. Every
 * proposition lists the problems that turn on it, so a proposition always leads to something to solve.
 *
 * The climb (js/climb.js; every field is optional, a payload without it draws the panel as before): with `d.climb`
 * the first card is the block's climb (how its propositions stand by rung, in a bar and one sentence) and the one
 * thing to do now, for the proposition it serves. Every proposition shows its rung, its own next step, and its
 * ladder behind "How far have I climbed?". The proposition in focus (ctx.prop) shows its ladder open and its next step
 * as the primary action, and the other cards stay as they are; its "Only this one" folds the others to one line each
 * (a button that moves the focus) until "Show every proposition". A problem shows the grade of its latest solve.
 * After a render the keyboard focus goes back to the control with the same data-focus-key (a control that moves the
 * focus hands it to the card it put in focus).
 *
 * What the pointer is on is announced to the map through data attributes that main.js reads: data-point-block on a
 * row that names a block, data-point-prop on a proposition (and on a premise in another block, with its block).
 * main.js marks the row or proposition that matches what the pointer is on in the map with the class `hot`.
 */
import { el, svg, STATE, stateDot, ago, milestoneInfo, milestoneColour, msTag, msBar } from './ui.js';
import { chapterHue } from './map.js';
import { nextProblem } from './roadmap.js';
import { gradeMark } from './grade.js';
import { rungMeter, ladder, climbBar, nextStep, climbCounts } from './climb.js';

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
const REASON = {                 // what a piece of evidence was, in words
  primary_pass: 'solved on your own', hinted_pass: 'solved with a hint', required_pass: 'used in a solve of another block',
  implied_pass: 'used underneath a solve', suspect: 'suspected in a failure', confirmed: 'the cause of a failure',
  cleared: 'cleared of a failure',
};
const words = (slug) => String(slug ?? '').replace(/[-_]+/g, ' ');     // a slug or a tag as something to read
const CAP = 40;                 // rows shown per tier before "show all"
const PROP_CAP = 3;             // problems shown under a proposition before "show all"
const TIER_ORDER = { learn: 0, practice: 1, cold: 2 };

const blockHref = (id) => `#/${id.split(':')[0]}/b/${encodeURIComponent(id.split(':').slice(1).join(':'))}`;
const propLabel = (id) => `p${String(id).split('/p').pop()}`;
/** The first sentence of a proposition, for the one line it folds to. */
const firstSentence = (text) => /^.*?[.!?](?=\s|$)/s.exec(text ?? '')?.[0] ?? text ?? '';
const problemOf = (d, slug) => (slug ? (d.problems ?? []).find((x) => x.slug === slug) ?? null : null);
const section = (title, count, ...body) => el('section.sec',
  el('h3', title, count != null ? el('span.n', count) : null), ...body);

const calm = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
const SPY = typeof CSS !== 'undefined' && CSS.supports('scroll-target-group: auto');   // else an observer marks the part in view

/** A link to a part of the block (its hash names the part's element; the click is taken over by wire(), because
 *  the page's hash belongs to the router). */
function jumpLink(part, ...content) {
  return el('a', { href: `#bp-${part}`, dataset: { jump: part } }, ...content);
}

/** One part of the block: a region the jump bar points at (focusable, so that a jump lands the keyboard there). */
const part = (id, label, ...body) => (body.some((x) => (Array.isArray(x) ? x.some(Boolean) : x))
  ? el(`div.bp-part#bp-${id}`, { tabindex: -1, role: 'group', 'aria-label': label }, ...body) : null);

const wired = new WeakSet();
const spies = new WeakMap();           // root -> IntersectionObserver, where the CSS scroll spy is missing

/** aria-current on the jump bar's links, for what the highlight shows by colour. */
function syncCurrent(root) {
  const links = [...root.querySelectorAll('.bp-nav a')];
  const current = SPY ? links.find((a) => a.matches(':target-current')) : links.find((a) => a.classList.contains('target-current'));
  for (const a of links) {
    if (a === current) a.setAttribute('aria-current', 'true'); else a.removeAttribute('aria-current');
  }
}

/** Once per pane: jumps scroll the pane instead of changing the hash; the bar's current link follows the scroll. */
function wire(root) {
  if (wired.has(root)) return;
  wired.add(root);
  root.addEventListener('click', (e) => {
    const a = e.target.closest?.('a[data-jump]');
    if (!a || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const target = root.querySelector(`#bp-${a.dataset.jump}`);
    if (!target) return;
    e.preventDefault();
    target.scrollIntoView({ block: 'start', behavior: calm() ? 'auto' : 'smooth' });
    target.focus({ preventScroll: true });
  });
  root.addEventListener('scrollend', () => syncCurrent(root));
}

const navSizes = new WeakMap();       // root -> ResizeObserver of its jump bar

/** The jump bar wraps to a second row in a narrow panel: what is scrolled into view must clear its real height. */
function measureNav(root) {
  navSizes.get(root)?.disconnect();
  const nav = root.querySelector('.bp-nav');
  if (!nav) return;
  const set = () => root.style.setProperty('--bp-nav-h', `${nav.offsetHeight}px`);
  const observer = new ResizeObserver(set);
  observer.observe(nav);
  navSizes.set(root, observer);
  set();
}

/** Without scroll-target-group: mark the part that crosses the middle of the pane. */
function spy(root) {
  measureNav(root);
  spies.get(root)?.disconnect();
  spies.delete(root);
  if (SPY) { syncCurrent(root); return; }
  const observer = new IntersectionObserver((entries) => {
    for (const entry of entries) {
      if (!entry.isIntersecting) continue;
      for (const a of root.querySelectorAll('.bp-nav a')) a.classList.toggle('target-current', a.dataset.jump === entry.target.id.slice(3));
      syncCurrent(root);
    }
  }, { root, rootMargin: '-50% 0px -50% 0px', threshold: 0 });
  for (const node of root.querySelectorAll('.bp-part')) observer.observe(node);
  spies.set(root, observer);
}

/** The first thing under a block's name: the problem to solve now. A failed one comes back first; then the
 *  block's own problems in order (learn, practice, then the unseen tests). */
function nextUp(d) {
  const mine = (d.problems ?? []).filter((p) => p.role !== 'requires');
  if (!mine.length) return null;
  const done = mine.filter((p) => p.status === 'accepted').length;
  const failed = mine.find((p) => p.status === 'failed');
  const p = failed ?? mine.find((p) => p.status !== 'accepted');
  const head = (text) => el('h3#next-up-h', text, el('span.n', `${done}/${mine.length} solved`));
  if (!p) {
    return el('section.sec.next-up.done', { 'aria-labelledby': 'next-up-h' }, head('Problems'),
      el('p', 'Every problem of this block is solved. ', jumpLink('problems', 'See them all'), '.'));
  }
  const why = failed ? 'Your last attempt at it failed.'
    : p.tier === 'cold' ? 'An unseen test: the learn and practice problems are solved.'
      : p.tier === 'learn' ? 'First contact: the cue is plain.' : 'Practice: the cue is varied or combined.';
  return el('section.sec.next-up', { 'aria-labelledby': 'next-up-h' },
    head(failed ? 'Try again' : 'Solve next'),
    el('div.problems', problemRow(p)),
    el('p.faint', why, ' ', jumpLink('problems', `All ${mine.length} problems`), '.'));
}

const handoff = new WeakMap();         // root -> {key, at}: the control that takes the keyboard focus next render

/** Ask for proposition `id` (null: none) to be put in focus; the next render gives the keyboard focus to `key`. */
function focusProp(root, ctx, id, key) {
  if (key) handoff.set(root, { key, at: Date.now() });
  ctx.onFocusProp(id);
}

/** With the climb known, the first thing under the mastery box: how the block's propositions stand (a bar and one
 *  sentence), then the one thing to do now and the proposition it serves (whose label puts it in focus). */
function climbCard(root, d, ctx) {
  const c = d.climb;
  const rungs = ctx.climb?.rungs ?? null;
  const props = d.props ?? [];
  const { solo, total, by } = climbCounts(c.dist);
  const testable = Number(c.testable) || total;
  // one answer to "what next": when this block is the step your path is on, the card names the path's problem
  // (the same one as the Continue button); otherwise the next step of its weakest proposition
  const step = ctx.roadmap?.data?.next;
  const viaPath = step?.block_id === d.id && step.slug ? step : null;
  const next = viaPath ? { slug: viaPath.slug, why: viaPath.why ?? '' } : c.next ?? null;
  const serves = viaPath ? problemOf(d, viaPath.slug)?.props?.[0] ?? null : next?.prop ?? null;
  const target = serves ? props.find((p) => p.id === serves) ?? null : null;
  const untested = props.length - testable;
  // the weakest is named only when it stands out: the propositions are not all on one rung, or it slipped
  const uneven = by.filter(Boolean).length > 1 || (target?.climb?.flags ?? []).includes('slipped');
  const weakest = target && uneven ? `; the weakest is ${propLabel(target.id)}` : '';
  const sentence = !testable ? 'No proposition of this block has a problem yet.'
    : (solo ? `${solo} of ${testable} propositions solved on your own${weakest}.`
      : `None of its ${testable} propositions is solved on your own yet${weakest}.`)
      + (untested > 0 ? ` ${untested === 1 ? 'One more has' : `${untested} more have`} no problem yet.` : '');
  // nothing to do now: the proposition that waits the least says when to come back
  const waiting = next ? null : props.filter((p) => p.climb?.wait_until * 1000 > Date.now())
    .sort((a, b) => a.climb.wait_until - b.climb.wait_until)[0] ?? null;
  const forProp = target && (typeof ctx.onFocusProp === 'function'
    ? el('button.linkish', { type: 'button', title: 'Show this proposition in full, with its whole climb',
      onclick: () => focusProp(root, ctx, target.id, `fold:${target.id}`) }, propLabel(target.id))
    : el('b', propLabel(target.id)));
  return el('section.sec.climb-card', { 'aria-labelledby': 'climb-card-h' },
    el('h3#climb-card-h', 'Your climb', testable ? el('span.n', `${solo}/${testable} on your own`) : null),
    climbBar(c.dist, rungs, { testable }),
    el('p.cc-sum', sentence),
    el('div.cc-next',
      el('p.cc-lab', next ? (viaPath ? 'Solve next: the step your path is on' : 'Solve next') : 'Next', target ? [', for ', forProp] : null),
      target ? el('p.cc-prop', firstSentence(target.text)) : null,
      nextStep(next, {
        problem: problemOf(d, next?.slug), rungs, from: target?.climb?.rung,
        waitUntil: waiting?.climb.wait_until ?? 0, target: waiting ? waiting.climb.rung + 1 : null,
      })));
}

function masteryBox(d, isOpen) {
  const m = d.mastery ?? { state: 'unseen', p: 0.5, n_pass: 0, n_fail: 0, last_ts: 0 };
  const st = STATE[m.state] ? m.state : 'unseen';
  const seen = st !== 'unseen';
  return el('div.mastery', { dataset: { state: st } },
    el('span.lab', stateDot(st), STATE[st].label),
    el('span.meter', { role: 'meter', 'aria-label': 'Estimated probability the block is held',
      'aria-valuemin': 0, 'aria-valuemax': 1, 'aria-valuenow': seen ? m.p : 0, title: seen ? `p = ${m.p}` : 'no evidence yet' },
    el('i.p', { style: { width: `${seen ? Math.round(m.p * 100) : 0}%` } })),
    el('span.nums', { title: seen ? `The estimate that this block is held: ${Number(m.p).toFixed(2)} of 1, from ${m.n_pass} pieces of evidence for it and ${m.n_fail} against` : null },
      seen ? `${Math.round(m.p * 100)}% · ${m.n_pass} for, ${m.n_fail} against` : 'no evidence yet'),
    isOpen ? el('span.open-note', el('i'), 'Open: everything it needs is done. Ready to learn.') : null,
    seen && m.last_ts ? el('span.open-note', `Last evidence ${ago(m.last_ts)}`) : null);
}

/** ms: {id, index} to show the block's milestone mark at the end of the row */
function linkRow(o, { showKind = true, ms = null } = {}) {
  return el('a.link-row', { href: blockHref(o.id), title: o.name ?? o.short, dataset: { pointBlock: o.id } },
    stateDot(o.state ?? 'unseen'),
    el('span.mono', o.code),
    el('span.nm', o.short || o.name),
    el('span.end',
      ms ? msTag(ms.id, ms.index) : null,
      showKind && o.kind ? el('span.kind', { class: o.kind }, o.kind)
        : null),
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
    m.bar ? el('details.ms-barline', el('summary', el('span.lab', 'Reached when'), ' ', m.bar)) : null);
}

/** The problems that turn on each proposition of the block: Map(prop id -> [problem]), the block's own problems first
 *  (learn, practice, then the unseen tests), then the problems of other blocks that use it. */
function problemsByProp(d) {
  const by = new Map();
  for (const p of d.problems ?? []) for (const id of p.props ?? []) (by.get(id) ?? by.set(id, []).get(id)).push(p);
  const rank = (p) => (p.role === 'requires' ? 10 : 0) + (TIER_ORDER[p.tier] ?? 1);
  for (const list of by.values()) list.sort((a, b) => rank(a) - rank(b));
  return by;
}

/** Under a proposition: the problems that turn on it (the first few, the rest behind a button; every one when
 *  `all`), or where to practise it when no single problem does. */
function propProblems(d, p, list, { all = false } = {}) {
  if (!list.length) {
    return el('p.prop-none', (d.problems ?? []).some((x) => x.role !== 'requires')
      ? ['No single problem turns on this one. It is used all through ', jumpLink('problems', 'the block’s problems'), '.']
      : 'No problem is labelled with this proposition yet.');
  }
  const solved = list.filter((x) => x.status === 'accepted').length;
  // a cold problem is an unseen test: naming the proposition it turns on would give the test away, so it is only
  // counted here until it has been tried
  const named = list.filter((x) => x.tier !== 'cold' || x.status !== 'unseen');
  const kept = list.length - named.length;
  const keptNote = kept ? el('p.prop-kept', `${named.length ? 'And ' : ''}${kept} unseen ${kept === 1 ? 'test turns' : 'tests turn'} on it too: `
    + 'they stay unnamed until you try them (', jumpLink('problems', 'the block’s unseen tests'), ').') : null;
  const row = (x) => problemRow(x, { home: x.role === 'requires' ? x.home : null });
  const cap = all ? named.length : PROP_CAP;
  const box = el('div.problems', named.slice(0, cap).map(row));
  const more = named.length > cap ? el('button.btn.small.more', { type: 'button', onclick: () => {
    box.append(...named.slice(PROP_CAP).map(row));
    more.remove();
  } }, `Show all ${named.length}`) : null;
  return el('div.prop-probs',
    el('p.pp-head', el('span.lab', 'Practise this'), el('span.n', `${solved}/${list.length} solved`)),
    named.length ? box : null, more, keptNote);
}

/* Propositions as an ordered list; the chains inside the block are drawn in the left gutter as arcs from each
 * premise to its conclusion. Premises that live in other blocks are links to those blocks. Each one shows its rung
 * and its next step, then the problems that turn on it, and its whole ladder behind a disclosure. The one in focus
 * is marked (main.js: `picked`, brought into view) and shows its ladder open, its next step as the primary action and
 * every problem; the others stay as they are, unless the learner asks for "Only this one": then they fold to a line
 * each that moves the focus to them, until "Show every proposition" (remembered while the block is open). */
function propsSection(root, d, ctx) {
  const props = d.props ?? [];
  if (!props.length) {
    return section('Propositions', null,
      el('p.empty', 'No propositions written for this block yet. The definition and the problem set below are what there is for now.'));
  }
  const turns = problemsByProp(d);
  const local = new Map(props.map((p, i) => [p.id, i]));
  const label = propLabel;
  const rungs = ctx.climb?.rungs ?? null;
  const flags = ctx.climb?.flags ?? null;
  const memory = ctx.memory ?? new Map();
  const canFocus = typeof ctx.onFocusProp === 'function';
  const focus = ctx.prop && local.has(ctx.prop) ? ctx.prop : null;
  const fold = !!focus && canFocus && folds.get(root) === d.id;
  const chain = svg('svg.chain', { 'aria-hidden': 'true' });
  const rows = props.map((p, i) => {
    const [mark, word] = KIND[p.kind] ?? ['·', p.kind];
    const mine = turns.get(p.id) ?? [];
    const c = p.climb ?? null;
    const kind = el('span.k', `${mark} ${label(p.id)}`, ' ', el('small', word));
    let row;
    if (fold && p.id !== focus) {
      row = el('li.prop.folded', { class: `k-${p.kind}`, dataset: { id: p.id, pointProp: p.id } },
        el('button.prop-line', { type: 'button', dataset: { focusKey: `prop:${p.id}` },
          title: 'Show this proposition in full', onclick: () => focusProp(root, ctx, p.id, `fold:${p.id}`) },
        // the spaces keep the words apart in the button's name
        kind, ' ', el('span.pl-t', firstSentence(p.text)), ' ', rungMeter(c, rungs, { flags })));
    } else {
      const focused = p.id === focus;
      const from = (p.from ?? []).map((id) => {
        if (local.has(id)) return el('span.p', { dataset: { premise: id } }, label(id));
        const [block] = id.split('/');
        return el('a.p', { href: blockHref(block), title: `Premise in ${block.split(':')[1]}: open that block`,
          dataset: { pointBlock: block, pointProp: id } }, `${block.split(':')[1]}·${label(id)}`);
      });
      // the card in focus says so in words, with its two controls; any other card offers to be put in focus
      const focusBar = canFocus && focused ? el('div.prop-focusbar',
        el('span.lab', 'In focus'),
        el('span.pf-tools',
          el('button.btn.small.prop-fold', { type: 'button', dataset: { focusKey: `fold:${p.id}` },
            title: fold ? 'Unfold the other propositions' : 'Fold the other propositions to one line each',
            onclick: () => setFold(root, d, ctx, !fold, p.id) }, fold ? 'Show every proposition' : 'Only this one'),
          el('button.btn.small.ghost.prop-leave', { type: 'button', dataset: { focusKey: `leave:${p.id}` },
            'aria-label': `Leave the focus on ${label(p.id)}`, title: 'Leave the focus',
            onclick: () => focusProp(root, ctx, null, `prop:${p.id}`) },
          el('span', { 'aria-hidden': 'true' }, '×')))) : null;
      const controls = canFocus && !focused ? el('button.btn.small.ghost.prop-focus', {
        type: 'button', dataset: { focusKey: `prop:${p.id}` },
        title: 'Put this proposition in focus: its whole climb, its next step, every problem',
        onclick: () => focusProp(root, ctx, p.id, `fold:${p.id}`),
      }, 'Focus', el('span.sr-only', ` on ${label(p.id)}`)) : null;
      const step = c && mine.length ? nextStep(c.next, {
        waitUntil: c.wait_until, problem: problemOf(d, c.next?.slug), rungs,
        from: c.rung, target: c.rung + 1, compact: !focused,
      }) : null;
      const steps = c ? ladder(c, rungs) : null;
      let climbed = null;
      if (steps && focused) {
        climbed = el('div.prop-climb', el('p.pp-head', el('span.lab', 'How far you have climbed'),
          el('span.n', `rung ${c.rung ?? 0} of 5`)), steps);
      } else if (steps) {
        const memo = `ladder.${p.id}`;
        climbed = el('details.prop-ladder', { open: memory.get(memo) ?? false },
          el('summary', 'How far have I climbed?'), steps);
        climbed.addEventListener('toggle', () => memory.set(memo, climbed.open));
      }
      row = el('li.prop', { class: [`k-${p.kind}`, focused ? 'focused' : null],
        dataset: { id: p.id, pointProp: p.id } },
        focusBar,
        kind,
        el('div.prop-end',
          c ? rungMeter(c, rungs, { flags })
            : mine.length ? el('span.pn', { title: 'Problems that turn on this proposition' },
              `${mine.filter((x) => x.status === 'accepted').length}/${mine.length} problems`) : null,
          controls),
        el('p.t', p.text),
        from.length ? el('div.from', 'from', from, el('span', { 'aria-hidden': 'true' }, '→')) : null,
        p.why ? el('p.why', p.why) : null,
        p.example ? el('pre', p.example) : null,
        focused && step ? el('div.prop-next', el('p.pp-head', el('span.lab', 'Solve next')), step) : step,
        focused ? climbed : null,
        propProblems(d, p, mine, { all: focused }),
        focused ? null : climbed);
    }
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
  return section('Propositions', props.length,
    el('p.faint', fold
      ? `Only ${label(focus)} in full; the others are folded to one line each. Choose one to move to it.`
      : 'One step at a time, each from the ones before it. Under each: the problems that turn on it.'), list);
}

const folds = new WeakMap();           // root -> id of the block whose other propositions are folded ("Only this one")

/** "Only this one" (on) or "Show every proposition" (off) on the card of `id`: drawn again at once, that card kept
 *  where it is on screen and the keyboard focus kept on the toggle. */
function setFold(root, d, ctx, on, id) {
  const at = (node) => node?.getBoundingClientRect().top ?? null;
  const before = at(root.querySelector(`.prop[data-id="${CSS.escape(id)}"]`));
  if (on) folds.set(root, d.id); else folds.delete(root);
  handoff.set(root, { key: `fold:${id}`, at: Date.now() });
  renderBlock(root, d, ctx);
  const card = root.querySelector(`.prop[data-id="${CSS.escape(id)}"]`);
  const after = at(card);
  if (before != null && after != null) root.scrollTop += after - before;
  const bar = card?.querySelector('.prop-focusbar')?.getBoundingClientRect();
  const pane = root.getBoundingClientRect();
  if (bar && (bar.top < pane.top + 46 || bar.bottom > pane.bottom)) {      // the toggle stays in sight
    card.scrollIntoView({ block: 'start' });
  }
}

/** home: the code of the block the problem belongs to, shown when it is not the block on screen. The mark at the
 *  start is the grade of its latest solve (grade.js), or its status when it has no grade. */
function problemRow(p, { home = null } = {}) {
  return el('a.prob', {
    href: `#/p/${encodeURIComponent(p.slug)}`, class: p.have === false ? 'missing' : null,
    title: [p.cue && `Cue: ${p.cue}`, p.trap && `Punishes: ${p.trap}`, p.have === false && 'The statement is fetched from LeetCode when you open it',
      p.solved_ts ? `Last solved ${ago(p.solved_ts)}` : '',
      p.last_ts ? `Last attempt ${ago(p.last_ts)}` : ''].filter(Boolean).join('\n') || p.title,
  },
  gradeMark(p.grade) ?? stateDot(p.status ?? 'unseen',
    { accepted: 'Accepted', failed: 'Failed', unseen: 'Not attempted' }[p.status] ?? 'Not attempted'),
  el('span.num', p.num || '–'),
  el('span.ttl', p.title || p.slug),
  home ? el('span.home', { title: `A problem of ${home} that uses this block` }, home)
    : p.premium ? el('span.prem', { title: 'LeetCode Premium' }, 'premium') : el('span'),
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
    el('a.slug', { href: `#/p/${encodeURIComponent(e.slug)}`, title: e.slug }, words(e.slug)),
    el('span.why', REASON[e.reason] ?? words(e.reason)),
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
  const own = (d.problems ?? []).filter((p) => p.role !== 'requires');
  const solved = own.filter((p) => p.status === 'accepted').length;
  const count = (n) => (n ? el('span.n', n) : null);
  if (folds.get(root) !== d.id) folds.delete(root);         // "Only this one" lasts while its block is open
  const pending = handoff.get(root);
  handoff.delete(root);
  const active = root.contains(document.activeElement) ? document.activeElement.dataset?.focusKey : null;
  const key = pending && Date.now() - pending.at < 3000 ? pending.key : active;
  wire(root);
  root.replaceChildren(el('article.bp', { dataset: { id: d.id } },
    el('header.bp-head',
      el('div.line1',
        el('span.code', d.code),
        d.short && d.short !== d.name ? el('span.short', { title: 'Its short name: the label it carries on the map' }, d.short) : null,
        el('span.ch', { style: { '--ch-h': chapterHue(Math.max(0, ci)) } }, el('i'), d.chapter_name || `Chapter ${d.chapter}`),
        el('span.tag', `level ${d.level}`),
        d.kind === 'foundation' ? el('span.tag', 'foundation') : null,
        el('span.tag', { title: 'Effort, 1 to 5' }, `effort ${d.effort}`)),
      el('h2', d.name),
      milestoneLine(d, ctx)),
    masteryBox(d, ctx.open?.has(d.id)),
    d.climb ? climbCard(root, d, ctx) : nextUp(d),
    el('nav.bp-nav', { 'aria-label': 'Parts of this block' },
      jumpLink('idea', 'Idea'),
      jumpLink('props', 'Propositions', count(d.props?.length)),
      jumpLink('problems', 'Problems', own.length ? el('span.n', `${solved}/${own.length}`) : null),
      jumpLink('links', 'Links', count(needs.length + unlocks.length)),
      d.evidence?.length ? jumpLink('history', 'History') : null),
    part('idea', 'Idea',
      d.definition ? section('Definition', null, el('p.prose', d.definition)) : null,
      d.motivation ? section('Why it exists', null, el('p.prose', d.motivation)) : null,
      d.cues?.length ? section('Cues', null, el('ul.cues', d.cues.map((c) => el('li', c)))) : null,
      d.symptoms?.length ? section('Failures that point here', null,
        el('ul.symptom-list', d.symptoms.map((s) => el('li', el('b', words(s)), symptoms[s] ? `: ${symptoms[s]}` : null)))) : null),
    part('props', 'Propositions', propsSection(root, d, ctx)),
    part('problems', 'Problems', problemsSection(d, ctx.memory)),
    part('links', 'Links',
      section('Builds on', needs.length, needs.length
        ? el('div.links', needs.map((o) => linkRow(o)))
        : el('p.faint', 'Nothing: this block stands on its own. A place to start.')),
      section('Unlocks', unlocks.length, unlocks.length
        ? el('div.links', unlocks.map((o) => linkRow(o)))
        : el('p.faint', 'Nothing is built on this block yet.')),
      d.related?.length ? section('Related', null, el('div.links', d.related.map((o) => linkRow(o, { showKind: false })))) : null),
    part('history', 'History', evidenceSection(d))));
  spy(root);
  if (keepOpen) root.querySelector('.ms-barline')?.setAttribute('open', '');      // a refresh keeps the bar open
  if (key) root.querySelector(`[data-focus-key="${CSS.escape(key)}"]`)?.focus({ preventScroll: true });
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
  const waiting = m.blocks - (m.done ?? m.solid) - mine.length;
  const kicker = focused ? 'Milestone in focus' : info.next ? 'Next milestone' : 'Every milestone reached';
  const msRow = (b) => linkRow({ ...b, kind: null }, { showKind: false });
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
    m.bar ? el('p.msc-bar', el('span.lab', 'Reached when'), ' ', m.bar) : null,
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
  const open = el('a.nc-open', { href: `#/${track}/roadmap` }, 'Open your path', el('span', { 'aria-hidden': 'true' }, ' →'));
  const card = (...body) => el('section.sec.next-card', { 'aria-labelledby': 'next-card-h' }, ...body);
  if (r.error) return card(head(), el('p.faint', `Your path could not be loaded: ${r.error}`), open);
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

/** The overview's climb: how the track's propositions stand by rung (a bar and one sentence). Nothing without
 *  ctx.climb. */
function climbOverview(ctx) {
  const t = ctx.climb?.totals;
  if (!t) return null;
  const { solo, total } = climbCounts(t.dist);
  const testable = Number(t.testable) || total;
  return el('section.sec.climb-card.track-climb', { 'aria-labelledby': 'climb-track-h' },
    el('h3#climb-track-h', 'Your climb', testable ? el('span.n', `${solo}/${testable} on your own`) : null),
    climbBar(t.dist, ctx.climb.rungs ?? null, { testable }),
    el('p.cc-sum', testable
      ? `${solo} of the track’s ${testable} propositions solved on your own; `
        + 'select a block to see what to solve next in it.'
      : 'No proposition of this track has a problem yet.'));
}

/** Nothing selected: the track's goal and the open edge, best first. */
export function renderOverview(root, ctx) {
  const g = ctx.graph;
  folds.delete(root);
  if (!g) {
    root.replaceChildren(el('div.bp', el('p.empty', 'Loading the map…')));
    return;
  }
  const info = milestoneInfo(g);
  const stage = (b) => info.pos.get(b.milestone) ?? info.list.length;     // open blocks are never in a reached one
  const step = new Map((ctx.roadmap?.data?.stages ?? []).flatMap((st) => st.blocks).map((b) => [b.id, b.step]));
  const far = Number.MAX_SAFE_INTEGER;                                   // not on the path to the goal: after it
  const open = g.blocks.filter((b) => ctx.open.has(b.id))
    .sort((a, b) => (step.get(a.id) ?? far) - (step.get(b.id) ?? far) || stage(a) - stage(b)
      || (b.state !== 'unseen') - (a.state !== 'unseen') || b.weight - a.weight || a.level - b.level);
  const traces = g.open_traces ?? [];
  const msOf = (b) => (info.pos.has(b.milestone) ? { id: b.milestone, index: info.pos.get(b.milestone) } : null);
  root.replaceChildren(el('article.bp',
    el('header.bp-head', el('div.line1', el('span.code', g.track.id), `${g.blocks.length} blocks`), el('h2', g.track.name)),
    nextCard(g, ctx),
    milestoneCard(g, info, open, ctx),
    g.track.goal ? section('Goal', null, el('p.goal', g.track.goal)) : null,
    climbOverview(ctx),
    section('Open now', open.length,
      el('p.faint', 'Blocks you can start now: everything they need is done. In the order of your path.'),
      open.length ? el('div.links', open.slice(0, 14).map((b) => linkRow({ ...b, kind: null }, { showKind: false, ms: msOf(b) })))
        : el('p.empty', 'Nothing is open. Every block is either solid or waiting on a prerequisite.')),
    traces.length ? section('Failures to look at', traces.length, el('div.links', traces.map((t) => el('a.link-row', { href: `#/${g.track.id}/t/${t.id}` },
      stateDot('failed'), el('span.mono', `#${t.id}`), el('span.nm', { title: t.slug }, words(t.slug)), el('span.sc', ago(t.ts)))))) : null,
    el('p.faint', 'Select a block on the map to see what it claims, what it stands on and its problems.')));
}

export function renderBlockError(root, message, retry) {
  root.replaceChildren(el('div.bp', el('p.empty', message), retry ? el('div', el('button.btn', { type: 'button', onclick: retry }, 'Try again')) : null));
}
