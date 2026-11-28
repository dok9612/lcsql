/* roadmap.js: the Path page (#/<track>/roadmap and #/<track>/roadmap/<goal>), the page the app opens on. It answers,
 * in this order: what to do now, why that, how far along you are, what comes after. From /api/roadmap
 * (docs/CONTRACT.md section 10), with the climb (/api/climb) and what to solve again (/api/journey `again`) when the
 * caller has them. Owner: path.
 *
 * Held at the top while the page scrolls: the goals as tabs (each a link to its own path: its name, ✓ once reached,
 * "your next goal" on the one the server picks by default) and "Show on map". Then, headings in order:
 *   h1 "Your <track> path"
 *   h2 Now: the next problem as the one primary action, its step and block, one sentence of why; under it (h3) up to
 *      three problems to solve again (slipped first, then due) with their reasons, and a link to the Journey page.
 *   h2 Steps to <goal>: how far along (blocks done as a native progress bar, how far the propositions have climbed,
 *      the time left, clearly a rough guess, weak blocks to look at again); then one disclosure per stage (h3): its
 *      milestone, what reaching it takes, one row per block in step order, and its checkpoint (h4): unseen problems
 *      listed without their blocks, on purpose.
 * A block row: its step and its code and name as a heading (h4; the name shows the block in the side panel), one
 * status in the app's words (Unseen, Weak, Shaky, Solid) and, when it has evidence but is not solid, why in one sentence
 * (`state_why`), how far it has climbed (a stacked bar by rung with its text), its learn and practice problems with
 * their grade marks. A done row recedes to two quiet lines; the row you are on carries "You are here" (the next step
 * itself is named once, in Now); the rows ahead stay plain. Cold problems are never shown under a block: only counted.
 * What "done" means is the server's (`isDone` reads it, the one place).
 *
 * Long paths stay fast: the stage you are in is built at once; the others (the done ones before it, the ones ahead)
 * start collapsed and are built afterwards in idle slices, hidden until found (find in page still reaches them where
 * the browser supports it); expanding a stage that is not built yet builds it at once.
 *
 *   createRoadmap(host, hooks) -> view          host: the scroll container (section#roadmap-view)
 *     hooks: onPick(blockId)      a block was chosen: show it in the side panel (the path stays)
 *            onShowOnMap()        the "Show on map" button
 *            goalHref(goalId)     the hash of a goal's path
 *     view.show(data, {selected, chapters: Map(chapter id -> index), scroll: 'here' | 'keep' | <px>, climb, again})
 *         Draw a payload. scroll 'here' opens on Now (the top); 'keep' stays where it is; a number is a scrollTop.
 *         climb: the /api/climb payload of the track, or null (no bars). again: /api/journey's `again` list, or null
 *         (no "Solve again"). Left out, each keeps what the last show of the same track gave.
 *         The same payload again only restores the selection and the scroll (each when given), unless climb or again
 *         changed: then the page is drawn again where it is. So a caller can show the path at once and show it again
 *         with `again` (or `climb`) when that arrives: view.show(data, {again}).
 *     view.busy(trackId, name)    a payload is on its way: the one shown dims, or the page says what is loading
 *     view.message(text, actions) a sentence (an error) in place of the path; the goals row stays
 *     view.setSelected(id)        mark the block shown in the side panel
 *     view.reveal(id, {focus}) -> bool   scroll a block's row into view (opening its stage); false when not on the path
 *     view.focusHere()            move the keyboard focus to Now's primary action (else the title)
 *     view.data                   the payload shown (null while a message is)
 *
 *   nextProblem(data) -> problem | null    the problem `next.slug` names, with its number, title, status and pool
 *                                          (from its block's list, else from `next` itself)
 *   problemLink(p, {next, compact}) -> <a> a link to the problem's workspace (#/p/<slug>): its grade mark (else its
 *                                          status), number, title, difficulty (`next` only adds the class .next)
 *   defaultGoal(goals) -> id | null        the goal the server picks when none is asked for
 *   hours(minutes) -> '12 h' | '55 min'
 */
import { el, fill, STATE, stateDot, msTag, milestoneColour } from './ui.js';
import { chapterHue } from './map.js';
import { gradeMark, gradeLabel } from './grade.js';

const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const MINUTES = { E: 15, M: 30, H: 45 };            // blocks/roadmap.py MINUTES: only for a payload without minutes_left
const STATUS = { accepted: 'Accepted', failed: 'Failed', unseen: 'Not tried yet' };
const SOLVES = new Set(['clean', 'self_fixed', 'hint']);
const ESTIMATE = 'A rough guess: 15, 30 or 45 minutes a problem (Easy, Medium, Hard), plus 10 minutes to read a block.';
const AGAIN_SHOWN = 3;
const FLAG_SIGN = { slipped: '↓', due: '◷' };     // the signs climb.js gives the flags; the words come from the server

