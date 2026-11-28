/* main.js: the page. Hash routes: #/ opens the path of the last track; #/<track>/roadmap[/<goal>] is the Path page
 * (what to do next); #/<track> is the Map, #/<track>/b/<code> a block of it, #/<track>/b/<code>/p<N> that block with
 * one proposition in focus, #/<track>/t/<id> a failure's trace, #/<track>/path[/<goal>] the path drawn on the map;
 * #/<track>/journey is the Journey page (how the solves went, the climb, what to solve again); #/p/<slug> is a
 * problem's workspace. This file holds the top bar (track, the three views, Continue, search, the AI model) and the
 * wiring between the map (two layouts of it: the web of nodes and the grid of blocks; `map` is whichever shows, both
 * answer the same calls), the path, the journey, the side panel, the trace card and the workspace.
 *
 * What the page knows about the learner comes from four payloads per track: /api/graph (blocks, their standing, what
 * is done and open), /api/props (propositions and their reasoning steps), /api/roadmap (the path and its next step:
 * the Continue button and every "next" on the page come from it) and /api/climb (how far each proposition and block
 * has climbed). They are fetched again after every attempt and every change of a grade.
 *
 * Milestones (a track that has them): the map's bar has one toggle per milestone. Choosing one focuses the map on it
 * (every block outside steps back, and the fitted view frames it) until the learner leaves the focus: the same
 * toggle, the focus bar on the map, or Esc. The focus is remembered per track (localStorage
 * `blocks.msFocus.<track>`). A track without milestones shows none of this.
 */
import { api } from './api.js';
import { el, fill, toast, STATE, stateDot, announce, ago, milestoneInfo, milestoneColour, msTag, msBar } from './ui.js';
import { createMap, chapterHue } from './map.js';
import { createGraph } from './graph.js';
import { createGraphControls } from './graph-controls.js';
import { createTooltip } from './tooltip.js';
import { renderBlock, renderOverview, renderBlockError } from './panel.js';
import { createChat } from './chat.js';
import { createAIPicker } from './ai-picker.js';
import { createSearch } from './search.js';
import { renderTraceCard, verdictLabel } from './trace.js';
import { createRoadmap, nextProblem } from './roadmap.js';

const $ = (id) => document.getElementById(id);
const store = {
  get(key, fallback) {
    try { const v = localStorage.getItem(`blocks.${key}`); return v == null ? fallback : JSON.parse(v); } catch { return fallback; }
  },
  set(key, value) {
    try { localStorage.setItem(`blocks.${key}`, JSON.stringify(value)); } catch { /* private mode: not kept */ }
  },
};

const S = {
  tracks: [],
  track: null,            // the track whose graph is loaded
  graph: null,
  props: null,            // the /api/props payload of the track (propositions and their chains)
  route: { view: 'map', track: null, block: null, trace: null },
  selected: null,         // global block id shown in the Block tab
  prop: null,             // a proposition picked in the graph: the Block tab scrolls to it
  detail: null,
  trace: null,            // the /api/trace payload while a trace is lit
  traceBusy: null,
  traceError: null,
  ai: null,
  workspace: null,        // {unmount()} of the mounted workspace
  workSlug: null,
  view: null,
  spot: false,
  msFocus: null,          // the milestone id the map is focused on, or null
  climb: null,            // the /api/climb payload of the track: how far each proposition and block has climbed
  again: null,            // {track: [...]}: the journey's "solve again" rows, for the Path page; dropped when the record moves
  home: null,             // the loaded track's default roadmap, for the side panel's "Next step": {data} | {error}
  roadmap: null,          // the /api/roadmap payload drawn in the Roadmap view
  mapPath: null,          // the payload whose path is drawn on the map (#/<track>/path/<goal>)
  goalOf: {},             // track -> the goal last opened in the Roadmap view (this page session)
};

const codeOf = (id) => id.split(':').slice(1).join(':');
const trackOf = (id) => id.split(':')[0];
/** The page of a block; with `prop` (a proposition's id) that proposition is in focus: #/sql/b/S2.1/p7 */
const blockHash = (id, prop = null) => `#/${trackOf(id)}/b/${encodeURIComponent(codeOf(id))}${prop ? `/${prop.split('/').pop()}` : ''}`;
const journeyHash = (track) => `#/${track}/journey`;
const apiId = (id) => encodeURIComponent(id).replace(/%3A/gi, ':');
const roadmapHash = (track, goal) => `#/${track}/roadmap${goal ? `/${encodeURIComponent(goal)}` : ''}`;
const pathHash = (track, goal) => `#/${track}/path${goal ? `/${encodeURIComponent(goal)}` : ''}`;
/** True when the element that had the keyboard focus is gone or hidden: a view switch took it away. (Nothing
 *  focused before, as on the first load, is not a loss: the page does not take the focus then.) */
const focusLost = (prior) => !!prior && prior !== document.body && prior !== document.documentElement
  && (!prior.isConnected || (prior.checkVisibility ? !prior.checkVisibility() : false));
const nothingFocused = () => !document.activeElement || document.activeElement === document.body || focusLost(document.activeElement);

/* ───────────────────────── routing ───────────────────────── */

