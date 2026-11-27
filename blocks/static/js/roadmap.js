/* roadmap.js: the Roadmap view (#/<track>/roadmap and #/<track>/roadmap/<goal>): the recommended path through a track
 * to a goal milestone, from /api/roadmap (docs/CONTRACT.md section 10), as one vertical list. Owner: frontend.
 *
 * At the top, held while the list scrolls: the view switch (Graph, Blocks, Roadmap), the goals as tabs (each a link to
 * its own roadmap: its name, ✓ once reached, "your next goal" on the one the server picks by default), "Show on map",
 * and a summary of the path (blocks done and solid, problems, rough hours, where you are, weak blocks to review).
 * Then one section per stage: its milestone, description and endpoint bar, a progress bar; one row per block in step
 * order (state glyph, code and name, chapter, what it is, what it comes after, rough minutes, its learn and practice
 * problems, how many are held back); and its checkpoint: unseen problems listed without their blocks, on purpose.
 * "You are here" marks the first block not done, with a Continue button to its next problem.
 *
 * Long paths stay fast: the stages up to the one you are in are built at once and the marker is scrolled into view;
 * the stages after it start collapsed and are built afterwards in idle slices, hidden until found (find in page still
 * reaches them where the browser supports it); expanding a stage that is not built yet builds it at once.
 *
 *   createRoadmap(host, hooks) -> view          host: the scroll container (section#roadmap-view)
 *     hooks: onPick(blockId)      a block row was chosen: show the block in the side panel (the roadmap stays)
 *            onView(mode)         the view switch: 'graph' | 'blocks'
 *            onShowOnMap()        the "Show on map" button
 *            goalHref(goalId)     the hash of a goal's roadmap
 *     view.show(data, {selected, chapters: Map(chapter id -> index), scroll: 'here' | 'keep' | <px>})
 *                                 draw a payload; the same payload again only restores the selection and the scroll
 *     view.busy(trackId, name)    a payload is on its way: the one shown dims, or the header says what is loading
 *     view.message(text, actions) a sentence (an error) in place of the path; the header stays
 *     view.setSelected(id)        mark the block shown in the side panel
 *     view.reveal(id, {focus}) -> bool   scroll a block's row into view (opening its stage); false when not on the path
 *     view.focusHere()            move the keyboard focus to the "you are here" step (else the title)
 *     view.data                   the payload shown (null while a message is)
 *
 *   nextProblem(data) -> problem | null    the problem `next.slug` names, with its number, title, status and pool
 *   problemLink(p, {next}) -> <a>          a compact link to the problem's workspace (#/p/<slug>)
 *   defaultGoal(goals) -> id | null        the goal the server picks when none is asked for
 *   hours(minutes) -> '12 h' | '55 min'
 */
import { el, fill, STATE, stateDot, msTag, milestoneColour } from './ui.js';
import { chapterHue } from './map.js';

const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const STATUS = { accepted: 'Accepted', failed: 'Failed', unseen: 'Not attempted' };
const ESTIMATE = 'A rough estimate: Easy 15, Medium 30, Hard 45 minutes a problem, plus 10 minutes of reading a block';
const UNSEEN_POOL = 'From the unseen pool: one of the block’s held-back problems, recommended because it has few practice problems';

const reduced = () => matchMedia('(prefers-reduced-motion: reduce)').matches;
/** Wait for an idle moment (a slice of background work), or a frame where requestIdleCallback is missing. */
const idle = () => new Promise((resolve) => {
  if (typeof requestIdleCallback === 'function') requestIdleCallback(() => resolve(), { timeout: 150 });
  else setTimeout(resolve, 16);
});
const capital = (s) => (s ? s[0].toUpperCase() + s.slice(1) : '');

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
  return p ?? { slug: n.slug, num: 0, title: n.slug, pool: n.pool ?? null };
}

export function problemLink(p, { next = false } = {}) {
  const status = p.status ?? null;
  const unseenPool = p.pool === 'unseen';
  return el('a.rm-prob', {
    href: `#/p/${encodeURIComponent(p.slug)}`, class: [next ? 'next' : null, unseenPool ? 'pool-unseen' : null],
    title: [`${p.num ? `${p.num}. ` : ''}${p.title || p.slug}`, DIFF[p.diff], p.premium ? 'LeetCode Premium' : null,
      status ? STATUS[status] ?? status : null, unseenPool ? 'from the unseen pool' : null].filter(Boolean).join(' · '),
  },
  status ? stateDot(status, STATUS[status] ?? status) : null,
  p.num ? el('span.num', p.num) : null,
  el('span.ttl', p.title || p.slug),
  unseenPool ? el('span.pool', 'unseen pool') : null,
  p.premium ? el('span.prem', 'premium') : null,
  el('span.diff', { dataset: { d: p.diff }, 'aria-hidden': 'true' }, p.diff ?? ''),
  DIFF[p.diff] ? el('span.sr-only', `, ${DIFF[p.diff]}`) : null);
}