const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
/** Wait for an idle moment (a slice of background work), or a frame where requestIdleCallback is missing. */
const idle = () => new Promise((resolve) => {
  if (typeof requestIdleCallback === 'function') requestIdleCallback(() => resolve(), { timeout: 150 });
  else setTimeout(resolve, 16);
});
const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : '');
/** A server sentence as one sentence: a capital first, a full stop last (older payloads sent neither). */
const sentence = (s) => { const t = capital(String(s ?? '').trim()); return t && !/[.!?]$/.test(t) ? `${t}.` : t; };
/** Solved: graded as a solve, or (not graded yet) accepted. A grade of `fail` never solves it. */
const solved = (p) => (p?.grade ? SOLVES.has(p.grade) : p?.status === 'accepted');
const daysAgo = (n) => (n == null || !Number.isFinite(Number(n)) ? ''
  : Number(n) < 1 ? 'today' : Number(n) < 2 ? 'yesterday' : `${Math.round(Number(n))} days ago`);
const numTitle = (p) => `${p.num ? `${p.num}. ` : ''}${p.title || p.slug}`;
/* What "done" means on the path is decided by the server (blocks/roadmap.py `_done`, now: the block is solid); this is
   the one place the page reads it. */
const isDone = (b) => b?.done === true;
/** "4 of 10 blocks solid", or, when done is not the same as solid, "5 of 10 blocks done" and how many are solid. */
const doneWords = (done, solid, n) => (solid == null || solid === done ? [`${done}`, ` of ${n} blocks solid`]
  : [`${done}`, ` of ${n} blocks done`, ` · ${solid} of them solid`]);

/** The minutes still to go on a stage: the server's `minutes_left`, else worked out from the blocks not done. */
function stageLeft(s) {
  if (Number.isFinite(s.minutes_left)) return s.minutes_left;
  return s.blocks.filter((b) => !isDone(b)).reduce((m, b) => m + b.minutes, 0)
    + (s.checkpoint ?? []).filter((p) => !solved(p)).reduce((m, p) => m + (MINUTES[p.diff] ?? 30), 0);
}

const rungName = (rungs, i) => (Array.isArray(rungs) ? rungs.find((r) => Number(r.id) === i)?.name : null) || `Rung ${i}`;
const rungTest = (rungs, i) => (Array.isArray(rungs) ? rungs.find((r) => Number(r.id) === i)?.test : null) || '';

/**
 * How far some propositions have climbed: c {dist: [n0..n5], testable}. A thin stacked bar, highest rung first, what
 * no solve has reached yet the empty track (the order climb.js draws it in), and its text equivalent: the rungs that
 * have any, with their counts. compact: the bar alone, its words as its accessible name. null when nothing is testable.
 */
function climbView(c, rungs, { compact = false, what = 'propositions' } = {}) {
  const by = [0, 1, 2, 3, 4, 5].map((i) => Math.max(0, Math.round(Number(c?.dist?.[i]) || 0)));
  const reached = by.slice(1).reduce((a, n) => a + n, 0);
  const all = Math.max(reached + by[0], Number(c?.testable) || 0);
  if (!all) return null;
  const parts = [...[5, 4, 3, 2, 1].filter((i) => by[i]).map((i) => [i, by[i]]), ...(all > reached ? [[0, all - reached]] : [])];
  const words = parts.map(([i, n]) => `${n} ${rungName(rungs, i)}`).join(', ');
  const bar = el('span.pa-bar', { 'aria-hidden': 'true' },
    parts.map(([i, n]) => el('i', { dataset: { rung: i }, style: { 'flex-grow': n } })));
  if (compact) {
    return el('span.pa-climb.compact', { role: 'img', 'aria-label': `Climb of its ${all} ${what}: ${words}`, title: `Climb: ${words}` }, bar);
  }
  return el('span.pa-climb', bar,
    el('span.pa-climb-t', el('span.sr-only', `Climb of its ${all} ${what}: `),
      parts.map(([i, n], k) => el('span.pa-rung', { dataset: { rung: i }, title: rungTest(rungs, i) ? `${rungName(rungs, i)}: ${rungTest(rungs, i)}` : null },
        k ? el('span.sr-only', ', ') : null, el('i', { 'aria-hidden': 'true' }), el('b', n), ' ', rungName(rungs, i)))));
}

export function hours(minutes) {
  const m = Math.max(0, Math.round(Number(minutes) || 0));
  return m >= 90 ? `${Math.round(m / 60)} h` : `${m} min`;
}

export function defaultGoal(goals = []) {
  return (goals.find((g) => !g.reached) ?? goals.at(-1))?.id ?? null;
}

function blockOf(d, id) {
  for (const s of d?.stages ?? []) for (const b of s.blocks) if (b.id === id) return b;
  return null;
}

