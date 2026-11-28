/* climb.js: the climb (docs: data/work/briefs/climb-spec.md, section 3) as small pure renderers. Each returns an
 * Element (or null where it says so) and keeps no state; the side panel uses them, and so can any other screen.
 *
 * A proposition stands on a rung, 0 (unseen) to 5 (mastered): what its solves have shown, never taken back. The words
 * (rung names and tests, every `why`) come from the server: /api/climb `rungs` [{id, key, name, test}] and a ladder's
 * own entries. Without them a rung is called by its number.
 *
 *   rungMeter(climb, rungs, {flags}) -> Element | null
 *       climb {rung, top, flags}: five steps, filled up to the rung, the rung's name as text; steps above `top` (the
 *       highest rung its problems allow) are drawn as not available; a flag (`slipped`, `due`) is a sign and a word.
 *       flags: optional words for the flags, [{id | key, name, explain}] or {id: {name, explain}} (else built in).
 *       null without a climb.
 *   ladder(climb, rungs) -> Element (an <ol>) | null
 *       climb {rung, top, ladder: [{rung, key, name, test, reached, by: {slug, num, title, ts, grade} | null}]}: every
 *       rung from 1 to 5 with its test, whether it is reached and the solve that earned it (a link to the problem with
 *       its grade mark). Without `ladder`, it is built from `rungs` and `rung` (no solves). null with neither.
 *   climbBar(dist, rungs, {testable}) -> Element
 *       dist [n0, ..., n5]: how many propositions stand at each rung, as a thin stacked bar (highest rung first, what
 *       is unseen is the empty track) and its text equivalent, a list of the rungs that have any with their counts.
 *   nextStep(next, {waitUntil, problem, rungs, target, compact}) -> Element | null
 *       The one thing to do now. next {slug, why, rung, fresh}: the problem as the primary action (a link to
 *       #/p/<slug>) and the `why` sentence. Without next: "Come back on <date>." while waitUntil (Unix seconds) is
 *       ahead, with the test of rung `target` when given; else "Nothing to do here now." problem: the problem's row
 *       ({num, title, diff, grade}) when the caller has it. from: the rung it stands on now (the rung the solve
 *       reaches is named only when it is higher). compact: one quiet line, and null when there is nothing to do.
 *   climbCounts(dist) -> {total, solo, by: [n0..n5]}     solo = propositions at rung 3 or higher (solved on your own)
 *   rungName(rungs, i) -> string
 */
import { el, ago } from './ui.js';
import { gradeMark } from './grade.js';

const RUNGS = [1, 2, 3, 4, 5];
const SOLO = 3;                                   // the first rung that needs a solve on your own
const FLAG_WORDS = {                              // used only when the server sends no words for the flags
  slipped: { name: 'Slipped', explain: 'Your newest solve of it was not on your own.' },
  due: { name: 'Due', explain: 'Your last solve of it on your own was a long time ago.' },
};
const FLAG_SIGN = { slipped: '↓', due: '◷' };
const STATE_WORDS = {            // where a rung of the ladder stands
  here: 'you are here', reached: 'reached', next: 'next', later: 'not yet', closed: 'not open here',
};
const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };

const clampRung = (x, fallback = 0) => {
  const n = Number(x);
  return Number.isFinite(n) ? Math.max(0, Math.min(5, Math.round(n))) : fallback;
};
const rungOf = (rungs, i) => (Array.isArray(rungs) ? rungs.find((r) => Number(r.id) === i) : null) ?? null;

export const rungName = (rungs, i) => rungOf(rungs, i)?.name || `Rung ${i}`;

export function climbCounts(dist) {
  const by = [0, 1, 2, 3, 4, 5].map((i) => Math.max(0, Math.round(Number(dist?.[i]) || 0)));
  return { by, total: by.reduce((a, b) => a + b, 0), solo: by[3] + by[4] + by[5] };
}

function flagWords(flags) {
  if (Array.isArray(flags)) return Object.fromEntries(flags.map((f) => [f.id ?? f.key, f]));
  return flags && typeof flags === 'object' ? flags : {};
}

const date = (ts) => {
  const d = new Date(ts * 1000);
  const opts = { weekday: 'short', day: 'numeric', month: 'short' };
  if (d.getFullYear() !== new Date().getFullYear()) opts.year = 'numeric';
  return el('time', { datetime: d.toISOString().slice(0, 10), title: d.toLocaleString() },
    d.toLocaleDateString(undefined, opts));
};

export function rungMeter(climb, rungs, { flags = null } = {}) {
  if (!climb || climb.rung == null) return null;
  const rung = clampRung(climb.rung);
  const top = clampRung(climb.top, 5);
  const words = flagWords(flags);
  const r = rungOf(rungs, rung);
  const name = rungName(rungs, rung);
  const shown = (climb.flags ?? []).filter((f) => FLAG_SIGN[f]);
  return el('span.rung-meter', { dataset: { rung }, title: r?.test ? `${name}: ${r.test}` : null },
    el('span.rm-steps', { 'aria-hidden': 'true' },
      RUNGS.map((i) => el('i', { dataset: { rung: i }, class: [i <= rung ? 'on' : null, i > top ? 'closed' : null] }))),
    el('span.sr-only', `Rung ${rung} of 5: `),
    el('span.rm-name', name),
    top < 5 ? el('span.sr-only', `. Its problems can show rung ${top} at most`) : null,
    shown.map((f) => {
      const w = { ...FLAG_WORDS[f], ...(words[f] ?? {}) };
      return el('span.rm-flag', { dataset: { flag: f }, title: w.explain || null },
        el('span.sr-only', '. '), el('span.sign', { 'aria-hidden': 'true' }, FLAG_SIGN[f]), w.name || f);
    }));
}

