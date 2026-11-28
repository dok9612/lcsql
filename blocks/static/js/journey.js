/* journey.js: the Journey page: how the solves went and where the learner stands on the climb, from /api/journey and
 * /api/climb (data/work/briefs/climb-spec.md section 3). Owner: journey. Styles: journey.css.
 *
 * Top to bottom:
 *   Solve again     the `again` rows (slipped first, then due, then the next steps of the climb): the problem, the
 *                   block and proposition it serves, why, and a word for its flag. One action a row: open the
 *                   problem. The first 8 show; "Show N more" shows the rest.
 *   Your climb      the track's testable propositions by rung as one thin bar with its numbers in words, what each
 *                   rung means (a disclosure), then one row per milestone with the same bar and its numbers.
 *   How your solves went   the four grade counts, then the last 12 weeks as stacked columns (one per week, the
 *                   grades stacked). The columns are radio buttons: hover, focus or arrow keys show a week's dates
 *                   and numbers in the line under the chart; the same numbers are in a real table (a disclosure).
 *   Recent solves   the newest 40: grade, what was missing, how long ago, minutes, and "Change grade", which opens
 *                   the shared gradeBar under the row. A derived grade (graded 0) says it is the app's reading.
 *
 *   createJourney(root, hooks) -> view          root: the scroll container (section#journey-view)
 *     hooks: onGrade(attempt_id, {grade, miss}) -> Promise   store a grade (the caller posts it, calls show again)
 *            blockHref(code) -> string           the hash of a block of the track shown
 *     view.show(data, climb)    draw a /api/journey payload; `climb` (the /api/climb payload) gives the rung names
 *                               and tests, `data.flags` the flag words (the screen repeats none of them). Drawing
 *                               again keeps the scroll, the grade bars left open, the week picked, what was
 *                               disclosed and the keyboard focus.
 *     view.showLoading()        a payload is on its way: the page shown dims, or a sentence says so
 *     view.showError(message, retry)   the sentence in place of the page; a Try again button calls `retry`
 *     view.focusTop()           move the keyboard focus to the page title
 *     view.data                 the payload shown (null while a message is)
 */
import { el, fill, announce, ago, toast, msTag } from './ui.js';
import { GRADES, gradeMark, gradeBar, gradeLabel, missLabel } from './grade.js';

const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const RUNG_KEYS = ['unseen', 'met', 'guided', 'solo', 'firm', 'mastered'];   // the ids of climb.rungs, in order
const SOLO = 3;                       // the first rung with an independent solve
const AGAIN_SHOWN = 8;                // "Solve again" rows shown before "Show N more"
// the words of the flags come with the payload (`flags`: [{id, name, explain}]); these stand in when they do not
const FLAG = {
  slipped: { name: 'Slipped', explain: 'The last try on it needed a hint or did not work.' },
  due: { name: 'Due', explain: 'Not solved on your own for a long while.' },
  climb: { name: 'Next step', explain: 'The problem that takes it up a rung.' },
};
const DAY = 86400;
const DERIVED = 'The app read the grade from what happened. Change it if that is not how it went.';

const num = (n) => Number(n || 0).toLocaleString();
const sum = (a) => a.reduce((s, x) => s + (Number(x) || 0), 0);
const plural = (n, one, many = `${one}s`) => `${num(n)} ${n === 1 ? one : many}`;
const pct = (n, total) => (total ? `${Math.round((100 * n) / total)}%` : '');
const daysAgo = (n) => (n <= 0 ? 'today' : n === 1 ? 'yesterday' : `${num(n)} days ago`);
const problemName = (p) => `${p.num ? `${p.num}. ` : ''}${p.title || p.slug}`;
const problemHref = (slug) => `#/p/${encodeURIComponent(slug)}`;
const isoTime = (ts) => new Date(ts * 1000).toISOString();
const swatch = (data) => el('i.jr-sw', { dataset: data, 'aria-hidden': 'true' });

/** A grade's mark beside its own words: the mark is the picture, the words say it (so the mark stays out of the
 *  accessibility tree); its title keeps the sentence for a pointer. */