function parseRoute() {
  let parts;
  try {
    parts = location.hash.replace(/^#\/?/, '').split('/').filter(Boolean).map(decodeURIComponent);
  } catch {
    parts = [];
  }
  if (parts[0] === 'p' && parts[1]) return { view: 'problem', slug: parts[1] };
  if (parts[1] === 'roadmap') return { view: 'roadmap', track: parts[0], goal: parts[2] ?? null };
  if (parts[1] === 'journey') return { view: 'journey', track: parts[0] };
  const r = { view: 'map', track: parts[0] ?? null, block: null, prop: null, trace: null, path: null, bare: !parts.length };
  if (parts[1] === 'b' && parts[2]) {
    const rest = parts.slice(2);
    if (rest.length > 1 && /^p\d+$/.test(rest.at(-1))) r.prop = rest.pop();     // a proposition of the block, in focus
    r.block = rest.join('/');
  }
  if (parts[1] === 't' && /^\d+$/.test(parts[2] ?? '')) r.trace = Number(parts[2]);
  if (parts[1] === 'path') r.path = { goal: parts[2] ?? null };
  return r;
}

function go(hash, { replace = false } = {}) {
  if (location.hash === hash) return;
  if (replace) {
    history.replaceState(null, '', location.pathname + location.search + hash);
    onRoute();
  } else {
    location.hash = hash;
  }
}

const defaultTrack = () => {
  const last = store.get('track', null);
  return S.tracks.find((t) => t.id === last)?.id ?? S.tracks[0]?.id ?? 'sql';
};

let routeSeq = 0;
async function onRoute() {
  const r = parseRoute();
  const seq = ++routeSeq;
  const prior = document.activeElement;
  const onTrack = r.view === 'map' || r.view === 'roadmap' || r.view === 'journey';
  if (onTrack && (!r.track || (S.tracks.length && !S.tracks.some((t) => t.id === r.track)))) {
    if (r.track) toast(`There is no track called “${r.track}”.`, { kind: 'error' });
    // the app opens on the path: what to do next (the map is one click away)
    go(r.bare || r.view === 'roadmap' ? roadmapHash(defaultTrack()) : r.view === 'journey' ? journeyHash(defaultTrack())
      : `#/${defaultTrack()}`, { replace: true });
    return;
  }
  S.route = r;
  const track = onTrack ? r.track : (S.track ?? defaultTrack());
  let shown = Promise.resolve();
  if (r.view !== 'roadmap') shown = showView(r.view); // the roadmap switches in once its payload is drawn,
  else if (track !== S.track || !S.graph) {          // or at once when a whole track has to load first
    const name = S.tracks.find((t) => t.id === track)?.name ?? track;
    showView('roadmap', () => roadmapView.busy(track, name));
  }
  renderTracks();
  renderNav();
  if (track !== S.track || !S.graph) await loadTrack(track);
  if (seq !== routeSeq) return;
  if (!r.path) clearPath();
  renderNav();
  renderContinue();

  if (r.view === 'problem') {
    document.title = `${r.slug} · blocks`;
    await mountWorkspace(r.slug);
    chat.sync();
    return;
  }
  unmountWorkspace();
  if (r.view === 'roadmap') {
    closeTrace();
    await openRoadmap(r.goal, seq, { prior });
    renderNav();                             // the goal it opened on
    chat.sync();
    return;
  }
  if (r.view === 'journey') {
    closeTrace();
    await openJourney(seq);
    chat.sync();
    return;
  }
  document.title = `${S.graph?.track.name ?? track} · blocks`;
  if (!S.graph) return;
  if (r.trace != null) {
    await openTrace(r.trace);
  } else {
    closeTrace();
    const id = r.block ? `${track}:${r.block}` : null;
    if (id && !S.graph.blocks.some((b) => b.id === id)) {
      toast(`There is no block ${r.block} in ${S.graph.track.name}.`, { kind: 'error' });
      go(`#/${track}`, { replace: true });
      return;
    }
    if (r.path) await openPath(r.path.goal, seq, { prior });   // the selection stays: blocks are looked at on the path
    else {
      S.prop = id && r.prop ? `${id}/${r.prop}` : null;
      select(id, { reveal: true });
    }
  }
  if (seq !== routeSeq) return;
  renderStrip();
  renderFocusBar();                        // a trace or a path suspends the focus: its bar steps aside meanwhile
  chat.sync();
  await shown;
  if (seq === routeSeq && focusLost(prior) && nothingFocused()) map.focus?.();   // what had the focus went away
}

let roadmapLeft = null;                    // {data, top}: where the roadmap was scrolled when the page left it
/** Show one of the main views; `update` changes the page in the same step (inside the view transition, when there
 *  is one). Resolves once the view is in place. */
function showView(view, update) {
  const apply = () => {
    $('map-view').hidden = view !== 'map';
    $('work-view').hidden = view !== 'problem';
    $('roadmap-view').hidden = view !== 'roadmap';
    $('journey-view').hidden = view !== 'journey';
    update?.();
  };
  if (S.view === 'roadmap' && view !== 'roadmap') roadmapLeft = { data: roadmapView.data, top: $('roadmap-view').scrollTop };
  const first = S.view == null;
  const same = S.view === view;
  S.view = view;
  if (first || same || !document.startViewTransition || matchMedia('(prefers-reduced-motion: reduce)').matches) {
    apply();
    return Promise.resolve();
  }
  return document.startViewTransition(apply).updateCallbackDone.catch((err) => console.error(err));
}

/* ───────────────────────── data ───────────────────────── */

function mapMessage(text, actions = []) {
  const box = $('map-msg');
  box.hidden = !text;
  $('map-tools').hidden = !!text;
  $('graph-bar').hidden = !!text || mapMode !== 'graph';
  if (text) fill(box, el('p', text), actions);
}

async function loadTrack(track) {
  clearPath();
  S.track = track;
  S.graph = null;
  S.props = null;
  S.selected = null;
  S.prop = null;
  S.detail = null;
  S.trace = null;
  S.msFocus = null;
  S.home = null;
  S.roadmap = null;
  S.climb = null;
  renderBlockTab();                        // the old track's panel does not linger while the new one loads
  try {
    [S.graph, S.props, S.home, S.climb] = await Promise.all([
      api.get(`/api/graph?track=${encodeURIComponent(track)}`),
      api.get(`/api/props?track=${encodeURIComponent(track)}`).catch(() => null),     // the graph works without them
      homeRoadmap(track),                                                            // and without a roadmap
      api.get(`/api/climb?track=${encodeURIComponent(track)}`).catch(() => null),     // and without the climb
    ]);
  } catch (err) {
    mapMessage(`The map could not be loaded: ${err.message}`, [
      el('button.btn', { type: 'button', onclick: () => { routeSeq++; loadTrack(track).then(onRoute); } }, 'Try again'),
      api.fixtures ? null : el('a.btn.ghost', { href: `${location.pathname}?fixtures=1${location.hash}` }, 'Open with sample data'),
    ]);
    renderProgress();
    renderMilestones();
    renderFocusBar();
    renderBlockTab();
    return;
  }
  mapMessage(S.graph.blocks.length ? '' : `${S.graph.track.name} has no blocks yet. Load its curriculum: uv run python -m blocks load ${track}`);
  store.set('track', track);
  $('needs-only').checked = store.get(`needsOnly.${track}`, track === 'dsa');
  S.spot = false;
  S.msFocus = storedFocus();
  syncView();
  chat.setTrack(track);
}

function applyGraph() {
  if (S.msFocus && !milestoneInfo(S.graph).byId.has(S.msFocus)) S.msFocus = null;   // the curriculum changed under it
  try {                                    // a fault in drawing the map must not take the panel and the other views with it
    map.setMilestoneFocus(S.msFocus);
    map.setGraph(S.graph, S.props ?? undefined);
    map.setClimb?.(S.climb);
    if (S.selected) map.setSelected(S.selected, { prop: S.prop });
  } catch (err) {
    console.error(err);
    mapMessage(`The map could not be drawn: ${err.message}`, [
      el('button.btn', { type: 'button', onclick: () => location.reload() }, 'Reload')]);
  }
  renderContinue();
  renderProgress();
  renderMilestones();
  renderFocusBar();
  renderLegend();
  renderStrip();
  renderBlockTab();
}

/* The legend's lists that depend on the track: its chapters, and its milestones (hidden when it has none). */
function renderLegend() {
  $('legend-chapters').replaceChildren(...S.graph.chapters.map((c, i) => el('span', el('i', { style: { '--ch-h': chapterHue(i) } }), c.name)));
  const info = milestoneInfo(S.graph);
  $('legend-ms').hidden = !info.has;
  $('legend-milestones').replaceChildren(...info.list.flatMap((m, i) => [
    msTag(m.id, i), el('span', el('b', m.name), ` · ${m.done ?? m.solid}/${m.blocks} done`), el('span.ms-status', MS_STATUS[info.status(m.id)] ?? '')]));
}

/** The zoom readout: what it shows is also what it is called (its press goes back to 100%). */
function showZoom(k) {
  const pct = `${Math.round(k * 100)}%`;
  const node = $('zoom-val');
  node.textContent = pct;
  node.setAttribute('aria-label', `${pct} zoom: back to 100%`);
  node.title = 'Back to 100%';
}

/* Bring the view that is showing up to date with everything the page knows (after a track load or a view switch). */
function syncView() {
  if (!S.graph) return;
  map.setNeedsOnly($('needs-only').checked);
  applyGraph();
  map.spotlightOpen(S.spot);
  if (S.trace && S.route.trace != null) lightTrace();
  if (S.mapPath && S.route.path) lightPath({ frame: true });
  showZoom(map.view.k);
  controls.sync();
}

function setMapMode(mode) {
  mapMode = mode === 'blocks' ? 'blocks' : 'graph';
  store.set('view', mapMode);
  map = mapMode === 'graph' ? graphView : blocksView;
  $('map-stage').dataset.view = mapMode;
  $('graph').hidden = mapMode !== 'graph';
  $('map').hidden = mapMode !== 'blocks';
  $('graph-bar').hidden = mapMode !== 'graph' || !$('map-msg').hidden;
  $('graph-actions').hidden = mapMode !== 'graph';
  $('needs-only-box').hidden = mapMode === 'graph';
  $('view-graph').setAttribute('aria-pressed', String(mapMode === 'graph'));
  $('view-blocks').setAttribute('aria-pressed', String(mapMode === 'blocks'));
  syncView();
  showReadout(null);
}

async function refreshGraph() {
  if (!S.track) return;
  const track = S.track;
  forgetRoadmaps();                        // the states moved: every roadmap is asked for again
  S.again = null;
  try {
    const [graph, tracks, home, props, climb] = await Promise.all([
      api.get(`/api/graph?track=${encodeURIComponent(track)}`),
      api.get('/api/tracks').catch(() => S.tracks),
      homeRoadmap(track),
      api.get(`/api/props?track=${encodeURIComponent(track)}`).catch(() => S.props),   // their problem counts move too
      api.get(`/api/climb?track=${encodeURIComponent(track)}`).catch(() => S.climb),
    ]);
    if (track !== S.track) return;
    S.graph = graph;
    S.tracks = tracks;
    S.home = home;
    S.props = props;
    S.climb = climb;
    applyGraph();
    renderTracks();
    if (S.trace && S.route.trace != null) map.setTrace(S.trace, { ai: S.trace.ai?.block_id });
    if (S.selected) loadDetail(S.selected, { quiet: true });
    if (S.route.view === 'roadmap') openRoadmap(S.route.goal, routeSeq, { keep: true });
    if (S.route.view === 'journey') openJourney(routeSeq, { keep: true });
    if (S.route.view === 'map' && S.route.path) openPath(S.route.path.goal, routeSeq, { refresh: true });
    chat.sync();
  } catch (err) {
    toast(`The map could not be refreshed: ${err.message}`, { kind: 'error' });
  }
}

/* ───────────────────────── roadmap ───────────────────────── */

const roadmaps = { data: new Map(), pending: new Map(), gen: 0 };   // `${track}|${goal}` -> payload | Promise
const roadmapKey = (track, goal) => `${track}|${goal ?? ''}`;

function forgetRoadmaps() {
  roadmaps.data.clear();
  roadmaps.pending.clear();
  roadmaps.gen++;
}

/** The /api/roadmap payload of a track toward a goal (null: the server's default), asked for once per page session
 *  until the states move. A payload is kept under the goal it was asked for and under the goal it answers. */
function getRoadmap(track, goal) {
  const key = roadmapKey(track, goal);
  if (roadmaps.data.has(key)) return Promise.resolve(roadmaps.data.get(key));
  if (!roadmaps.pending.has(key)) {
    const gen = roadmaps.gen;
    const query = `/api/roadmap?track=${encodeURIComponent(track)}${goal ? `&goal=${encodeURIComponent(goal)}` : ''}`;
    roadmaps.pending.set(key, api.get(query).then((d) => {
      if (gen === roadmaps.gen) {
        roadmaps.pending.delete(key);
        roadmaps.data.set(key, d);
        roadmaps.data.set(roadmapKey(track, d.goal), d);
      }
      return d;
    }, (err) => {
      if (gen === roadmaps.gen) roadmaps.pending.delete(key);
      throw err;
    }));
  }
  return roadmaps.pending.get(key);
}

/** The track's default roadmap for the side panel's "Next step": never throws ({error} instead). */
const homeRoadmap = (track) => getRoadmap(track, null).then((data) => ({ data }), (err) => ({ error: err.message }));

const chapterIndex = () => new Map((S.graph?.chapters ?? []).map((c, i) => [c.id, i]));

/** Draw the roadmap toward `goal` in the Roadmap view. `keep`: the states moved while it shows (keep the scroll). */
async function openRoadmap(goal, seq, { prior = null, keep = false } = {}) {
  const track = S.track;
  const name = S.graph?.track.name ?? S.tracks.find((t) => t.id === track)?.name ?? track;
  document.title = `Path · ${name} · blocks`;
  const ready = roadmaps.data.get(roadmapKey(track, goal));
  if (!ready && !keep) await showView('roadmap', () => roadmapView.busy(track, name));
  let d;
  try {
    d = ready ?? await getRoadmap(track, goal);
  } catch (err) {
    if (seq !== routeSeq) return;
    const actions = err.status === 404 && goal
      ? [el('a.btn', { href: roadmapHash(track) }, 'Show the path to your next goal')]
      : [el('button.btn', { type: 'button', onclick: () => { forgetRoadmaps(); onRoute(); } }, 'Try again')];
    await showView('roadmap', () => roadmapView.message(`The path could not be loaded: ${err.message}`, actions));
    return;
  }
  if (seq !== routeSeq) return;
  S.roadmap = d;
  S.goalOf[track] = d.goal ?? null;
  const back = roadmapLeft?.data === d ? roadmapLeft.top : null;         // coming back to the same roadmap: as it was
  roadmapLeft = null;
  const options = (scroll) => ({
    selected: S.selected, chapters: chapterIndex(), scroll, climb: S.climb, again: S.again?.[track] ?? null,
  });
  await showView('roadmap', () => roadmapView.show(d, options(keep ? 'keep' : back ?? 'here')));
  if (prior && focusLost(prior)) roadmapView.focusHere();
  if (!S.again?.[track]) {                 // what to solve again comes with the journey: asked once, shown when it arrives
    api.get(`/api/journey?track=${encodeURIComponent(track)}`).then((j) => {
      (S.again ??= {})[track] = j.again ?? [];
      if (seq === routeSeq && S.roadmap === d && S.route.view === 'roadmap') roadmapView.show(d, options('keep'));
    }).catch(() => {});
  }
}

function showOnMap() {
  const d = S.roadmap;
  if (!d || !S.track) return;
  if (mapMode !== 'graph') setMapMode('graph');
  go(pathHash(S.track, d.goal));
}

/** The path of a roadmap as the map views draw it. */
function routeOf(d) {
  const info = milestoneInfo(S.graph);
  return {
    steps: d.stages.flatMap((s, i) => s.blocks.map((b) => ({ id: b.id, step: b.step, stage: i, done: !!b.done }))),
    stages: d.stages.map((s) => ({ ms: info.pos.get(s.milestone?.id) ?? -1 })),
    here: d.next?.block_id ?? null,
  };
}

/** Draw the path of #/<track>/path/<goal> on the map (the graph, or the blocks). */
async function openPath(goal, seq, { prior = null, refresh = false } = {}) {
  const track = S.track;
  let d;
  try {
    d = await getRoadmap(track, goal);
  } catch (err) {
    if (seq !== routeSeq) return;
    toast(`The path could not be drawn on the map: ${err.message}`, { kind: 'error' });
    go(`#/${track}`, { replace: true });
    return;
  }
  if (seq !== routeSeq || !S.route.path) return;
  const fresh = S.mapPath !== d && !refresh;
  S.mapPath = d;
  if (S.spot) setSpot(false);
  lightPath({ frame: fresh });
  renderPathBar();
  renderFocusBar();
  if (prior && focusLost(prior)) $('path-bar').querySelector('a')?.focus({ preventScroll: true });
}

function lightPath({ frame = false } = {}) {
  if (!S.mapPath || !S.graph) return;
  map.setRoute(routeOf(S.mapPath), { frame, inset: { top: 54 } });
}

function clearPath() {
  if (!S.mapPath && $('path-bar').hidden) return;
  S.mapPath = null;
  graphView.setRoute(null);
  blocksView.setRoute(null);
  renderPathBar();
}

const leavePath = () => go(S.selected ? blockHash(S.selected) : `#/${S.track}`);

/** On the map while a path is drawn: which goal, where you are on it, the way back to the roadmap and out. */
function renderPathBar() {
  const bar = $('path-bar');
  const d = S.route.view === 'map' && S.route.path ? S.mapPath : null;
  bar.hidden = !d;
  if (!d) return;
  const info = milestoneInfo(S.graph);
  const goal = (d.goals ?? []).find((g) => g.id === d.goal);
  const n = d.next;
  fill(bar,
    el('a.btn.small.primary', { href: roadmapHash(S.track, d.goal), title: 'The path, as you left it' },
      el('span', { 'aria-hidden': 'true' }, '‹'), 'Back to the path'),
    el('span.pb-what', 'Path to ', goal ? [msTag(goal.id, info.pos.get(goal.id)), el('b', goal.name)] : el('b', `the end of ${d.track?.name ?? 'the track'}`),
      el('span.pb-n', ` · ${d.totals?.blocks ?? 0} steps`)),
    n ? el('button.pb-here', {
      type: 'button', title: 'Show your step on the map',
      onclick: () => { select(n.block_id); map.reveal(n.block_id, { center: true, minK: 0.8 }); openPanel(); setTab('block'); },
    }, el('span.rm-dot', { 'aria-hidden': 'true' }), 'You are at step ', el('b', n.step), ` · ${n.code}`)
      : el('span.pb-n', 'every step done'),
    el('button.btn.small.ghost', { type: 'button', title: 'Leave the path on the map (Esc)', onclick: leavePath }, 'Hide path'));
}

/* ───────────────────────── journey ───────────────────────── */

let journeyView = null;            // the page of journey.js, made the first time it is opened

/** How the solves went, how far the climb has got, what to solve again (#/<track>/journey). */
async function openJourney(seq, { keep = false } = {}) {
  const track = S.track;
  document.title = `Journey · ${S.graph?.track.name ?? track} · blocks`;
  const host = $('journey-view');
  try {
    if (!journeyView) {
      const { createJourney } = await import('./journey.js');
      journeyView = createJourney(host, { onGrade: gradeAttempt, blockHref: (code) => `#/${S.track}/b/${encodeURIComponent(code)}` });
    }
    if (!keep) journeyView.showLoading?.();
    const [data, climb] = await Promise.all([
      api.get(`/api/journey?track=${encodeURIComponent(track)}`),
      S.climb ?? api.get(`/api/climb?track=${encodeURIComponent(track)}`),
    ]);
    if (seq !== routeSeq) return;
    S.climb = climb;
    (S.again ??= {})[track] = data.again ?? [];
    journeyView.show(data, climb);
    if (!keep && nothingFocused()) journeyView.focusTop?.();
  } catch (err) {
    if (seq !== routeSeq) return;
    if (journeyView?.showError) journeyView.showError(`The journey could not be loaded: ${err.message}`, () => onRoute());
    else fill(host, el('div.rm-in', el('p.empty', `The journey could not be shown: ${err.message}`)));
  }
}

/** Say how a solve went (or change it): the grade is stored, the evidence is derived again, every view follows. */
async function gradeAttempt(attemptId, body) {
  const out = await api.post(`/api/attempt/${attemptId}/grade`, body);
  await refreshGraph();
  return out;
}

/* ───────────────────────── top bar ───────────────────────── */

/* The three views of a track: the path (what to do next), the map (everything and how it is linked), the journey
   (how it went). The current one carries aria-current; the map's link remembers the block that was open. */
function renderNav() {
  const track = (S.route.view === 'problem' ? S.track : S.route.track) ?? S.track ?? defaultTrack();
  const set = (id, href, on) => {
    const a = $(id);
    a.setAttribute('href', href);
    if (on) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  };
  set('nav-path', roadmapHash(track, S.goalOf[track]), S.route.view === 'roadmap');
  set('nav-map', S.selected && trackOf(S.selected) === track ? blockHash(S.selected, S.prop) : `#/${track}`, S.route.view === 'map');
  set('nav-journey', journeyHash(track), S.route.view === 'journey');
}

/* The one button that is always there: the next problem on the path (or, when its block has none, the block). */
function renderContinue() {
  const a = $('continue');
  const d = S.home?.data;
  const n = d?.next;
  a.hidden = !n;
  if (!n) return;
  const p = nextProblem(d);
  const here = p ? S.route.view === 'problem' && S.route.slug === p.slug : S.route.view === 'map' && S.selected === n.block_id;
  a.setAttribute('href', p ? `#/p/${encodeURIComponent(p.slug)}` : blockHash(n.block_id));
  if (here) a.setAttribute('aria-current', 'page'); else a.removeAttribute('aria-current');
  const what = p ? `${p.num ? `${p.num}. ` : ''}${p.title || p.slug}` : `read ${n.short || n.code}`;
  a.title = `The next step on your path: ${n.code}${n.short ? ` ${n.short}` : ''}\n${what}`;
  fill(a, el('span.c-go', here ? 'You are on' : 'Continue'), el('span.c-what', el('b', n.code), ' ', what),
    el('span.c-arrow', { 'aria-hidden': 'true' }, '→'));
}

function renderTracks() {
  const current = S.route.view === 'problem' ? S.track : S.route.track;
  const stage = (ms) => (ms?.reached || ms?.next
    ? `\nMilestones: ${ms.reached ? `${ms.reached} reached` : 'none reached yet'}${ms.next ? `, next ${ms.next}` : ', every one reached'}` : '');
  $('tracks').replaceChildren(...S.tracks.map((t) => el('a', {
    href: S.route.view === 'roadmap' ? roadmapHash(t.id) : S.route.view === 'journey' ? journeyHash(t.id) : `#/${t.id}`,
    'aria-current': t.id === current ? 'page' : null,
    title: `${t.name}: ${t.blocks} blocks, ${t.labelled} labelled problems${stage(t.milestone)}\n${t.goal}`,
  }, t.name)));
}

function renderProgress() {
  const box = $('progress');
  if (!S.graph) { box.replaceChildren(); return; }
  const n = { solid: 0, shaky: 0, weak: 0, unseen: 0 };
  for (const b of S.graph.blocks) n[STATE[b.state] ? b.state : 'unseen']++;
  const total = S.graph.blocks.length || 1;
  const open = map.open.size;
  const order = ['solid', 'shaky', 'weak', 'unseen'];
  box.setAttribute('aria-label', `Progress: ${order.map((s) => `${n[s]} ${s}`).join(', ')}; ${open} open`);
  box.replaceChildren(
    el('div.progress-bar', { 'aria-hidden': 'true' }, order.filter((s) => n[s]).map((s) => el('i', { dataset: { state: s }, style: { flex: `${n[s]} 0 0` } }))),
    el('div.progress-nums',
      order.map((s) => el('span.pn', { title: `${n[s]} of ${total} blocks ${s}` }, stateDot(s), el('b', n[s]), el('span.lbl', s))),
      el('button.pn-open', { type: 'button', 'aria-pressed': String(S.spot), title: 'Open blocks: ready to learn. Click to spotlight them on the map.',
        onclick: () => setSpot(!S.spot) }, el('b', open), 'open')));
}

function setSpot(on) {
  S.spot = on;
  map.spotlightOpen(on);
  document.querySelector('.pn-open')?.setAttribute('aria-pressed', String(on));
  if (on && map.open.size) map.fitTo([...map.open], { maxK: 1 });
}

/* ── milestones: the strip, the focus ── */

const MS_STATUS = { reached: '✓ reached', next: 'next' };
const focusKey = (track) => `msFocus.${track}`;

/** The focus kept for the loaded track, when the track still has that milestone. */
function storedFocus() {
  const id = store.get(focusKey(S.track), null);
  return milestoneInfo(S.graph).byId.has(id) ? id : null;
}

/** Focus the map on milestone `id` (null: show every block). Choosing one frames its blocks. */
function setMsFocus(id) {
  const info = milestoneInfo(S.graph);
  const next = info.byId.has(id) ? id : null;
  if (next === S.msFocus) return;
  S.msFocus = next;
  if (S.track) store.set(focusKey(S.track), next);
  map.setMilestoneFocus(next);
  renderMilestones();
  renderFocusBar();
  const pane = $('blockpane');                         // the panel is drawn again: its focus control keeps the focus
  const key = pane.contains(document.activeElement) ? document.activeElement.dataset.focusKey : null;
  renderBlockTab();
  if (key) pane.querySelector(`[data-focus-key="${key}"]`)?.focus({ preventScroll: true });
  const m = next && info.byId.get(next);
  if (!m) {
    announce('Every block is shown again.');
    return;
  }
  announce(`The map is focused on ${m.id}, ${m.name}: ${m.done ?? m.solid} of ${m.blocks} blocks done. The blocks outside it step back.`);
  if (S.route.view === 'map' && S.route.trace == null && !S.route.path) {
    const ids = S.graph.blocks.filter((b) => b.milestone === next).map((b) => b.id);
    if (ids.length) map.fitTo(ids, { maxK: 1 });
  }
}
const toggleFocus = (id) => setMsFocus(S.msFocus === id ? null : id);

const msTip = createTooltip(document.body, { id: 'ms-tip', className: 'ms-tip' });

/** The card a strip segment shows on hover or keyboard focus. */
function msCard(id) {
  const info = milestoneInfo(S.graph);
  const m = info.byId.get(id);
  if (!m) return [];
  const status = info.status(id);
  return [
    el('div.gtip-head', msTag(m.id, info.pos.get(id)), el('b', m.name), MS_STATUS[status] ? el('span.ms-status', MS_STATUS[status]) : null),
    m.description ? el('p.gtip-def', m.description) : null,
    el('div.mst-progress', msBar(m), el('span', el('b', m.done ?? m.solid), ` of ${m.blocks} done`)),
    el('div.gtip-foot', 'How its blocks stand: ' + ['solid', 'shaky', 'weak', 'unseen'].map((s) => `${m[s]} ${s}`).join(' · ')),
    el('div.gtip-notes', S.msFocus === id ? 'The map is focused on it. Choose it again, or press Esc, to show every block.'
      : 'Choose it (click or Enter) to focus the map on it: the blocks outside it step back.'),
  ];
}

/** The strip: built once per set of milestones, then updated in place (a keyboard focus on it survives). */
let stripSig = null;
function renderMilestones() {
  const box = $('ms-strip');
  const info = milestoneInfo(S.graph);
  box.hidden = !info.has;
  const sig = info.list.map((m) => `${m.id}:${m.name}`).join('|');
  if (sig !== stripSig) {
    stripSig = sig;
    msTip.hide({ now: true });
    box.replaceChildren(...info.list.map((m, i) => el('button.ms-seg', {
      type: 'button', dataset: { id: m.id }, style: { '--ms-c': milestoneColour(i) },
    },
    el('span.ms-lab', { 'aria-hidden': 'true' }, el('i'), m.id, el('b.ms-done', '✓')),
    el('span.meter', { 'aria-hidden': 'true' }, el('i')))));
  }
  for (const seg of box.children) {
    const m = info.byId.get(seg.dataset.id);
    const status = info.status(m.id);
    seg.dataset.status = status;
    seg.setAttribute('aria-pressed', String(S.msFocus === m.id));
    seg.setAttribute('aria-label', `${m.id} ${m.name}: ${m.done ?? m.solid} of ${m.blocks} blocks done`
      + `${status === 'reached' ? ', reached' : status === 'next' ? ', the next milestone' : ''}`);
    seg.querySelector('.ms-done').hidden = status !== 'reached';
    seg.querySelector('.meter i').style.width = `${m.blocks ? Math.round((100 * (m.done ?? m.solid)) / m.blocks) : 0}%`;
  }
  if (msTip.key) msTip.refresh();
}

function setupMilestones() {
  const box = $('ms-strip');
  const segOf = (e) => e.target.closest?.('.ms-seg');
  const show = (seg) => {
    const r = seg.getBoundingClientRect();
    msTip.show(seg.dataset.id, () => msCard(seg.dataset.id), { x: r.left + r.width / 2, y: r.top + r.height / 2, r: r.height / 2, below: true });
  };
  box.addEventListener('click', (e) => {
    const seg = segOf(e);
    if (!seg) return;
    toggleFocus(seg.dataset.id);
    msTip.refresh();
  });
  box.addEventListener('pointerover', (e) => { if (e.pointerType === 'mouse' && segOf(e)) show(segOf(e)); });
  box.addEventListener('pointerout', (e) => { if (e.pointerType === 'mouse' && !e.relatedTarget?.closest?.('.ms-seg')) msTip.hide(); });
  box.addEventListener('focusin', (e) => { if (segOf(e)?.matches(':focus-visible')) show(segOf(e)); });
  box.addEventListener('focusout', () => msTip.hide());
}

/** On the map while it is focused: which milestone, how far along, and the way back to every block. */
function renderFocusBar() {
  const bar = $('ms-focusbar');
  const info = milestoneInfo(S.graph);
  const m = S.msFocus ? info.byId.get(S.msFocus) : null;
  bar.hidden = !m || S.route.trace != null || !!S.route.path;
  if (bar.hidden) return;
  fill(bar, msTag(m.id, info.pos.get(m.id)),
    el('span.mf-name', el('b', m.name), ' in focus'),
    el('span.mf-n', { title: `${m.done ?? m.solid} of its ${m.blocks} blocks are done; ${m.solid} of them stand solid` }, `${m.done ?? m.solid}/${m.blocks} done`),
    el('button.btn.small', {
      type: 'button', title: 'Leave the focus (Esc)',
      onclick: (e) => {
        const keyboard = document.activeElement === e.currentTarget;
        const id = S.msFocus;
        setMsFocus(null);                    // this bar goes: a keyboard user lands on the milestone's toggle
        if (keyboard) [...$('ms-strip').children].find((s) => s.dataset.id === id)?.focus();
      },
    }, 'Show every block'));
}

async function refreshAI() {
  try {
    S.ai = await api.get('/api/ai/status');
  } catch (err) {
    S.ai = { provider: '', model: '', available: false, why: err.message };
  }
  const node = $('ai-status');
  node.dataset.ai = S.ai.available ? 'on' : 'off';
  const text = S.ai.available
    ? `AI: ${[S.ai.provider, S.ai.model, S.ai.effort].filter(Boolean).join(' · ')}`
    : `AI unavailable: ${S.ai.why || 'no provider'}`;
  node.title = `${text}\nClick to choose the AI model`;
  node.setAttribute('aria-label', text);
  chat.setStatus(S.ai);
  if (S.trace) renderTrace();
}

/* search: code first, then words in the label and the name */
let search = null;                 // js/search.js: blocks at once from the loaded map, problems and propositions from /api/search

/** A block picked in the search box: open it where the page is (on the path it shows in the panel and its row). */
function openFoundBlock(b) {
  if (S.route.view === 'roadmap') {
    select(b.id);
    openPanel();
    setTab('block');
    const shown = roadmapView.data;
    if (shown && !roadmapView.reveal(b.id)) {
      const ms = milestoneInfo(S.graph).byId.get(b.milestone);
      const goal = shown.goals?.find((g) => g.id === shown.goal);
      toast(`${b.code} is not on the path to ${goal ? `${goal.id} ${goal.name}` : 'this goal'}${ms ? `: it belongs to ${ms.id} ${ms.name}` : ''}. It is open in the side panel.`);
    }
    return;
  }
  go(blockHash(b.id));
  if (S.route.view === 'map') map.reveal(b.id, { center: true, minK: 0.85 });
  openPanel();
  setTab('block');
}

function setupSearch() {
  search = createSearch({
    input: $('search'),
    list: $('search-list'),
    track: () => S.track,
    graph: () => S.graph,
    onMatches: (ids) => graphView.setMatches(ids),            // the map labels what matches while you type
    onPick: (hit) => {
      if (hit.kind === 'block') openFoundBlock(hit.item);
      else if (hit.kind === 'problem') go(`#/p/${encodeURIComponent(hit.slug)}`);
      else { go(`#/${hit.track}/b/${encodeURIComponent(hit.block)}/${hit.label}`); openPanel(); setTab('block'); }
    },
  });
}

/* ───────────────────────── side panel ───────────────────────── */

const memory = new Map();          // which problem tiers are open, kept between blocks

function setTab(name, { focus = false } = {}) {
  for (const key of ['block', 'ask']) {
    const on = key === name;
    const tab = $(`tab-${key}`);
    tab.setAttribute('aria-selected', String(on));
    tab.tabIndex = on ? 0 : -1;
    $(`panel-${key}`).hidden = !on;
    if (on && focus) tab.focus();
  }
  store.set('tab', name);
  if (name === 'ask' && S.ai == null) refreshAI();
}

function openPanel(open = true) {
  $('shell').dataset.panel = open ? 'open' : 'closed';
  $('panel-toggle').setAttribute('aria-expanded', String(open));
  store.set('panel', open);
}

function setupPanel() {
  $('tablist').addEventListener('click', (e) => {
    const tab = e.target.closest('[role="tab"]');
    if (tab) setTab(tab.id.slice(4));
  });
  $('tablist').addEventListener('keydown', (e) => {
    const order = ['block', 'ask'];
    const at = order.indexOf(document.activeElement?.id?.slice(4));
    if (at < 0) return;
    const next = { ArrowRight: (at + 1) % 2, ArrowLeft: (at + 1) % 2, Home: 0, End: 1 }[e.key];
    if (next == null) return;
    e.preventDefault();
    setTab(order[next], { focus: true });          // selection follows focus: showing a tab is instant
  });
  $('panel-toggle').addEventListener('click', () => openPanel($('shell').dataset.panel === 'closed'));
  $('ai-status').setAttribute('aria-haspopup', 'dialog');
  $('ai-status').addEventListener('click', (e) => aiPicker.toggle(e.currentTarget));

  const shell = $('shell');
  const handle = $('resizer');
  const setWidth = (px, keep = true) => {
    const w = Math.round(Math.min(Math.max(px, 280), window.innerWidth * 0.62));
    shell.style.setProperty('--panel-w', `${w}px`);
    handle.setAttribute('aria-valuenow', w);
    if (keep) store.set('panelW', w);
  };
  handle.setAttribute('aria-valuemin', 280);
  setWidth(store.get('panelW', 400), false);
  handle.addEventListener('pointerdown', (e) => {
    e.preventDefault();
    handle.setPointerCapture(e.pointerId);
    handle.classList.add('dragging');
    const move = (ev) => setWidth(window.innerWidth - ev.clientX - 3);
    const up = () => {
      handle.classList.remove('dragging');
      handle.removeEventListener('pointermove', move);
      handle.removeEventListener('pointerup', up);
      handle.removeEventListener('pointercancel', up);
    };
    handle.addEventListener('pointermove', move);
    handle.addEventListener('pointerup', up);
    handle.addEventListener('pointercancel', up);
  });
  handle.addEventListener('dblclick', () => setWidth(400));
  handle.addEventListener('keydown', (e) => {
    const now = $('panel').getBoundingClientRect().width;
    const next = { ArrowLeft: now + 24, ArrowRight: now - 24, Home: window.innerWidth, End: 280 }[e.key];
    if (next == null) return;
    e.preventDefault();
    setWidth(next);
  });

  openPanel(store.get('panel', !matchMedia('(width < 900px)').matches));   // in a narrow window it lies over the page: closed until asked for
  setTab(store.get('tab', 'block') === 'ask' ? 'ask' : 'block');
}

const panelCtx = () => ({
  graph: S.graph, open: map.open, memory, focus: S.msFocus, onFocus: toggleFocus, roadmap: S.home,
  climb: S.climb, prop: S.prop,                                  // the climb, and the proposition in focus
  onFocusProp: (prop) => {
    if (!S.selected) return;
    if (S.route.view === 'map' && S.route.trace == null && !S.route.path) { go(blockHash(S.selected, prop)); return; }
    S.prop = prop;                              // on the path, a trace or a drawn path: in place, the page stays
    map.setSelected(S.selected, { prop });
    renderBlockTab();
    showProp();
  },
});

/* In the Roadmap view a link to a block in the side panel shows that block and its row: the roadmap stays. */
function setupPanelLinks() {
  $('blockpane').addEventListener('click', (e) => {
    if (S.route.view !== 'roadmap' || e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    const a = e.target.closest('a[href^="#/"]');
    const m = a && /^#\/([^/]+)\/b\/(.+)$/.exec(a.getAttribute('href'));
    if (!m || m[1] !== S.track) return;
    e.preventDefault();
    let code;
    try { code = decodeURIComponent(m[2]); } catch { return; }
    const id = `${m[1]}:${code}`;
    select(id);
    roadmapView.reveal(id);
  });
  // What the pointer (or the keyboard focus) is on in the panel is lit on the map: a row that names a block, a
  // proposition, a premise in another block.
  const pane = $('blockpane');
  const targetOf = (e) => e.target.closest?.('[data-point-block], [data-point-prop]') ?? null;
  const point = (node) => {
    if (node === pointedRow) return;
    pointedRow = node;
    map.setPoint?.(node ? { block: node.dataset.pointBlock ?? S.selected, prop: node.dataset.pointProp ?? null } : null);
  };
  pane.addEventListener('pointerover', (e) => { if (e.pointerType === 'mouse') point(targetOf(e)); });
  pane.addEventListener('pointerleave', () => point(null));
  pane.addEventListener('focusin', (e) => { if (e.target.matches?.(':focus-visible')) point(targetOf(e)); });
  pane.addEventListener('focusout', () => point(null));
}

let pointedRow = null;             // the element of the panel the map is pointing at
function clearPoint() {
  pointedRow = null;
  blocksView.setPoint(null);
  graphView.setPoint(null);
}

/* The other way: what the pointer is on in the map is marked in the panel (its row under Builds on or Unlocks, its
   proposition). */
function markInPanel(at) {
  const pane = $('blockpane');
  for (const node of pane.querySelectorAll('.hot')) node.classList.remove('hot');
  if (!at) return;
  for (const node of pane.querySelectorAll('[data-point-block], [data-point-prop]')) {
    const prop = node.dataset.pointProp;
    const block = node.dataset.pointBlock;
    if (at.prop ? prop === at.prop : block === at.block && !prop) node.classList.add('hot');
  }
}

function renderBlockTab() {
  const pane = $('blockpane');
  $('tab-block-code').textContent = S.selected ? codeOf(S.selected) : '';
  clearPoint();                                 // the row it came from is about to be replaced
  if (!S.selected) renderOverview(pane, panelCtx());
  else if (S.detail?.id === S.selected) {
    const top = pane.scrollTop;
    renderBlock(pane, S.detail, panelCtx());
    pane.scrollTop = top;
  }
}

let detailSeq = 0;
async function loadDetail(id, { quiet = false } = {}) {
  const seq = ++detailSeq;
  const pane = $('blockpane');
  if (!quiet) pane.firstElementChild?.classList.add('loading');
  try {
    const d = await api.get(`/api/block/${apiId(id)}`);
    if (seq !== detailSeq || S.selected !== id) return;
    const fresh = S.detail?.id !== id;
    S.detail = d;
    renderBlockTab();
    if (fresh) pane.scrollTop = 0;
    if (fresh) showProp();
  } catch (err) {
    if (seq !== detailSeq || S.selected !== id) return;
    renderBlockError(pane, `${codeOf(id)} could not be loaded: ${err.message}`, () => loadDetail(id));
  }
}

/* A proposition picked in the graph: bring its row into view in the Block tab and mark it for a moment. */
function showProp() {
  if (!S.prop || S.detail?.id !== S.selected) return;
  const row = [...$('blockpane').querySelectorAll('.prop')].find((r) => r.dataset.id === S.prop);
  if (!row) return;
  const calm = matchMedia('(prefers-reduced-motion: reduce)').matches;
  row.scrollIntoView({ block: 'start', behavior: calm ? 'auto' : 'smooth' });   // its head clears the jump bar (scroll-margin)
  row.classList.remove('picked');
  requestAnimationFrame(() => row.classList.add('picked'));
}

function select(id, { reveal = false } = {}) {
  const changed = id !== S.selected;
  if (S.prop && !S.prop.startsWith(`${id}/`)) S.prop = null;
  S.selected = id;
  map.setSelected(id, { prop: S.prop });
  roadmapView.setSelected(id);
  if (id && reveal && changed) map.reveal(id);
  if (!id) {
    detailSeq++;
    S.detail = null;
    renderBlockTab();
    if (changed) $('blockpane').scrollTop = 0;   // the overview opens at its top, not where the block was scrolled
  } else if (changed || S.detail?.id !== id) {
    $('tab-block-code').textContent = codeOf(id);
    loadDetail(id);
  } else {
    renderBlockTab();                      // the same block: the proposition in focus may have changed
    showProp();
  }
  showReadout(null);
  renderNav();
  chat.sync();
}

/* ───────────────────────── map chrome ───────────────────────── */

function showReadout(block) {
  const b = block ?? (S.selected ? S.graph?.blocks.find((x) => x.id === S.selected) : null);
  const box = $('map-readout');
  box.hidden = !b || mapMode === 'graph';       // the graph labels its selection and has a hover card
  if (box.hidden) return;
  const chapter = S.graph.chapters.find((c) => c.id === b.chapter);
  const ms = milestoneInfo(S.graph);
  fill(box, stateDot(b.state), el('b', b.code), el('span.r-name', b.name),
    chapter ? el('span.r-ch', `· ${chapter.name}`) : null,
    el('span', `· L${b.level} · ${b.n_solved}/${b.n_problems}${map.open.has(b.id) ? ' · open' : ''}`),
    ms.byId.has(b.milestone) ? [el('span', '·'), msTag(b.milestone, ms.pos.get(b.milestone))] : null);
}

const dismissed = () => new Set(store.get('tracesDismissed', []));
const traceInfo = new Map();       // trace id -> attempt (number, title, verdict), fetched once for the strip

function renderStrip() {
  const strip = $('traces-strip');
  const gone = dismissed();
  const open = (S.graph?.open_traces ?? []).filter((t) => !gone.has(t.id));
  strip.hidden = !open.length;
  if (!open.length) return;
  strip.replaceChildren(el('span.ts-label', open.length === 1 ? 'Open trace' : `${open.length} open traces`), ...open.map((t) => {
    const a = traceInfo.get(t.id);
    const what = a ? `${verdictLabel(a.verdict)} on ${a.num || a.slug}` : `Failed on ${t.slug}`;
    return el('span.ts-item', { 'aria-current': S.route.trace === t.id ? 'true' : null },
      el('a', { href: `#/${trackOf(t.origin)}/t/${t.id}`, title: `${a?.title ?? t.slug} · ${ago(t.ts)}\nShow where this failure most plausibly comes from` },
        el('b', what), t.top ? `· likely ${codeOf(t.top)}` : null),
      el('button', { type: 'button', 'aria-label': `Hide trace ${t.id} from this strip`, title: 'Hide from this strip',
        onclick: () => { store.set('tracesDismissed', [...dismissed(), t.id].slice(-200)); renderStrip(); } }, '×'));
  }));
  for (const t of open) {
    if (traceInfo.has(t.id)) continue;
    traceInfo.set(t.id, null);
    api.get(`/api/trace/${t.id}`).then((full) => { traceInfo.set(t.id, full.attempt); renderStrip(); }).catch(() => {});
  }
}

function setupMapTools() {
  $('view-graph').addEventListener('click', () => setMapMode('graph'));
  $('view-blocks').addEventListener('click', () => setMapMode('blocks'));
  $('zoom-in').addEventListener('click', () => map.zoomBy(1.25));
  $('zoom-out').addEventListener('click', () => map.zoomBy(0.8));
  $('zoom-fit').addEventListener('click', () => map.fit());
  $('zoom-val').addEventListener('click', () => map.zoomBy(1 / map.view.k));
  $('needs-only').addEventListener('change', (e) => {
    map.setNeedsOnly(e.target.checked);
    if (S.track) store.set(`needsOnly.${S.track}`, e.target.checked);
  });
}

/* ───────────────────────── trace ───────────────────────── */

function renderTrace() {
  const card = $('trace-card');
  card.hidden = !S.trace || S.route.trace == null;
  if (card.hidden) return;
  renderTraceCard(card, S.trace, {
    busy: S.traceBusy,
    error: S.traceError,
    aiOff: S.ai?.available === false,
    symptoms: S.graph?.track.symptoms,
    onClose: () => go(S.selected ? blockHash(S.selected) : `#/${S.track}`),
    onHover: (id) => map.emphasize(id),
    onPick: (id) => { select(id, { reveal: true }); openPanel(); setTab('block'); },
    onAsk: () => { openPanel(); setTab('ask'); chat.compose('Explain this trace'); },
    onExplain: () => traceAction('explain', () => api.post(`/api/trace/${S.trace.id}/explain`)),
    onConfirm: (blockId) => traceAction(`confirm:${blockId}`, () => api.post(`/api/trace/${S.trace.id}/confirm`, { block_id: blockId }), blockId),
  });
}

async function traceAction(kind, call, confirmedId) {
  if (S.traceBusy || !S.trace) return;
  const id = S.trace.id;
  S.traceBusy = kind;
  S.traceError = null;
  renderTrace();
  try {
    const next = await call();
    if (S.trace?.id !== id) return;
    S.trace = next;
    map.setTrace(next, { ai: next.ai?.block_id });
    if (confirmedId) {
      toast(`Recorded: ${codeOf(confirmedId)} was the cause.`);
      refreshGraph();
    } else if (next.ai?.block_id) {
      map.reveal(next.ai.block_id);
      announce(`The AI points at ${codeOf(next.ai.block_id)}.`);
    }
  } catch (err) {
    if (S.trace?.id === id) S.traceError = err.message;
    if (kind === 'explain') refreshAI();
  } finally {
    S.traceBusy = null;
    renderTrace();
  }
}

async function openTrace(id) {
  if (S.trace?.id !== id) {
    S.traceError = null;
    S.traceBusy = null;
    try {
      const t = await api.get(`/api/trace/${id}`);
      if (S.route.trace !== id) return;
      S.trace = t;
      traceInfo.set(id, t.attempt ?? null);
    } catch (err) {
      toast(`Trace ${id} could not be opened: ${err.message}`, { kind: 'error' });
      go(`#/${S.track}`, { replace: true });
      return;
    }
  }
  const home = trackOf(S.trace.origin);
  if (home !== S.track) {                  // the link named the wrong track: the trace knows where it lives
    go(`#/${home}/t/${id}`, { replace: true });
    return;
  }
  lightTrace();
  renderTrace();
}

/* Draw the open trace on the view that is showing, framed beside the trace card. */
function lightTrace() {
  const wide = $('map-stage').clientWidth > 860;
  map.setTrace(S.trace, { ai: S.trace.ai?.block_id, frame: true, inset: { left: wide ? 370 : 0 } });
}

function closeTrace() {
  if (!S.trace && $('trace-card').hidden) return;
  S.trace = null;
  S.traceBusy = null;
  S.traceError = null;
  map.setTrace(null);
  renderTrace();
}

/* ───────────────────────── workspace (#/p/<slug>) ───────────────────────── */

let importTries = 0;

function workspaceMissing(slug, title, detail) {
  $('work-view').replaceChildren(el('div.work-missing',
    el('h2', title),
    el('p', detail),
    el('p', el('code', slug)),
    el('div', { style: 'display: flex; gap: 8px; justify-content: center' },
      el('a.btn', { href: `#/${S.track ?? defaultTrack()}` }, 'Back to the map'),
      el('button.btn.ghost', { type: 'button', onclick: () => { S.workSlug = null; mountWorkspace(slug); } }, 'Try again'))));
}

async function mountWorkspace(slug) {
  if (S.workSlug === slug && (S.workspace || $('work-view').firstChild)) return;
  unmountWorkspace();
  S.workSlug = slug;
  const view = $('work-view');
  view.replaceChildren(el('div.work-missing', el('p', 'Opening the workspace…')));
  let mod;
  try {
    // a failed import can be remembered by the browser for that URL, so a retry asks under a new one
    mod = await import(importTries++ ? `./workspace.js?retry=${importTries}` : './workspace.js');
    if (typeof mod.mount !== 'function') throw new Error('workspace.js has no mount()');
  } catch (err) {
    if (S.workSlug !== slug) return;
    console.info('workspace.js could not be loaded:', err.message);
    workspaceMissing(slug, 'Workspace not available yet', 'The problem workspace is still being built. The map, the block details and the chat work without it.');
    return;
  }
  if (S.workSlug !== slug) return;
  if (!document.querySelector('link[href$="workspace.css"]')) {
    document.head.append(el('link', { rel: 'stylesheet', href: '/static/workspace.css' }));
  }
  const host = el('div.work-host', { style: 'height: 100%' });
  view.replaceChildren(host);
  try {
    const handle = await mod.mount(host, slug, {
      onAttempt,
      onProblem: (problem) => { if (S.workSlug === slug) followTrack(problem?.track); },
      openTrace: (id) => go(`#/${S.track ?? defaultTrack()}/t/${id}`),
      openBlock: (globalId) => { go(blockHash(globalId)); openPanel(); setTab('block'); },
      openProp: (propId) => { go(blockHash(propId.slice(0, propId.lastIndexOf('/')), propId)); openPanel(); setTab('block'); },
    });
    if (S.workSlug !== slug) { handle?.unmount?.(); return; }
    S.workspace = handle ?? null;
  } catch (err) {
    if (S.workSlug !== slug) return;
    console.error(err);
    workspaceMissing(slug, 'The workspace could not start', err.message);
  }
}

/** A problem belongs to a track. Opened from a link or the address bar while the other track is loaded, the bar,
 *  the side panel, the search and the chat must follow it: the AI is sent the map of the track on screen. */
async function followTrack(track) {
  if (!track || track === S.track || !S.tracks.some((t) => t.id === track)) return;
  const seq = routeSeq;
  await loadTrack(track);
  if (seq !== routeSeq) return;
  renderTracks();
  renderNav();
  renderContinue();
  chat.sync();
}

function unmountWorkspace() {
  try { S.workspace?.unmount?.(); } catch (err) { console.error(err); }
  S.workspace = null;
  S.workSlug = null;
  $('work-view').replaceChildren();
}

function onAttempt(result) {
  refreshGraph();
  if (!result) return;
  const moved = (result.mastery ?? []).filter((m) => m.was && m.was !== m.state);
  if (result.trace_id) {
    const track = result.mastery?.[0]?.block_id ? trackOf(result.mastery[0].block_id) : (S.track ?? defaultTrack());
    toast(`${verdictLabel(result.verdict)}. The failure was traced to the blocks it most plausibly comes from.`, {
      action: 'Show on map', kind: 'error', onAction: () => go(`#/${track}/t/${result.trace_id}`),
    });
  } else if (moved.length) {
    toast(moved.slice(0, 3).map((m) => `${codeOf(m.block_id)}: ${m.was} → ${m.state}`).join(' · '));
  }
}

/* ───────────────────────── boot ───────────────────────── */

const viewHooks = {
  onSelect(id, { via, activate, prop = null } = {}) {
    S.prop = id ? prop : null;
    if (S.route.trace != null || S.route.path) {  // a trace or a path is lit: look at blocks without leaving it
      if (id) { select(id); if (via === 'pointer' || activate) openPanel(); }
      else if (S.route.path && S.selected) select(null);
      return;
    }
    if (!id && !S.selected) { if (S.spot) setSpot(false); return; }
    const hash = id ? blockHash(id, prop) : `#/${S.track}`;
    if (location.hash === hash) select(id);      // the same block and proposition again
    else go(hash, { replace: via === 'key' && !activate });
    if (id && (via === 'pointer' || activate)) { openPanel(); if (prop) setTab('block'); }
  },
  onHover: (block) => showReadout(block),
  onPoint: (at) => markInPanel(at),
  onView: (view) => showZoom(view.k),
};
const blocksView = createMap($('map'), viewHooks);
const graphView = createGraph($('graph'), {
  ...viewHooks,
  store,
  onState: () => controls.sync(),
  definition: (id) => api.get(`/api/block/${apiId(id)}`).then((d) => d.definition),
});
// "needs only" lives in the web's View menu; the grid keeps the checkbox at the bottom (one stored choice per track)
const needsOnly = {
  get: () => $('needs-only').checked,
  set: (on) => {
    $('needs-only').checked = !!on;
    map.setNeedsOnly(!!on);
    if (S.track) store.set(`needsOnly.${S.track}`, !!on);
  },
};
const controls = createGraphControls($('graph-bar'), $('graph-actions'), graphView, { needsOnly });
let mapMode = 'graph';
let map = graphView;

const roadmapView = createRoadmap($('roadmap-view'), {
  onPick: (id) => { select(id); openPanel(); setTab('block'); },
  onView: (mode) => { setMapMode(mode); go(S.selected ? blockHash(S.selected) : `#/${S.track ?? defaultTrack()}`); },
  onShowOnMap: showOnMap,
  goalHref: (goal) => roadmapHash(S.track ?? defaultTrack(), goal),
});

const aiPicker = createAIPicker({ onChange: () => refreshAI() });   // refreshAI updates the bar, the chat and the trace card

const chat = createChat($('chat'), {
  focus: () => {
    const b = S.selected ? S.graph?.blocks.find((x) => x.id === S.selected) : null;
    return {
      track: S.track,
      block: b ? { id: b.id, code: b.code, state: b.state } : null,
      trace: S.route.trace != null && S.trace ? { id: S.trace.id, label: `trace ${S.trace.id}` } : null,
      slug: S.route.view === 'problem' ? S.route.slug : null,
      prop: b && S.prop?.startsWith(`${b.id}/`) ? { id: S.prop, label: S.prop.split('/').pop() } : null,   // the proposition in focus
    };
  },
  codes: () => new Map((S.graph?.blocks ?? []).map((b) => [b.code, b.id])),
  recheck: refreshAI,
  pickModel: (anchor) => aiPicker.toggle(anchor),
});

document.addEventListener('keydown', (e) => {
  if (e.defaultPrevented) return;
  const typing = e.target.matches?.('input:not([type="radio"], [type="checkbox"]), textarea, select, [contenteditable=""], [contenteditable="true"]');
  if (e.key === 'Escape') {
    if (document.querySelector(':popover-open:not(.toasts)')) return;      // the popover closes itself
    if (typing) { e.target.blur(); return; }
    if (S.route.view === 'roadmap' && S.selected) { select(null); return; }
    if (S.route.view !== 'map') return;
    if (S.route.trace != null) go(S.selected ? blockHash(S.selected) : `#/${S.track}`);
    else if (S.route.path) leavePath();
    else if (S.spot) setSpot(false);
    else if (S.selected) go(`#/${S.track}`);
    else if (S.msFocus) setMsFocus(null);
    return;
  }
  if (typing || e.ctrlKey || e.metaKey || e.altKey) return;
  if (e.key === '/') {
    e.preventDefault();
    search?.focus();
    return;
  }
  if (S.route.view !== 'map' || e.target.closest?.('.panel')) return;
  if (e.key === '+' || e.key === '=') map.zoomBy(1.25);
  else if (e.key === '-' || e.key === '_') map.zoomBy(0.8);
  else if (e.key === '0') map.fit();
});

async function boot() {
  setMapMode(store.get('view', 'graph'));
  setupPanel();
  setupPanelLinks();
  setupSearch();
  setupMapTools();
  setupMilestones();
  refreshAI();
  try {
    S.tracks = await api.get('/api/tracks');
  } catch (err) {
    mapMessage(`The server did not list the tracks: ${err.message}`, [
      el('button.btn', { type: 'button', onclick: () => location.reload() }, 'Reload'),
      api.fixtures ? null : el('a.btn.ghost', { href: `${location.pathname}?fixtures=1${location.hash}` }, 'Open with sample data'),
    ]);
    renderBlockError($('blockpane'), 'No map is loaded.');
    return;
  }
  window.addEventListener('hashchange', onRoute);
  onRoute();
}

boot();