export function nextProblem(d) {
  const n = d?.next;
  if (!n?.slug) return null;
  const b = blockOf(d, n.block_id);
  const p = b && [...b.problems.learn, ...b.problems.practice].find((x) => x.slug === n.slug);
  if (p) return p;                                         // a problem of the block beyond the listed ones
  return { slug: n.slug, num: n.num ?? 0, title: n.title || '', diff: n.diff, premium: n.premium ?? 0,
    status: n.status ?? null, grade: n.grade ?? '', pool: n.pool ?? null };
}

export function problemLink(p, { next = false, compact = false } = {}) {
  const status = p.status ?? null;
  const grade = gradeLabel(p.grade) ? p.grade : '';
  const how = grade ? gradeLabel(grade) : status ? STATUS[status] ?? status : null;
  return el('a.rm-prob', {
    href: `#/p/${encodeURIComponent(p.slug)}`,
    class: [next ? 'next' : null, compact ? 'compact' : null, solved(p) ? 'solved' : null],
    title: [numTitle(p), DIFF[p.diff], p.premium ? 'LeetCode Premium' : null, how].filter(Boolean).join(' · '),
  },
  // the grade of the latest solve says more than its verdict; without one (an older solve), the verdict
  grade ? gradeMark(grade) : status ? stateDot(status, STATUS[status] ?? status) : null,
  p.num ? el('span.num', p.num) : null,
  el('span.ttl', p.title || p.slug),
  p.premium && !compact ? el('span.prem', 'premium') : null,
  el('span.diff', { dataset: { d: p.diff }, 'aria-hidden': 'true' }, p.diff ?? ''),
  DIFF[p.diff] ? el('span.sr-only', `, ${DIFF[p.diff]}`) : null);
}