function mark(grade, miss = '') {
  const m = gradeMark(grade, { miss });
  if (!m) return el('span.jr-nomark', { 'aria-hidden': 'true' });
  m.removeAttribute('role');
  m.removeAttribute('aria-label');
  m.setAttribute('aria-hidden', 'true');
  return m;
}

function diffBadge(d) {
  if (!DIFF[d]) return null;
  return [el('span.jr-diff', { dataset: { d }, 'aria-hidden': 'true', title: DIFF[d] }, d),
    el('span.sr-only', `, ${DIFF[d]}`)];
}

/* ── weeks: dates from the ISO week id (2026-W47), so no time zone ever shifts a day ── */

function weekStart(w) {
  const m = /^(\d{4})-W(\d{1,2})$/.exec(w?.week ?? '');
  if (m) {
    const jan4 = Date.UTC(Number(m[1]), 0, 4);
    const monday = jan4 - ((new Date(jan4).getUTCDay() + 6) % 7) * DAY * 1000;
    return new Date(monday + (Number(m[2]) - 1) * 7 * DAY * 1000);
  }
  if (!w?.start) return null;
  const d = new Date(w.start * 1000);                 // the local calendar day of `start`, read as UTC from here on
  return new Date(Date.UTC(d.getFullYear(), d.getMonth(), d.getDate()));
}

const dayFmt = new Intl.DateTimeFormat(undefined, { month: 'short', day: 'numeric', timeZone: 'UTC' });
const dayNum = new Intl.DateTimeFormat(undefined, { day: 'numeric', timeZone: 'UTC' });
const monFmt = new Intl.DateTimeFormat(undefined, { month: 'short', timeZone: 'UTC' });
const longFmt = new Intl.DateTimeFormat(undefined,
  { year: 'numeric', month: 'long', day: 'numeric', hour: 'numeric', minute: '2-digit' });

function weekRange(start) {
  if (!start) return '';
  const end = new Date(start.getTime() + 6 * DAY * 1000);
  return typeof dayFmt.formatRange === 'function'
    ? dayFmt.formatRange(start, end) : `${dayFmt.format(start)} – ${dayFmt.format(end)}`;
}

/** The grade counts of a week as words: "4 clean, 1 self-fixed, 1 with a hint, 1 not solved". */
const gradeWords = (c) => GRADES.map((g) => `${num(c[g.id])} ${g.label.toLowerCase()}`).join(', ');

/** Clean ticks for a count axis: 0 to a round maximum in at most four steps. */
function ticks(max) {
  const steps = [1, 2, 3, 5, 10, 20, 25, 50, 100, 200, 250, 500, 1000];
  const step = steps.find((s) => max / s <= 4) ?? Math.ceil(max / 4);
  const top = Math.max(step, Math.ceil(max / step) * step);
  const out = [];
  for (let t = 0; t <= top; t += step) out.push(t);
  return out;
}