/** A solve as a link to its problem, with its grade mark and when it was. */
function solveLink(s) {
  return el('span.solve',
    gradeMark(s.grade),
    el('a', { href: `#/p/${encodeURIComponent(s.slug)}` }, s.num ? `${s.num}. ` : '', s.title || s.slug),
    s.ts ? el('span.when', ago(s.ts)) : null);
}

export function ladder(climb, rungs) {
  if (!climb) return null;
  const rung = clampRung(climb.rung);
  const top = clampRung(climb.top, 5);
  const given = Array.isArray(climb.ladder) && climb.ladder.length ? climb.ladder : null;
  if (!given && !Array.isArray(rungs)) return null;
  const steps = given
    ? [...given].sort((a, b) => a.rung - b.rung)
    : RUNGS.map((i) => ({ rung: i, name: rungName(rungs, i), test: rungOf(rungs, i)?.test ?? '', reached: i <= rung,
      by: null }));
  const firstClosed = steps.find((s) => !s.reached && clampRung(s.rung) > top);
  return el('ol.ladder', steps.map((s) => {
    const i = clampRung(s.rung);
    const reached = !!s.reached;
    const closed = !reached && i > top;
    const state = reached ? (i === rung ? 'here' : 'reached') : closed ? 'closed' : i === rung + 1 ? 'next' : 'later';
    return el('li', { class: `lr-${state}`, dataset: { rung: i } },
      el('span.lr-mark', { 'aria-hidden': 'true' }, reached ? '✓' : closed ? '–' : i),
      el('div.lr-body',
        el('p.lr-head',
          el('b', s.name || rungName(rungs, i)),
          el('span.lr-state', STATE_WORDS[state])),
        s.test ? el('p.lr-test', s.test) : null,
        reached && s.by?.slug ? el('p.lr-by', el('span.sr-only', 'Earned by '), solveLink(s.by)) : null,
        s === firstClosed
          ? el('p.lr-note', 'Not open here: the problems that turn on it cannot show this rung or the ones above it.')
          : null));
  }));
}

export function climbBar(dist, rungs, { testable = null } = {}) {
  const { by, total } = climbCounts(dist);
  const all = Math.max(total, Number(testable) || 0);
  const unseen = all - (total - by[0]);              // what no solve has reached yet, the track's empty part
  const order = [5, 4, 3, 2, 1].filter((i) => by[i]);
  const bar = el('span.climb-bar', { 'aria-hidden': 'true' },
    order.map((i) => el('i', { dataset: { rung: i }, style: { 'flex-grow': by[i] },
      title: `${rungName(rungs, i)}: ${by[i]}` })),
    unseen > 0 ? el('i.rest', { style: { 'flex-grow': unseen } }) : null);
  const items = [...order.map((i) => [i, by[i]]), ...(unseen > 0 ? [[0, unseen]] : [])];
  return el('div.climb',
    bar,
    all ? [el('p.sr-only', `${all} propositions, by rung:`),
      el('ul.climb-legend', { role: 'list' },       // role: Safari drops the list semantics of an unstyled list
        items.map(([i, n]) => el('li', { dataset: { rung: i } },
          el('i', { 'aria-hidden': 'true' }), el('span', rungName(rungs, i)), ' ', el('b', n))))]
      : el('p.climb-none', 'No proposition here has a problem yet.'));
}

export function nextStep(next, {
  waitUntil = 0, problem = null, rungs = null, target = null, from = null, compact = false,
} = {}) {
  if (next?.slug) {
    const p = { slug: next.slug, ...(problem ?? {}) };
    const href = `#/p/${encodeURIComponent(p.slug)}`;
    const meta = [DIFF[p.diff], next.fresh ? 'not tried yet' : null].filter(Boolean).join(' · ');
    const to = next.rung == null ? null : clampRung(next.rung);
    const up = to != null && (from == null || to > clampRung(from)) && to >= SOLO;
    const earns = up && rungOf(rungs, to) ? rungName(rungs, to) : '';
    if (compact) {
      return el('div.next-step.compact',
        el('p.ns-line', el('span.lab', 'Next'), ' ',
          el('a.ns-link', { href }, p.num ? el('span.num', p.num) : null, ' ', p.title || p.slug),
          meta ? el('span.ns-meta', ` · ${meta}`) : null),
        next.why ? el('p.ns-why', next.why) : null);
    }
    return el('div.next-step',
      el('a.ns-go', { href },
        p.num ? el('span.num', p.num) : null,
        el('span.ttl', p.title || p.slug),
        el('span.ns-meta', gradeMark(p.grade), meta || null),
        el('span.go', { 'aria-hidden': 'true' }, '→')),
      next.why ? el('p.ns-why', next.why) : null,
      earns ? el('p.ns-earns', 'Solving it on your own reaches ', el('b', earns), '.') : null);
  }
  if (waitUntil && waitUntil * 1000 > Date.now()) {
    const t = target != null ? rungOf(rungs, clampRung(target)) : null;
    return el('div.next-step.wait', { class: compact ? 'compact' : null },
      el('p.ns-line', el('span.sign', { 'aria-hidden': 'true' }, '◷'), ' Come back on ', date(waitUntil), '.'),
      t?.test && !compact ? el('p.ns-why', `${t.name}: ${t.test}`) : null);
  }
  return compact ? null : el('div.next-step.none', el('p.ns-line', 'Nothing to do here now.'));
}