export function createRoadmap(host, hooks = {}) {
  const title = el('h1.rm-title#rm-title', { tabindex: '-1' }, 'Your path');
  const mapButton = el('button.btn', {
    type: 'button', title: 'Draw this path on the map: numbered steps, a line through them, everything else stepped back',
    onclick: () => hooks.onShowOnMap?.(),
  }, 'Show on map');
  const goalsNav = el('nav.rm-goals', { 'aria-label': 'Goals' });
  const top = el('header.rm-top', el('div.rm-in', el('div.rm-row', goalsNav, el('span.rm-grow'), mapButton)));
  const head = el('div.pa-head.rm-in', title);
  const body = el('div.rm-body.rm-in');
  host.replaceChildren(top, head, body);
  // the held header never covers what keyboard focus or a scroll brings into view
  new ResizeObserver(() => { host.style.scrollPaddingTop = `${top.offsetHeight + 10}px`; }).observe(top);

  let data = null;
  let selected = null;
  let chapters = new Map();
  let climb = null;               // the /api/climb payload drawn with it, or null
  let again = null;               // /api/journey `again`, or null
  let token = 0;
  let stages = [];                // [{s, i, key, section, toggle, body, inner, built, open}]
  let rows = new Map();           // block id -> li
  const choice = new Map();       // `${track}|${milestone id}` -> open, as the learner left it (this page session)

  /* ── the goals ── */

  function renderTop(d) {
    title.textContent = `Your ${d.track?.name ?? ''} path`.replace(/\s+/g, ' ');
    const goals = d.goals ?? [];
    const def = defaultGoal(goals);
    const focused = goalsNav.contains(document.activeElement) ? document.activeElement.dataset.goal : null;
    goalsNav.hidden = !goals.length;
    goalsNav.replaceChildren(...goals.map((g, i) => {
      const next = g.id === def && !g.reached;
      return el('a.rm-goal', {
        href: hooks.goalHref?.(g.id) ?? '#', dataset: { goal: g.id }, 'aria-current': g.id === d.goal ? 'page' : null,
        'aria-label': `${g.id} ${g.name}${g.reached ? ', reached' : ''}${next ? ', your next goal' : ''}`,
        title: g.bar ? `${g.id} ${g.name}. Reached when: ${g.bar}` : `${g.id} ${g.name}`,
      },
      el('span.rm-g1', msTag(g.id, i),
        g.reached ? el('span.rm-greached', '✓ reached') : next ? el('span.rm-gnext', 'your next goal') : null),
      el('span.rm-g2', g.name));
    }));
    if (focused) goalsNav.querySelector(`[data-goal="${CSS.escape(focused)}"]`)?.focus({ preventScroll: true });
  }

  /* ── now: what to do, why, what to solve again ── */

  function renderNow(d) {
    if (!d.personal) return null;
    const here = d.next ? blockOf(d, d.next.block_id) : null;
    const n = d.totals?.blocks ?? 0;
    const p = nextProblem(d);
    let main;
    if (here) {
      const go = p
        ? el('a.btn.primary.pa-go', { href: `#/p/${encodeURIComponent(p.slug)}`, 'aria-describedby': 'pa-where pa-why' },
          el('span.pa-go-verb', 'Solve'), ' ',
          el('span.pa-go-t', numTitle(p)), ' ',
          el('span.pa-go-meta', [DIFF[p.diff], p.premium ? 'premium' : null].filter(Boolean).join(' · ') || null),
          el('span.pa-go-arrow', { 'aria-hidden': 'true' }, '→'))
        : el('button.btn.primary.pa-go', { type: 'button', 'aria-describedby': 'pa-where pa-why', onclick: () => hooks.onPick?.(here.id) },
          el('span.pa-go-verb', 'Read'), ' ', el('span.pa-go-t', `${here.code} ${here.short}`), ' ',
          el('span.pa-go-meta', 'in the side panel'));
      main = [
        el('p#pa-where.pa-where',
          el('span', `Step ${here.step} of ${n}`), ' ', el('span.pa-sep', { 'aria-hidden': 'true' }, '·'), ' ',
          el('button.pa-blk', { type: 'button', title: `${here.name}. Show it in the side panel`, onclick: () => hooks.onPick?.(here.id) },
            el('span.pa-code', here.code), ' ', here.short), ' ',
          el('button.pa-find', { type: 'button', onclick: () => reveal(here.id, { focus: true }) }, `Show step ${here.step} below`)),
        go,
        d.next.why ? el('p#pa-why.pa-why', el('span.pa-lab', 'Why this'), ' ', sentence(d.next.why)) : null,
      ];
    } else {
      const goals = d.goals ?? [];
      const at = goals.findIndex((g) => g.id === d.goal);
      const later = at >= 0 ? goals.slice(at + 1).find((g) => !g.reached) : null;
      const cps = d.stages.flatMap((s) => s.checkpoint ?? []);
      const left = cps.filter((x) => !solved(x)).length;
      main = [
        el('p.pa-alldone', el('span.pa-tick', { 'aria-hidden': 'true' }, '✓'),
          !n ? ' This path has no blocks yet.' : d.totals?.solid === d.totals?.done ? ' Every block on this path is solid.' : ' Every block on this path is done.'),
        left ? el('p.pa-why', `${left} checkpoint ${left === 1 ? 'problem is' : 'problems are'} left: solve them cold, as in an interview.`) : null,
        el('div.pa-actions',
          left ? el('button.btn.primary', { type: 'button', onclick: () => revealCheckpoint() }, 'Go to the checkpoint') : null,
          later ? el('a.btn', { class: left ? null : 'primary', href: hooks.goalHref?.(later.id) ?? '#' }, `Go on to ${later.id} ${later.name}`) : null),
      ];
    }
    return el('div.pa-now',                                  // its heading names it (no landmark of its own)
      el('h2#pa-now-h.pa-kicker', 'Now'),
      main,
      againList(d, p));
  }

  /** Up to three problems to solve again (slipped first, then due), each with its reason; the rest on the Journey. */
  function againList(d, p) {
    if (!Array.isArray(again) || !again.length) return null;
    const rank = { slipped: 0, due: 1 };
    const list = again.filter((a) => a.flag in rank && a.slug !== p?.slug)
      .map((a, k) => [a, k]).sort((x, y) => rank[x[0].flag] - rank[y[0].flag] || x[1] - y[1]).map(([a]) => a);
    const journey = `#/${encodeURIComponent(d.track?.id ?? '')}/journey`;
    const flagWord = (f) => (Array.isArray(climb?.flags) ? climb.flags.find((x) => (x.id ?? x.key) === f) : null);
    const sign = (f) => {
      const w = flagWord(f);
      return w?.name ? el('span.pa-flag', { role: 'img', 'aria-label': w.name, title: w.explain ? `${w.name}: ${w.explain}` : w.name }, FLAG_SIGN[f] ?? '↻')
        : el('span.pa-flag', { 'aria-hidden': 'true' }, FLAG_SIGN[f] ?? '↻');
    };
    const rest = again.length - Math.min(AGAIN_SHOWN, list.length);
    if (!list.length) {
      return el('p.pa-journey', el('a', { href: journey }, 'What else to solve: your Journey', el('span', { 'aria-hidden': 'true' }, ' →')));
    }
    return el('div.pa-again',
      el('h3', 'Solve again'),
      el('ul.pa-again-list', { role: 'list' }, list.slice(0, AGAIN_SHOWN).map((a) => el('li', { dataset: { flag: a.flag } },
        el('a.pa-ag', { href: `#/p/${encodeURIComponent(a.slug)}` },
          sign(a.flag),
          a.num ? el('span.num', a.num) : null,
          el('span.ttl', a.title || a.slug),
          DIFF[a.diff] ? el('span.diff', { dataset: { d: a.diff }, 'aria-hidden': 'true' }, a.diff) : null,
          DIFF[a.diff] ? el('span.sr-only', `, ${DIFF[a.diff]}`) : null),
        el('p.pa-ag-why', sentence(a.why), ' ',
          el('span.pa-ag-meta',
            a.block ? [el('span.pa-sep', { 'aria-hidden': 'true' }, '· '), el('span.pa-code', { title: `Block ${a.block}` }, a.block)] : null,
            daysAgo(a.since_days) ? [el('span.pa-sep', { 'aria-hidden': 'true' }, ' · '), el('span', daysAgo(a.since_days))] : null))))),
      el('p.pa-journey', el('a', { href: journey },
        rest > 0 ? `${rest} more to solve on your Journey` : 'See your Journey', el('span', { 'aria-hidden': 'true' }, ' →'))));
  }

  /* ── how far along ── */

  function renderHow(d) {
    const t = d.totals ?? {};
    const n = t.blocks || 0;
    const goals = d.goals ?? [];
    const goal = goals.find((g) => g.id === d.goal);
    const done = t.done ?? t.solid ?? 0;
    const left = d.personal ? (Number.isFinite(t.minutes_left) ? t.minutes_left : d.stages.reduce((m, s) => m + stageLeft(s), 0)) : t.minutes;
    const review = (d.review ?? []).map((code) => d.stages.flatMap((s) => s.blocks).find((b) => b.code === code)).filter(Boolean);
    const msIds = new Set(d.stages.map((s) => s.milestone?.id).filter(Boolean));
    const path = climb ? (msIds.size && climb.milestones
      ? [...msIds].reduce((acc, id) => {
        const c = climb.milestones[id];
        if (!c) return acc;
        (c.dist ?? []).forEach((v, i) => { acc.dist[i] = (acc.dist[i] ?? 0) + (Number(v) || 0); });
        acc.testable += Number(c.testable) || 0;
        return acc;
      }, { dist: [0, 0, 0, 0, 0, 0], testable: 0 })
      : climb.totals) : null;
    const pathClimb = path ? climbView(path, climb?.rungs, { what: 'propositions on this path' }) : null;
    return el('div.pa-how',
      el('h2#pa-steps-h', goal ? ['Steps to ', msTag(goal.id, goals.indexOf(goal)), ` ${goal.name}`] : 'Every step'),
      d.personal ? el('div.pa-count',
        el('p#pa-count-t', (([a, b, c]) => [el('b', a), b, c ? el('span.pa-soft', c) : null])(doneWords(done, t.solid, n))),
        el('progress.pa-progress', { max: Math.max(1, n), value: done, 'aria-labelledby': 'pa-count-t' }))
        : el('p', `${n} blocks · ${t.problems ?? 0} problems`),
      pathClimb ? el('div.pa-pathclimb', el('span.pa-lab', 'Climb'), pathClimb) : null,
      el('p.pa-left',
        left > 0 ? [`About ${hours(left)}`, d.personal ? ' left' : ' in all'] : 'Nothing left to do on this path',
        left > 0 ? el('span.pa-rough', ` · a rough guess: ${ESTIMATE.replace(/^A rough guess: /, '')}`) : null),
      review.length ? el('div.pa-review', { role: 'group', 'aria-labelledby': 'pa-review-l' },
        el('span#pa-review-l.pa-lab', 'Weak again'),
        review.map((b) => el('button.rm-rcode', { type: 'button', title: `${b.code} ${b.name}: done on the path, weak now. Show it`, onclick: () => reveal(b.id, { focus: true }) }, b.code)),
        el('span.pa-soft', 'done earlier, worth a second look')) : null);
  }

  /* ── stages ── */

  function shell(s, i, hereStage) {
    const m = s.milestone ?? {};
    const key = `${data.track?.id}|${m.id || ''}`;
    // open: the stage you are in. Done stages before it recede, the ones ahead wait; with no step left (or no
    // progress shown), every stage that still has something to do
    const fallback = hereStage >= 0 ? i === hereStage
      : !data.personal || (s.checkpoint ?? []).some((p) => !solved(p)) || s.blocks.some((b) => !isDone(b));
    const open = choice.get(key) ?? fallback;
    const msIndex = m.id ? (data.goals ?? []).findIndex((g) => g.id === m.id) : -1;
    const n = s.blocks.length;
    const done = s.blocks.filter(isDone).length;
    const allDone = data.personal && n > 0 && done === n;
    const id = `rm-stage-${i}`;
    const toggle = el('button.rm-toggle', { type: 'button', 'aria-expanded': String(open), 'aria-controls': `${id}-body` },
      el('span.rm-chev', { 'aria-hidden': 'true' }),
      m.id ? [el('span.rm-kicker', `Stage ${i + 1}`), ' ', msTag(m.id, msIndex), ' ', el('span.rm-sname', m.name)]
        : el('span.rm-sname', `Every block of ${m.name || data.track?.name || 'the track'}`),
      m.reached ? [' ', el('span.rm-reached', '✓ reached')] : null,
      m.id && m.id === data.goal ? [' ', el('span.rm-isgoal', 'your goal')] : null);
    const left = data.personal ? stageLeft(s) : s.minutes;
    const meta = el('div.rm-smeta',
      data.personal ? el('progress.pa-progress', { max: Math.max(1, n), value: done, 'aria-labelledby': `${id}-count` }) : null,
      el('span', { id: `${id}-count` }, data.personal
        ? (([a, b, c]) => [el('b', a), b, c ?? null])(doneWords(done, s.solid ?? s.blocks.filter((x) => x.state === 'solid').length, n))
        : `${n} blocks`),
      allDone && !(s.checkpoint ?? []).some((p) => !solved(p)) ? null
        : el('span', { title: ESTIMATE }, `about ${hours(left)}${data.personal ? ' left' : ''}`),
      s.checkpoint?.length ? el('span', `then a checkpoint of ${s.checkpoint.length} problems`) : null);
    const inner = el('div.rm-sin');
    const bodyEl = el('div.rm-sbody', { id: `${id}-body` }, inner);
    if (!open) bodyEl.setAttribute('hidden', 'until-found');
    const section = el('div.rm-stage', {                    // its heading names it (no landmark per stage)
      class: [open ? null : 'closed', m.reached ? 'reached' : null, allDone ? 'alldone' : null, i === hereStage ? 'current' : null],
      style: { '--ms-c': msIndex >= 0 ? milestoneColour(msIndex) : null },
    }, el('div.rm-shead', el('h3', { id: `${id}-h` }, toggle), meta), bodyEl);
    const x = { s, i, key, section, toggle, body: bodyEl, inner, built: false, open };
    toggle.addEventListener('click', () => setOpen(x, !x.open, { remember: true }));
    bodyEl.addEventListener('beforematch', () => setOpen(x, true, { remember: true }));   // find in page opened it
    return x;
  }

  function setOpen(x, open, { remember = false } = {}) {
    x.open = open;
    if (remember) choice.set(x.key, open);
    if (open && !x.built) build(x);
    x.toggle.setAttribute('aria-expanded', String(open));
    if (open) x.body.removeAttribute('hidden'); else x.body.setAttribute('hidden', 'until-found');
    x.section.classList.toggle('closed', !open);
  }

  function build(x) {
    x.built = true;
    const { s } = x;
    const m = s.milestone ?? {};
    fill(x.inner,
      m.description ? el('p.rm-desc', m.description) : null,
      m.bar ? el('p.rm-endpoint', el('span.rm-lab', 'Reached when'), ' ', m.bar) : null,
      s.blocks.length ? el('ol.rm-steps', { role: 'list' }, s.blocks.map(stepRow)) : el('p.rm-note', 'No blocks in this stage.'),
      checkpoint(s, x.i));
  }

  function stepRow(b) {
    const st = STATE[b.state] ? b.state : 'unseen';
    const here = b.id === data.next?.block_id;
    const sel = b.id === selected;
    const done = !!(data.personal && isDone(b));
    const learn = b.problems?.learn ?? [];
    const practice = b.problems?.practice ?? [];
    const held = b.problems?.cold_held_back ?? 0;
    const others = Math.max(0, (b.problems?.total ?? 0) - learn.length - practice.length - held);
    const c = climb?.blocks?.[b.id] ?? null;
    const tier = (label, hint, list) => (list.length ? el('div.rm-tier',
      el('span.rm-tl', { title: hint }, label),
      el('div.rm-chips', list.map((p) => problemLink(p)))) : null);
    const ci = chapters.get(b.chapter);
    // one status per block, in the app's words (the glyph only repeats the word); why it is not solid, when it has
    // evidence, in one sentence from the server
    const dot = data.personal ? stateDot(st) : null;
    dot?.removeAttribute('role');
    dot?.removeAttribute('aria-label');
    dot?.setAttribute('aria-hidden', 'true');
    const line1 = el('div.rm-l1',
      el('h4.pa-steph', el('span.sr-only', `Step ${b.step}: `),
        el('button.rm-pick', { type: 'button', 'aria-current': sel ? 'true' : null, title: `${b.name}. Show it in the side panel` },
          el('span.rm-code', b.code), ' ', el('span.rm-short', b.short || b.name))),
      data.personal ? [' ', el('span.pa-status', { dataset: { state: st } }, dot, el('span.sr-only', ', '), STATE[st].label)] : null,
      here ? [' ', el('strong.rm-here', 'You are here')] : null,
      done && c ? climbView(c, climb.rungs, { compact: true }) : null);
    const why = data.personal && !done && b.state_why ? el('p.pa-statewhy', b.state_why) : null;
    const full = () => [
      el('p.rm-meta',
        el('span.rm-ch', ci != null ? el('i', { 'aria-hidden': 'true', style: { '--ch-h': chapterHue(ci) } }) : null,
          b.chapter_name || `Chapter ${b.chapter}`),
        el('span', b.needs?.length ? `after ${b.needs.join(', ')}` : 'needs nothing before it'),
        el('span', { title: ESTIMATE }, `about ${hours(b.minutes)}`)),
      b.what ? el('p.rm-what', b.what) : null,
      c ? el('div.pa-bclimb', el('span.pa-lab', { 'aria-hidden': 'true' }, 'Climb'), climbView(c, climb.rungs)
        ?? el('span.pa-soft', 'No proposition here has a problem yet.')) : null,
      learn.length || practice.length
        ? el('div.rm-probs',
          tier('Learn', 'First contact: the idea with a plain cue', learn),
          tier('Practice', 'The most asked problems: the idea in new settings', practice))
        : el('p.rm-note', 'No problems are labelled with this block yet: read its propositions in the side panel.'),
      held || others ? el('p.rm-note',
        others ? el('button.pa-more', { type: 'button', onclick: () => hooks.onPick?.(b.id) },
          `${others} more of its problems: open ${b.code} in the side panel`) : null,
        held && others ? ' · ' : null,
        held ? el('span', `${held} more kept unseen, to test you cold in a checkpoint`) : null) : null,
    ];
    const row = el('li.rm-step', {
      class: [here ? 'here' : null, sel ? 'sel' : null, done ? 'done' : null, data.personal && !done && !here ? 'ahead' : null],
      dataset: { id: b.id },
    },
    el('span.rm-n', { 'aria-hidden': 'true' }, b.step),
    el('div.rm-b', line1, why,
      done ? (learn.length || practice.length
        ? el('div.rm-chips.pa-donechips', [...learn, ...practice].map((p) => problemLink(p, { compact: true }))) : null)
        : full()));
    rows.set(b.id, row);
    return row;
  }

  function checkpoint(s, i) {
    const list = s.checkpoint ?? [];
    if (!list.length) return el('p.rm-note', 'No checkpoint: this stage keeps no unseen problems back.');
    const id = `rm-cp-${i}`;
    const n = list.filter(solved).length;
    return el('div.rm-cp', { role: 'group', 'aria-labelledby': id },
      el('h4', { id }, 'Checkpoint', data.personal ? [' ', el('span.n', `${n} of ${list.length} solved`)] : null),
      el('p.rm-cp-why', 'Unseen problems from this stage, listed without their blocks on purpose: nothing names the idea, so you solve them cold, as in an interview.'),
      el('div.rm-chips', list.map((p) => problemLink({ ...p, pool: null }))));
  }

  /** Open the first stage whose checkpoint is not solved yet and bring its checkpoint into view. */
  function revealCheckpoint() {
    const x = stages.find((st) => (st.s.checkpoint ?? []).some((p) => !solved(p))) ?? stages.at(-1);
    if (!x) return;
    if (!x.open) setOpen(x, true, { remember: true });
    const cp = x.inner.querySelector('.rm-cp');
    if (!cp) return;
    scrollToRow(cp, { smooth: true });
    cp.querySelector('a')?.focus({ preventScroll: true });
  }

  /* ── showing ── */

  function scrollToRow(row, { smooth = false } = {}) {
    if (!row || !host.clientHeight) return;
    const box = host.getBoundingClientRect();
    const r = row.getBoundingClientRect();
    const head = top.offsetHeight;
    const room = box.height - head;
    const gap = r.height < room ? Math.max(16, (room - r.height) * 0.35) : 16;    // a little above the middle
    host.scrollTo({ top: Math.max(0, host.scrollTop + (r.top - box.top) - head - gap), behavior: smooth && !reduced() ? 'smooth' : 'instant' });
  }

  function show(d, opts = {}) {
    const { selected: sel = null, chapters: ch } = opts;
    let scroll = opts.scroll ?? 'here';
    const sameTrack = data?.track?.id === d?.track?.id;
    const ofTrack = (c) => (c && typeof c === 'object' && (!c.track || c.track === d.track?.id) ? c : null);
    const nextClimb = ofTrack('climb' in opts ? opts.climb : sameTrack ? climb : null);
    const nextAgain = 'again' in opts ? (Array.isArray(opts.again) ? opts.again : null) : sameTrack ? again : null;
    body.classList.remove('loading');
    body.removeAttribute('aria-busy');
    if (d === data && stages.length) {                      // the same payload: it is all there still
      if (nextClimb === climb && nextAgain === again) {
        if ('selected' in opts) setSelected(sel);
        if (typeof opts.scroll === 'number') host.scrollTop = opts.scroll;
        else if (opts.scroll === 'here') host.scrollTop = 0;   // left out: the page stays where it is
        return;
      }
      if (opts.scroll == null) scroll = 'keep';            // the climb or the list to solve again came: draw it in place
    }
    const t = ++token;
    const keep = scroll === 'keep' ? host.scrollTop : typeof scroll === 'number' ? scroll : null;
    data = d;
    if ('selected' in opts || d !== data) selected = sel;
    climb = nextClimb;
    again = nextAgain;
    if (ch) chapters = ch;
    rows = new Map();
    renderTop(d);
    if (!d.stages.some((s) => s.blocks.length)) {
      stages = [];
      body.replaceChildren(el('p.rm-msg', 'There are no blocks on this path yet. Load the track’s curriculum first.'));
      return;
    }
    const hereId = d.next?.block_id ?? null;
    const hereStage = d.stages.findIndex((s) => s.blocks.some((b) => b.id === hereId));
    stages = d.stages.map((s, i) => shell(s, i, hereStage));
    body.replaceChildren(...[renderNow(d), renderHow(d)].filter(Boolean), ...stages.map((x) => x.section));
    // At once: the stage you are in (else the first open one); every open stage when a scroll position is restored.
    // The page opens on Now, at the top. Then stage by stage in idle slices: the open ones above it (nearest first,
    // keeping what is shown in place), the open ones below, and last the collapsed ones (hidden until found).
    const first = stages[hereStage]?.open ? stages[hereStage] : stages.find((x) => x.open) ?? null;
    if (keep != null) {
      for (const x of stages) if (x.open) build(x);
      host.scrollTop = keep;
    } else {
      if (first) build(first);
      host.scrollTop = 0;
    }
    const at = first?.i ?? -1;
    const rest = [
      ...stages.filter((x) => x.open && !x.built && x.i < at).reverse(),
      ...stages.filter((x) => x.open && !x.built && x.i > at),
      ...stages.filter((x) => !x.open && !x.built),
    ];
    (async () => {
      for (const x of rest) {
        await idle();
        if (t !== token) return;
        if (!x.built) buildInPlace(x);
      }
    })();
  }

  /** Build a stage without moving what is shown: a stage wholly above the visible part grows upward. */
  function buildInPlace(x) {
    const view = host.getBoundingClientRect().top + top.offsetHeight;
    const next = stages[x.i + 1]?.section;
    const above = x.open && next && x.section.getBoundingClientRect().bottom <= view;
    const was = above ? next.getBoundingClientRect().top : 0;
    build(x);
    if (above) host.scrollTop += next.getBoundingClientRect().top - was;
  }

  function busy(trackId, name) {
    if (data && data.track?.id === trackId) {
      body.classList.add('loading');
      body.setAttribute('aria-busy', 'true');
      return;
    }
    message(`Loading your ${name} path…`, [], { quiet: true });
    title.textContent = `Your ${name} path`;
  }

  function message(text, actions = [], { quiet = false } = {}) {
    token++;
    data = null;
    stages = [];
    rows = new Map();
    body.classList.remove('loading');
    body.removeAttribute('aria-busy');
    goalsNav.hidden = true;
    body.replaceChildren(el('div.rm-msg', { role: quiet ? null : 'alert' }, el('p', text),
      actions.filter(Boolean).length ? el('div.rm-actions', actions) : null));
  }

  function setSelected(id) {
    const was = rows.get(selected);
    was?.classList.remove('sel');
    was?.querySelector('.rm-pick')?.removeAttribute('aria-current');
    selected = id ?? null;
    const row = rows.get(selected);
    row?.classList.add('sel');
    row?.querySelector('.rm-pick')?.setAttribute('aria-current', 'true');
  }

  function flash(row) {
    row.classList.remove('flash');
    requestAnimationFrame(() => row.classList.add('flash'));
    row.addEventListener('animationend', () => row.classList.remove('flash'), { once: true });
  }

  function reveal(id, { focus = false } = {}) {
    const x = stages.find((st) => st.s.blocks.some((b) => b.id === id));
    if (!x) return false;
    if (!x.built) buildInPlace(x);
    if (!x.open) setOpen(x, true, { remember: true });
    const row = rows.get(id);
    if (!row) return false;
    scrollToRow(row, { smooth: true });
    flash(row);
    if (focus) row.querySelector('.rm-pick')?.focus({ preventScroll: true });
    return true;
  }

  function focusHere() {
    const target = body.querySelector('.pa-now .pa-go') ?? body.querySelector('.pa-now .btn') ?? title;
    target.focus({ preventScroll: true });
  }

  /* a click on a row (not on one of its links or buttons, not the end of a text selection) shows the block */
  body.addEventListener('click', (e) => {
    const row = e.target.closest('.rm-step');
    if (!row || (e.target.closest('a, button') && !e.target.closest('.rm-pick'))) return;
    if (!e.target.closest('.rm-pick') && !getSelection()?.isCollapsed) return;
    hooks.onPick?.(row.dataset.id);
  });

  return {
    show, busy, message, setSelected, reveal, focusHere,
    get data() { return data; },
  };
}