export function createRoadmap(host, hooks = {}) {
  const viewButton = (mode, text, title) => el('button.btn', {
    type: 'button', 'aria-pressed': String(mode === 'roadmap'), title,
    onclick: mode === 'roadmap' ? null : () => hooks.onView?.(mode),
  }, text);
  const title = el('h2.rm-title#rm-title', { tabindex: '-1' }, 'Roadmap');
  const mapButton = el('button.btn', {
    type: 'button', title: 'Draw this path on the graph: numbered steps, a line through them, everything else stepped back',
    onclick: () => hooks.onShowOnMap?.(),
  }, 'Show on map');
  const goalsNav = el('nav.rm-goals', { 'aria-label': 'Goal' });
  const summary = el('div.rm-sum');
  const top = el('header.rm-top', el('div.rm-in',
    el('div.rm-row',
      el('div.rm-switch', { role: 'group', 'aria-label': 'View' },
        viewButton('graph', 'Graph', 'Nodes and links, held by physics'),
        viewButton('blocks', 'Blocks', 'Blocks as rectangles in rows by level'),
        viewButton('roadmap', 'Roadmap', 'The recommended path to a goal, step by step')),
      goalsNav, el('span.rm-grow'), mapButton),
    el('div.rm-row2', title, summary)));
  const body = el('div.rm-body.rm-in');
  host.replaceChildren(top, body);
  // the held header never covers what keyboard focus or a scroll brings into view
  new ResizeObserver(() => { host.style.scrollPaddingTop = `${top.offsetHeight + 10}px`; }).observe(top);

  let data = null;
  let selected = null;
  let chapters = new Map();
  let token = 0;
  let stages = [];                // [{s, i, key, section, toggle, body, inner, built, open}]
  let rows = new Map();           // block id -> li
  const choice = new Map();       // `${track}|${milestone id}` -> open, as the learner left it (this page session)

  /* ── header ── */

  function renderTop(d) {
    title.textContent = `${d.track?.name ?? ''} roadmap`.trim();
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

    const t = d.totals ?? {};
    const goal = goals.find((g) => g.id === d.goal);
    const here = d.next ? blockOf(d, d.next.block_id) : null;
    const n = t.blocks || 0;
    const pct = (k) => (n ? `${(100 * (k || 0)) / n}%` : '0%');
    const review = d.review ?? [];
    fill(summary,
      el('p.rm-sumline',
        goal ? el('span.sr-only', `To ${goal.id} ${goal.name}: `) : 'The whole track: ',
        d.personal ? [el('b', t.done ?? t.solid ?? 0), ` of ${n} blocks done`, t.solid != null ? ` (${t.solid} solid)` : '']
          : `${n} blocks`,
        ` · ${t.problems ?? 0} problems · `, el('span', { title: ESTIMATE }, `about ${hours(t.minutes)}`)),
      d.personal ? el('span.meter.rm-meter', { 'aria-hidden': 'true' },
        el('i', { style: { width: pct(t.solid) } }),
        el('i.done', { style: { width: pct(Math.max(0, (t.done ?? 0) - (t.solid ?? 0))) } })) : null,
      here ? el('button.rm-herelink', { type: 'button', title: 'Scroll to your step', onclick: () => reveal(here.id, { focus: true }) },
        el('span.rm-dot', { 'aria-hidden': 'true' }), el('span', 'You are here: ', el('b', `step ${here.step}`), `, ${here.code} ${here.short}`))
        : d.personal && n ? el('span.rm-done', '✓ Every block on this path is done') : null,
      review.length ? el('span.rm-review', { role: 'group', 'aria-label': 'Weak blocks before your step: review them' },
        el('span.rm-rlab', 'Review'),
        review.map((code) => {
          const b = d.stages.flatMap((s) => s.blocks).find((x) => x.code === code);
          return el('button.rm-rcode', { type: 'button', title: b ? `${b.code} ${b.name}: weak. Show it` : code, onclick: () => b && reveal(b.id, { focus: true }) }, code);
        })) : null);
  }

  /* ── stages ── */

  function shell(s, i, hereStage) {
    const m = s.milestone ?? {};
    const key = `${data.track?.id}|${m.id || ''}`;
    const open = choice.get(key) ?? (hereStage < 0 || i <= hereStage);
    const msIndex = m.id ? (data.goals ?? []).findIndex((g) => g.id === m.id) : -1;
    const n = s.blocks.length;
    const solid = s.solid ?? s.blocks.filter((b) => b.state === 'solid').length;
    const done = s.blocks.filter((b) => b.done).length;
    const id = `rm-stage-${i}`;
    const toggle = el('button.rm-toggle', { type: 'button', 'aria-expanded': String(open) },
      el('span.rm-chev', { 'aria-hidden': 'true' }),
      m.id ? [el('span.rm-kicker', `Stage ${i + 1}`), msTag(m.id, msIndex), el('span.rm-sname', m.name)]
        : el('span.rm-sname', `Every block of ${m.name || data.track?.name || 'the track'}`),
      m.reached ? el('span.rm-reached', '✓ reached') : null,
      m.id && m.id === data.goal ? el('span.rm-isgoal', 'the goal') : null);
    const meta = el('p.rm-smeta',
      data.personal ? el('span.meter.rm-meter', { 'aria-hidden': 'true' },
        el('i', { style: { width: `${n ? (100 * solid) / n : 0}%` } }),
        el('i.done', { style: { width: `${n ? (100 * Math.max(0, done - solid)) / n : 0}%` } })) : null,
      data.personal ? el('span', el('b', done), ` of ${n} done · ${solid} solid`) : el('span', `${n} blocks`),
      el('span', { title: ESTIMATE }, `about ${hours(s.minutes)}`),
      s.checkpoint?.length ? el('span', `checkpoint of ${s.checkpoint.length}`) : null);
    const inner = el('div.rm-sin');
    const bodyEl = el('div.rm-sbody', { id: `${id}-body` }, inner);
    if (!open) bodyEl.setAttribute('hidden', 'until-found');
    const section = el('div.rm-stage', {                    // its heading names it (no landmark per stage)
      class: [open ? null : 'closed', m.reached ? 'reached' : null],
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
      m.bar ? el('p.rm-endpoint', el('span.rm-lab', 'Endpoint'), ' ', m.bar) : null,
      s.blocks.length ? el('ol.rm-steps', s.blocks.map(stepRow)) : el('p.rm-note', 'No blocks in this stage.'),
      checkpoint(s, x.i));
  }

  function stepRow(b) {
    const st = STATE[b.state] ? b.state : 'unseen';
    const here = b.id === data.next?.block_id;
    const sel = b.id === selected;
    const learn = b.problems?.learn ?? [];
    const practice = b.problems?.practice ?? [];
    const held = b.problems?.cold_held_back ?? 0;
    const others = Math.max(0, (b.problems?.total ?? 0) - learn.length - practice.length - held);
    const nextSlug = here ? data.next.slug : null;
    const tier = (label, hint, list) => (list.length ? el('div.rm-tier',
      el('span.rm-tl', { title: hint }, label),
      el('div.rm-chips', list.map((p) => problemLink(p, { next: p.slug === nextSlug })))) : null);
    const ci = chapters.get(b.chapter);
    const row = el('li.rm-step', { class: [here ? 'here' : null, sel ? 'sel' : null, b.done ? 'done' : null], dataset: { id: b.id } },
      el('span.rm-n', { 'aria-hidden': 'true' }, b.step),
      el('div.rm-b',
        el('div.rm-l1',
          el('span.sr-only', `Step ${b.step}: `),
          data.personal ? stateDot(st) : null,
          el('button.rm-pick', { type: 'button', 'aria-current': sel ? 'true' : null, title: `${b.name}. Show it in the side panel` },
            el('span.rm-code', b.code), el('span.rm-short', b.short || b.name)),
          b.done ? el('span.rm-donetag', { title: st === 'solid' ? 'Solid' : 'Every problem recommended for it is solved' }, '✓ done') : null,
          !b.done && b.open ? el('span.rm-open', { title: 'Everything it needs is solid: ready to learn' }, 'open') : null,
          here ? el('strong.rm-here', 'You are here') : null),
        el('p.rm-meta',
          el('span.rm-ch', ci != null ? el('i', { 'aria-hidden': 'true', style: { '--ch-h': chapterHue(ci) } }) : null,
            b.chapter_name || `Chapter ${b.chapter}`),
          el('span', b.needs?.length ? `after ${b.needs.join(', ')}` : 'needs nothing before it'),
          el('span', { title: ESTIMATE }, `about ${hours(b.minutes)}`)),
        b.what ? el('p.rm-what', b.what) : null,
        learn.length || practice.length
          ? el('div.rm-probs', tier('Learn', 'First contact, plain cue', learn), tier('Practice', 'The most asked; varied or combined cue', practice))
          : el('p.rm-note', 'No problems are labelled with this block yet: read its propositions in the side panel.'),
        held || others ? el('p.rm-note', [held ? `${held} more held back as unseen tests` : null,
          others ? `${others} more in its side panel` : null].filter(Boolean).join(' · ')) : null,
        here ? continueBox(b) : null));
    rows.set(b.id, row);
    return row;
  }

  function continueBox(b) {
    const p = nextProblem(data);
    const why = capital(data.next?.why ?? '');
    return el('div.rm-cont',
      p ? el('a.btn.primary.rm-go', { href: `#/p/${encodeURIComponent(p.slug)}` },
        'Continue: ', el('span.rm-go-t', `${p.num ? `${p.num}. ` : ''}${p.title || p.slug}`))
        : el('button.btn.primary.rm-go', { type: 'button', onclick: () => hooks.onPick?.(b.id) }, `Continue: read ${b.code} in the side panel`),
      el('p.rm-why', why ? `${why}.` : null,
        p?.pool === 'unseen' ? ' It comes from the unseen pool.' : null,
        p?.status === 'failed' ? ' Your last attempt at it failed: try it again.' : null));
  }

  function checkpoint(s, i) {
    const list = s.checkpoint ?? [];
    if (!list.length) return el('p.rm-note', 'No checkpoint: no unseen problems are held back in this stage.');
    const id = `rm-cp-${i}`;
    const solved = list.filter((p) => p.status === 'accepted').length;
    return el('div.rm-cp', { role: 'group', 'aria-labelledby': id },
      el('h4', { id }, 'Checkpoint', data.personal ? el('span.n', `${solved} of ${list.length} solved`) : null),
      el('p.rm-cp-why', 'Listed without their blocks on purpose: nothing names the technique, so solve them cold.'),
      el('div.rm-chips', list.map((p) => problemLink({ ...p, pool: null }))));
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

  function show(d, { selected: sel = null, chapters: ch, scroll = 'here' } = {}) {
    body.classList.remove('loading');
    body.removeAttribute('aria-busy');
    if (d === data && stages.length) {                      // the same payload: it is all there still
      setSelected(sel);
      if (typeof scroll === 'number') host.scrollTop = scroll;
      else if (scroll === 'here') scrollToRow(rows.get(d.next?.block_id));
      return;
    }
    const t = ++token;
    const keep = scroll === 'keep' ? host.scrollTop : typeof scroll === 'number' ? scroll : null;
    data = d;
    selected = sel;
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
    body.replaceChildren(...stages.map((x) => x.section));
    // At once: the stage you are in (else the first open one), scrolled to your step; every open stage when a scroll
    // position is restored. Then stage by stage in idle slices: the open ones above it (nearest first, keeping what
    // is shown in place), the open ones below, and last the collapsed ones (hidden until found).
    const first = stages[hereStage]?.open ? stages[hereStage] : stages.find((x) => x.open) ?? null;
    if (keep != null) {
      for (const x of stages) if (x.open) build(x);
      host.scrollTop = keep;
    } else {
      if (first) build(first);
      if (hereId && rows.has(hereId)) scrollToRow(rows.get(hereId));
      else host.scrollTop = 0;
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
    message(`Loading the ${name} roadmap…`, [], { quiet: true });
    title.textContent = `${name} roadmap`;
  }

  function message(text, actions = [], { quiet = false } = {}) {
    token++;
    data = null;
    stages = [];
    rows = new Map();
    body.classList.remove('loading');
    body.removeAttribute('aria-busy');
    goalsNav.hidden = true;
    summary.replaceChildren();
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
    const row = rows.get(data?.next?.block_id);
    const target = row?.querySelector('.rm-go') ?? row?.querySelector('.rm-pick') ?? title;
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