export function createJourney(root, hooks = {}) {
  const title = el('h2.jr-title#jr-title', { tabindex: '-1' }, 'Your journey');
  const kicker = el('span.jr-kicker');
  const summary = el('p.jr-sum');
  const top = el('header.jr-top', el('div.jr-in', el('div.jr-head', title, kicker), summary));
  const body = el('div.jr-body.jr-in');
  root.replaceChildren(top, body);

  let data = null;
  let climb = null;
  let names = RUNG_KEYS.map((k) => k[0].toUpperCase() + k.slice(1));
  let tests = [];
  let flags = FLAG;                   // id -> {name, explain}: the payload's words, else the stand-ins
  let againAll = false;               // every "Solve again" row shown (after "Show N more")
  let week = null;                    // the week picked in the chart (its id); null: the newest
  const open = new Set();             // attempt ids whose grade bar is open
  const disclosed = new Set();        // the data-fk of each <details> left open
  const saving = new Map();           // attempt id -> {want, busy, stored, row, ui}

  /* ── header ── */

  function renderTop(d) {
    const track = d.track && typeof d.track === 'object' ? d.track.name ?? d.track.id : d.track;
    kicker.textContent = track ? String(track).toUpperCase() : '';
    const c = d.counts ?? {};
    const total = sum(GRADES.map((g) => c[g.id]));
    const own = (c.clean || 0) + (c.self_fixed || 0);
    const last = d.recent?.[0]?.ts;
    if (!total) {
      fill(summary, el('span', 'No solves on this track yet.'));
      return;
    }
    fill(summary,
      el('span', el('b', num(total)), total === 1 ? ' solve' : ' solves'),
      el('span', el('b', num(own)), ` on your own (${pct(own, total)})`),
      last ? el('span', 'last solve ', el('time', { datetime: isoTime(last) }, ago(last))) : null);
  }

  /* ── 1. solve again ── */

  function againSection(d) {
    const rows = d.again ?? [];
    const byFlag = (f) => rows.filter((a) => a.flag === f).length;
    const counts = Object.keys(FLAG).filter(byFlag).map((f) =>
      `${num(byFlag(f))} ${flags[f].name.toLowerCase()}${f === 'climb' && byFlag(f) !== 1 ? 's' : ''}`);
    // the first AGAIN_SHOWN rows, then the rest on demand (a long list would push everything else far down)
    const cut = againAll || rows.length <= AGAIN_SHOWN + 2 ? rows.length : AGAIN_SHOWN;
    const items = rows.map((a, i) => {
      const li = againRow(a);
      li.hidden = i >= cut;
      return li;
    });
    const more = cut < rows.length
      ? el('button.btn.small.jr-more', { type: 'button', dataset: { fk: 'again-more' } },
        `Show ${num(rows.length - cut)} more`)
      : null;
    more?.addEventListener('click', () => {
      againAll = true;
      for (const li of items) li.hidden = false;
      items[cut].querySelector('a')?.focus();         // the button goes: the focus moves to the first row it showed
      more.remove();
    });
    return el('section.jr-sec.jr-again-sec',
      el('div.jr-sh', el('h3', 'Solve again'), rows.length ? el('p.jr-shn', counts.join(' · ')) : null),
      rows.length
        ? [el('ol.jr-again', { role: 'list' }, items), more]
        : el('p.jr-empty', 'Nothing to solve again right now: nothing has slipped, nothing is due, and no step of '
          + 'the climb is waiting.'));
  }

  function againRow(a) {
    const flag = FLAG[a.flag] ? a.flag : 'climb';
    const since = Number.isFinite(a.since_days) && a.since_days >= 0 ? a.since_days : null;
    // since_days: for a due row, since the newest solve on your own; else since the newest try (climb.py _again)
    const when = since == null ? null
      : flag === 'due' ? `last solved on your own ${daysAgo(since)}` : `last try ${daysAgo(since)}`;
    return el('li.jr-ag', { dataset: { flag } },
      el('span.jr-flag', { dataset: { flag }, title: flags[flag].explain }, flags[flag].name),
      el('p.jr-ag-l1',
        el('a.jr-ag-go', { href: problemHref(a.slug), dataset: { fk: `ag:${a.slug}` } },
          a.num ? el('span.jr-num', `${a.num}.`) : null, ' ', el('span.jr-ttl', a.title || a.slug), diffBadge(a.diff))),
      a.why ? el('p.jr-why', a.why) : null,
      el('p.jr-ag-meta',
        a.block ? el('span.jr-code', el('span.sr-only', 'Serves block '), a.block,
          a.label ? [el('span.sr-only', ', proposition'), ' ', a.label] : null) : null,
        when ? el('span', when) : null));
  }

  /* ── 2. the climb ── */

  /** The parts of a rung distribution, highest rung first and unseen last: [{r, n}] without the empty ones. */
  const parts = (dist = []) => [5, 4, 3, 2, 1, 0].map((r) => ({ r, n: Number(dist[r]) || 0 })).filter((x) => x.n);
  const atLeast = (dist = [], r) => sum(dist.slice(r));

  function rungBar(dist) {
    return el('span.jr-rbar', { 'aria-hidden': 'true' },
      parts(dist).map(({ r, n }) => el('i', { dataset: { r }, style: { flex: `${n} 1 0%` } })));
  }

  function climbSection(d) {
    const c = d.climb ?? {};
    const t = c.totals ?? {};
    const dist = t.dist ?? [];
    const testable = t.testable ?? sum(dist);
    const ms = c.milestones ?? [];
    if (!testable) {
      return el('section.jr-sec', el('div.jr-sh', el('h3', 'Your climb')),
        el('p.jr-empty', 'No proposition of this track has a problem yet, so there is nothing to climb.'));
    }
    const legend = el('ul.jr-rlegend', { role: 'list', 'aria-label': `The ${num(testable)} propositions by rung` },
      [5, 4, 3, 2, 1, 0].map((r) => el('li', { class: dist[r] ? null : 'zero' },
        swatch({ r }), el('span', names[r]), ' ', el('b', num(dist[r] ?? 0)))));
    const meaning = tests.some(Boolean)
      ? el('details.jr-disc', { dataset: { fk: 'rungs' }, open: disclosed.has('rungs') },
        el('summary', 'What each rung means'),
        el('dl.jr-rungs', [1, 2, 3, 4, 5].map((r) => [el('dt', swatch({ r }), names[r]), el('dd', tests[r] || '')])))
      : null;
    return el('section.jr-sec.jr-climb',
      el('div.jr-sh', el('h3', 'Your climb')),
      el('p.jr-lead', el('b', num(atLeast(dist, SOLO))),
        ` of ${plural(testable, 'proposition')} at ${names[SOLO]} or higher: solved on your own at least once.`),
      el('div.jr-track', rungBar(dist), legend),
      meaning,
      ms.length ? [el('h4.jr-h4', 'By milestone'), el('ul.jr-ms', { role: 'list' }, ms.map(msRow))] : null);
  }

  function msRow(m, i) {
    const dist = m.dist ?? [];
    const n = m.testable ?? sum(dist);
    return el('li.jr-msrow',
      el('p.jr-msname', msTag(m.id, i), ' ', el('span', m.name || m.id)),
      n ? rungBar(dist) : el('span.jr-rbar.none', { 'aria-hidden': 'true' }),
      el('p.jr-msfig', n ? [el('b', num(atLeast(dist, SOLO))), ` of ${num(n)} at ${names[SOLO]} or higher`]
        : 'No testable propositions'),
      n ? el('p.jr-msparts', parts(dist).map(({ r, n: k }) => el('span', `${names[r]} ${num(k)}`))) : null);
  }

  /* ── 3. how the solves went ── */

  function gradesSection(d) {
    const c = d.counts ?? {};
    const total = sum(GRADES.map((g) => c[g.id]));
    const tile = (g) => el('li.jr-gt', { dataset: { grade: g.id } },
      el('p.jr-gt1', mark(g.id), el('span', g.label)),
      el('p.jr-gt2', el('b', num(c[g.id])), el('span', pct(c[g.id] || 0, total))),
      el('p.jr-gt3', g.explain));
    return el('section.jr-sec.jr-grades-sec',
      el('div.jr-sh', el('h3', 'How your solves went')),
      total
        ? el('ul.jr-grades', { role: 'list', 'aria-label': `All ${plural(total, 'solve')} by grade` }, GRADES.map(tile))
        : el('p.jr-empty', 'No solves yet: once you solve a problem, how it went shows here.'),
      weeksFigure(d.weeks ?? []));
  }

  function weeksFigure(weeks) {
    const head = el('h4.jr-h4', `The last ${plural(weeks.length || 12, 'week')}`);
    const now = Date.now();
    const rows = weeks.map((w) => {
      const start = weekStart(w);
      const total = sum(GRADES.map((g) => w[g.id]));
      const current = !!start && now >= start.getTime() && now < start.getTime() + 7 * DAY * 1000;
      const range = weekRange(start) || w.week;
      return { w, start, total, range, current, label: current ? `This week, ${range}` : range };
    });
    const all = sum(rows.map((x) => x.total));
    if (!rows.length || !all) {
      return [head, el('p.jr-empty', `No solves in the last ${plural(rows.length || 12, 'week')}.`)];
    }

    const max = Math.max(...rows.map((x) => x.total));
    const tk = ticks(max);
    const ymax = tk.at(-1);
    const busiest = rows.find((x) => x.total === max);
    const own = sum(rows.map((x) => (x.w.clean || 0) + (x.w.self_fixed || 0)));
    if (!rows.some((x) => x.w.week === week)) week = null;
    const picked = () => rows.find((x) => x.w.week === week) ?? rows.at(-1);

    // the line under the chart: the week hovered or focused, else the one picked
    const read = el('p.jr-read');
    const paintRead = (x) => fill(read,
      el('b', x.label), el('span', x.total ? plural(x.total, 'solve') : 'No solves'),
      GRADES.filter((g) => x.w[g.id])
        .map((g) => el('span', swatch({ g: g.id }), `${num(x.w[g.id])} ${g.label.toLowerCase()}`)));

    let lastMonth = '';
    const cols = rows.map((x, i) => {
      const month = x.start ? monFmt.format(x.start) : '';
      const showMonth = month !== lastMonth;
      lastMonth = month;
      const input = el('input', { type: 'radio', name: 'jr-week', value: x.w.week, checked: x === picked() });
      const stack = el('span.jr-stack', { style: { height: `${(100 * x.total) / ymax}%` } },
        GRADES.filter((g) => x.w[g.id])
          .map((g) => el('i', { dataset: { g: g.id }, style: { flex: `${x.w[g.id]} 1 0%` } })));
      const col = el('label.jr-col', { class: x.current ? 'now' : null },
        input,
        el('span.sr-only', `${x.label}: ${x.total ? `${plural(x.total, 'solve')}: ${gradeWords(x.w)}` : 'no solves'}`),
        el('span.jr-plotcell', { 'aria-hidden': 'true' }, stack),
        el('span.jr-xl', { 'aria-hidden': 'true' }, x.start ? dayNum.format(x.start) : String(i + 1),
          el('span.jr-xm', showMonth ? month : '')));
      col.addEventListener('pointerenter', () => paintRead(x));
      input.addEventListener('change', () => { week = x.w.week; paintRead(x); });
      input.addEventListener('focus', () => paintRead(x));
      return col;
    });
    const fieldset = el('fieldset.jr-cols', el('legend.sr-only', 'Pick a week to read its dates and numbers'), cols);
    const grid = el('div.jr-grid', { 'aria-hidden': 'true' },
      tk.map((t) => el('span.jr-tick', { style: { bottom: `${(100 * t) / ymax}%` } }, el('span', num(t)))));
    const plot = el('div.jr-plot', grid, fieldset);
    plot.addEventListener('pointerleave', () => paintRead(picked()));
    fieldset.addEventListener('focusout', (e) => { if (!fieldset.contains(e.relatedTarget)) paintRead(picked()); });
    paintRead(picked());

    const th = (text, scope = 'col') => el('th', { scope }, text);
    const table = el('div.jr-tablewrap', { tabindex: '0', role: 'region', 'aria-labelledby': 'jr-weeks-t' },
      el('table.jr-table',
        el('caption#jr-weeks-t', `Solves per week, by grade, the last ${plural(rows.length, 'week')}`),
        el('thead', el('tr', th('Week'), GRADES.map((g) => th(g.label)), th('All'))),
        el('tbody', rows.map((x) => el('tr', th(x.label, 'row'),
          GRADES.map((g) => el('td', num(x.w[g.id]))), el('td', num(x.total))))),
        el('tfoot', el('tr', th('All weeks', 'row'),
          GRADES.map((g) => el('td', num(sum(rows.map((x) => x.w[g.id]))))), el('td', num(all))))));

    return [head, el('figure.jr-weeks',
      el('figcaption.jr-cap',
        `${plural(all, 'solve')} in ${plural(rows.length, 'week')}, ${pct(own, all)} on your own. `,
        `The most in one week: ${num(max)}, ${busiest.current ? 'this week' : `the week of ${busiest.range}`}.`),
      // the colour key: each week's own label (and the table) already says its numbers in words
      el('ul.jr-legend', { 'aria-hidden': 'true' }, GRADES.map((g) => el('li', swatch({ g: g.id }), g.label))),
      plot, read,
      el('details.jr-disc', { dataset: { fk: 'weeks-table' }, open: disclosed.has('weeks-table') },
        el('summary', 'The weeks as a table'), table))];
  }

  /* ── 4. recent solves ── */

  function recentSection(d) {
    const rows = d.recent ?? [];
    if (!rows.length) {
      return el('section.jr-sec.jr-recent-sec', el('div.jr-sh', el('h3', 'Recent solves')),
        el('p.jr-empty', 'No solves yet. Solve a problem from scratch and it shows here, with how it went.'));
    }
    return el('section.jr-sec.jr-recent-sec',
      el('div.jr-sh', el('h3', 'Recent solves'), el('p.jr-shn', `the newest ${num(rows.length)}`)),
      el('p.jr-note', 'Each sitting on a problem ends in one grade. If one is not how it went, change it: what the '
        + 'climb shows follows.'),
      el('ol.jr-recent', { role: 'list' }, rows.map(recentRow)));
  }

  function recentRow(a) {
    const id = a.attempt_id;
    const panelId = `jr-gb-${id}`;
    const markBox = el('span.jr-rs-mark');
    const how = el('p.jr-rs-l2');
    const isOpen = open.has(id) && !!hooks.onGrade;
    const panel = el('div.jr-gbwrap', { id: panelId, hidden: !isOpen });
    const toggle = hooks.onGrade ? el('button.btn.small.jr-chg', {
      type: 'button', 'aria-expanded': String(isOpen), 'aria-controls': panelId, dataset: { fk: `rc:${id}` },
    }, el('span.jr-chev', { 'aria-hidden': 'true' }), 'Change grade', el('span.sr-only', ` of ${problemName(a)}`))
      : null;
    let bar = null;

    const paint = () => {
      markBox.replaceChildren(mark(a.grade, a.miss));
      const mins = Math.round(Number(a.minutes) || 0);
      fill(how, el('span.jr-parts',
        el('span.jr-gl', gradeLabel(a.grade) || 'Not graded'),
        a.miss && missLabel(a.miss)
          ? el('span.jr-miss', el('span.jr-lab', 'What was missing:'), ' ', missLabel(a.miss)) : null,
        a.grade && !a.graded ? el('span.jr-derived', { title: DERIVED }, 'the app’s reading') : null,
        mins > 0 ? el('span', `${num(mins)} min`) : null,
        a.ts ? el('time', { datetime: isoTime(a.ts), title: longFmt.format(new Date(a.ts * 1000)) }, ago(a.ts))
          : null));
    };
    const ensureBar = () => {
      if (bar) return;
      bar = gradeBar({
        grade: a.grade, miss: a.miss, graded: !!a.graded, name: `jr-${id}`,
        onChange: (v) => save(a, v, { paint, bar: () => bar }),
      });
      panel.append(bar.el);
    };
    if (isOpen) ensureBar();
    toggle?.addEventListener('click', () => {
      const on = toggle.getAttribute('aria-expanded') !== 'true';
      if (on) { ensureBar(); open.add(id); } else open.delete(id);
      toggle.setAttribute('aria-expanded', String(on));
      panel.hidden = !on;
    });
    paint();
    const block = !a.block ? null : hooks.blockHref
      ? el('a.jr-code', { href: hooks.blockHref(a.block), dataset: { fk: `rb:${id}` } },
        el('span.sr-only', 'block '), a.block)
      : el('span.jr-code', el('span.sr-only', 'block '), a.block);
    return el('li.jr-rs', { dataset: { id } },
      el('div.jr-rs-row', markBox,
        el('div.jr-rs-b',
          el('p.jr-rs-l1',
            el('a.jr-rs-p', { href: problemHref(a.slug), dataset: { fk: `rp:${id}` } },
              a.num ? el('span.jr-num', `${a.num}.`) : null, ' ', el('span.jr-ttl', a.title || a.slug)),
            diffBadge(a.diff), block),
          how),
        toggle),
      panel);
  }

  /** Store a grade picked in a row's bar: one request at a time per attempt, the newest choice wins. On failure the
   *  bar and the row go back to what was stored. */
  async function save(a, value, ui) {
    const id = a.attempt_id;
    const s = saving.get(id) ?? { want: null, busy: false, stored: { grade: a.grade, miss: a.miss, graded: a.graded } };
    saving.set(id, s);
    s.want = value;
    s.row = a;                        // a redraw while a request is out hands in its own row: update that one
    s.ui = ui;
    if (s.busy) return;
    s.busy = true;
    try {
      while (s.want) {
        const v = s.want;
        s.want = null;
        try {
          await hooks.onGrade(id, v);
          s.stored = { grade: v.grade, miss: v.miss, graded: 1 };
          const missing = v.miss ? `, ${missLabel(v.miss).toLowerCase()} was missing` : '';
          if (!s.want) announce(`Saved: ${gradeLabel(v.grade)}${missing}.`);
        } catch (err) {
          s.want = null;
          s.ui.bar()?.set({ ...s.stored, graded: !!s.stored.graded });
          toast(`The grade could not be saved: ${err?.message || err}`, { kind: 'error' });
        }
        const r = s.row;
        if (r.grade !== s.stored.grade || r.miss !== s.stored.miss || !r.graded !== !s.stored.graded) {
          Object.assign(r, s.stored);
          s.ui.paint();
        }
      }
    } finally {
      s.busy = false;
      saving.delete(id);
    }
  }

  /* ── showing ── */

  /** What to give the focus back after a redraw: an input by name and value, anything else by its data-fk. */
  function focusKey() {
    const a = document.activeElement;
    if (!a || !root.contains(a)) return null;
    if (a.matches('input[name]')) return `input[name="${CSS.escape(a.name)}"][value="${CSS.escape(a.value)}"]`;
    const fk = a.closest('[data-fk]')?.dataset.fk;
    if (fk) return `[data-fk="${CSS.escape(fk)}"]${a.matches('summary') ? ' > summary' : ''}`;
    return a === title ? '#jr-title' : null;
  }

  function show(d, c = climb) {
    const key = focusKey();
    const scroll = root.scrollTop;
    for (const det of body.querySelectorAll('details[data-fk]')) {
      if (det.open) disclosed.add(det.dataset.fk); else disclosed.delete(det.dataset.fk);
    }
    data = d;
    climb = c ?? null;
    const rungs = climb?.rungs ?? [];
    const rung = (i) => rungs.find((r) => r.id === i) ?? rungs[i];
    names = RUNG_KEYS.map((k, i) => rung(i)?.name ?? k[0].toUpperCase() + k.slice(1));
    tests = RUNG_KEYS.map((k, i) => rung(i)?.test ?? '');
    const words = new Map([...(climb?.flags ?? []), ...(d.flags ?? [])].map((f) => [f.id, f]));
    flags = Object.fromEntries(Object.entries(FLAG).map(([id, f]) => [id, { ...f, ...words.get(id) }]));
    body.classList.remove('loading');
    body.removeAttribute('aria-busy');
    renderTop(d);
    body.replaceChildren(againSection(d), climbSection(d), gradesSection(d), recentSection(d));
    root.scrollTop = scroll;
    if (key) root.querySelector(key)?.focus({ preventScroll: true });
  }

  function message(node) {
    data = null;
    body.classList.remove('loading');
    body.removeAttribute('aria-busy');
    body.replaceChildren(node);
  }

  function showLoading() {
    if (data) {
      body.classList.add('loading');            // the page shown stays, dimmed, until the new payload is drawn
      body.setAttribute('aria-busy', 'true');
      return;
    }
    summary.replaceChildren();
    message(el('div.jr-msg', el('p', 'Loading your journey…')));
    body.setAttribute('aria-busy', 'true');
  }

  function showError(text, retry) {
    summary.replaceChildren();
    message(el('div.jr-msg', { role: 'alert' }, el('p', text || 'The journey could not be loaded.'),
      typeof retry === 'function' ? el('button.btn', { type: 'button', onclick: () => retry() }, 'Try again') : null));
  }

  function focusTop() {
    title.focus({ preventScroll: true });
    root.scrollTop = 0;
  }

  return { show, showLoading, showError, focusTop, get data() { return data; } };
}
