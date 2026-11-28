/* map.js: the map of blocks. Blocks are buttons laid out by layout.js, edges are SVG paths under them.
 * Pan by dragging or two-finger scroll, zoom by pinch / ctrl+wheel; createMap() returns the controls.
 * On a track with milestones each block carries a small tag (a swatch of the milestone's colour and its id), and
 * setMilestoneFocus(id) steps back every block outside that milestone. setRoute(route, {frame, inset}) draws a
 * roadmap's path lightly (route as in graph-route.js): each block on it carries its step in its badge, the rest
 * steps back, the "you are here" block is ringed.
 * A source (a level-0 block that needs nothing: a place to start) carries a star beside its code. setClimb(climb)
 * (the /api/climb payload, or null) adds a small ring before the state glyph: the share of the block's propositions
 * at Solo or above. The map opens on the selected block and its links, or on the open blocks, at a zoom where the
 * names can be read (Fit shows the whole track).
 */
import { el, svg, STATE, milestoneColour } from './ui.js';
import { computeLayout, edgePaths, bestCapacity, BW, BH } from './layout.js';

const MIN_K = 0.18;
const MAX_K = 2.4;
const FAR = 0.72;              // below this zoom a block shows only its code, larger
const READ = 0.8;              // the map opens at least this close: the names can be read

/** The learner's edge: the blocks /api/graph marks `open` (not done, and everything they need is done). A payload
 *  without the mark (the fixtures) falls back to: not solid yet, and every `needs` solid. */
export function openBlocks(graph) {
  if (graph.blocks.some((b) => 'open' in b)) return new Set(graph.blocks.filter((b) => b.open).map((b) => b.id));
  const state = new Map(graph.blocks.map((b) => [b.id, b.state]));
  const blocked = new Set();
  for (const e of graph.edges) if (e.kind === 'needs' && state.get(e.src) !== 'solid') blocked.add(e.dst);
  return new Set(graph.blocks.filter((b) => b.state !== 'solid' && !blocked.has(b.id)).map((b) => b.id));
}

export function chapterHue(index) {
  return Math.round((index * 137.508 + 215) % 360);
}

export function createMap(viewport, hooks = {}) {
  const bandsEl = el('div.bands', { 'aria-hidden': 'true' });
  const gEdges = svg('g');
  const gTrace = svg('g');
  const marker = (id) => svg('marker', {
    id, viewBox: '0 0 8 8', refX: 6.4, refY: 4, markerWidth: 7.5, markerHeight: 7.5, orient: 'auto', markerUnits: 'userSpaceOnUse',
  }, svg('path', { d: 'M0.6 0.8 L7.6 4 L0.6 7.2 Z' }));
  const edgesSvg = svg('svg.edges', { 'aria-hidden': 'true' }, svg('defs', marker('arr'), marker('arr-hi')), gEdges, gTrace);
  const nodesEl = el('div.nodes', { role: 'listbox', 'aria-label': 'Blocks, lowest level last. Arrow keys follow the edges.' });
  const world = el('div.map-world', { dataset: { lod: 'near' } }, bandsEl, edgesSvg, nodesEl);
  viewport.append(world);

  let graph = null;
  let signature = '';
  let layout = null;
  let paths = new Map();
  let byId = new Map();
  let open = new Set();
  const nodes = new Map();                 // id -> button
  const edgeEls = new Map();               // key -> path
  let links = new Map();                   // id -> [{key, other, kind, dir: 'in' | 'out'}]
  let view = { x: 0, y: 0, k: 1 };
  let auto = true;                         // the view is still the fitted one: keep fitting on resize
  const views = new Map();                 // track -> view, restored when coming back
  let selected = null;
  let hover = null;
  let point = null;                        // block id pointed at from outside the map (a row of the side panel)
  let roving = null;
  let trace = null;
  let route = null;                        // a roadmap's path: {steps: [{id, step, done}], here}
  let needsOnly = false;
  let lit = [];
  let msFocus = null;                      // milestone id: the blocks outside it step back
  let milestones = new Map();              // milestone id -> {m, i}
  let climb = null;                        // the /api/climb payload (setClimb): shown while its track is
  let homing = false;                      // the view is still the opening one, framed without a selection
  let sources = new Set();                 // level-0 blocks that need nothing

  /* ── view ── */

  const size = () => ({ w: viewport.clientWidth || 800, h: viewport.clientHeight || 600 });
  const room = () => { const { w, h } = size(); return { w: Math.max(200, w - 56), h: Math.max(200, h - 100) }; };   // minus the fit margins

  function setView(next, { glide = false, user = false } = {}) {
    const k = Math.min(MAX_K, Math.max(MIN_K, next.k));
    let { x, y } = next;
    if (layout) {                          // never lose the map: keep 80px of it on screen
      const { w, h } = size();
      x = Math.min(w - 80, Math.max(80 - layout.width * k, x));
      y = Math.min(h - 80, Math.max(80 - layout.height * k, y));
    }
    view = { x, y, k };
    if (user) { auto = false; homing = false; }
    if (glide) {
      world.classList.add('gliding');
      clearTimeout(setView.t);
      setView.t = setTimeout(() => world.classList.remove('gliding'), 300);
    } else {
      world.classList.remove('gliding');
    }
    world.style.transform = `translate(${x.toFixed(1)}px, ${y.toFixed(1)}px) scale(${k.toFixed(4)})`;
    world.dataset.lod = k < FAR ? 'far' : 'near';
    hooks.onView?.(view);
  }

  function boundsOf(ids) {
    let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
    for (const id of ids) {
      const p = layout.pos.get(id);
      if (!p) continue;
      x0 = Math.min(x0, p.x); y0 = Math.min(y0, p.y); x1 = Math.max(x1, p.x + BW); y1 = Math.max(y1, p.y + BH);
    }
    return Number.isFinite(x0) ? { x0, y0, x1, y1 } : null;
  }

  function fit(ids, { glide = true, maxK = 1, pad = 28, inset = {} } = {}) {
    if (!layout) return;
    const { w, h } = size();
    const b = (ids && boundsOf(ids)) || { x0: 0, y0: 0, x1: layout.width, y1: layout.height };
    const left = inset.left ?? 0;
    const top = inset.top ?? 0;            // a bar floating over the map
    const bottom = inset.bottom ?? 44;     // the floating tools
    const bw = b.x1 - b.x0 + (ids ? 120 : 0);
    const bh = b.y1 - b.y0 + (ids ? 120 : 0);
    const k = Math.min((w - left - pad * 2) / bw, (h - top - bottom - pad * 2) / bh, maxK);
    const cx = (b.x0 + b.x1) / 2;
    const cy = (b.y0 + b.y1) / 2;
    setView({ k, x: left + (w - left) / 2 - cx * k, y: top + (h - top - bottom) / 2 - cy * k }, { glide });
    auto = !ids;
  }

  /** Where the map opens: the selected block and its links, else the open blocks, framed; never so far out that the
   *  names cannot be read (then centred on them at that zoom). */
  function home() {
    homing = !selected;                    // a selection that comes right after opens on it instead
    const ids = selected ? [selected, ...(links.get(selected) ?? []).map((l) => l.other)] : [...open];
    if (!ids.length) { fit(null, { glide: false }); return; }
    fit(ids, { glide: false });
    if (view.k >= READ) return;
    // too many to frame: the selected block, or the open blocks of the lowest row that has any (where to start)
    const low = Math.max(...ids.map((id) => layout.pos.get(id)?.y ?? -Infinity));
    const b = boundsOf(selected ? [selected] : ids.filter((id) => layout.pos.get(id)?.y === low));
    const { w, h } = size();
    setView({ k: READ, x: w / 2 - ((b.x0 + b.x1) / 2) * READ, y: (h - 44) / 2 - ((b.y0 + b.y1) / 2) * READ });
    auto = false;
  }

  function zoomAt(factor, cx, cy, opts = {}) {
    const { w, h } = size();
    const px = cx ?? w / 2;
    const py = cy ?? h / 2;
    const k = Math.min(MAX_K, Math.max(MIN_K, view.k * factor));
    const f = k / view.k;
    setView({ k, x: px - (px - view.x) * f, y: py - (py - view.y) * f }, { user: true, ...opts });
  }

  function reveal(id, { center = false, minK = 0 } = {}) {
    const p = layout?.pos.get(id);
    if (!p) return;
    const { w, h } = size();
    const k = Math.max(view.k, minK);
    if (center || k !== view.k) {
      setView({ k, x: w / 2 - (p.x + BW / 2) * k, y: h / 2 - (p.y + BH / 2) * k }, { glide: true, user: true });
      return;
    }
    const m = 36;
    const sx = p.x * k + view.x;
    const sy = p.y * k + view.y;
    let dx = 0;
    let dy = 0;
    if (sx < m) dx = m - sx; else if (sx + BW * k > w - m) dx = w - m - (sx + BW * k);
    if (sy < m) dy = m - sy; else if (sy + BH * k > h - m - 40) dy = h - m - 40 - (sy + BH * k);
    if (dx || dy) setView({ k, x: view.x + dx, y: view.y + dy }, { glide: true, user: true });
  }

  /* ── drawing ── */

  function fillBlock(node, b) {
    const st = STATE[b.state] ? b.state : 'unseen';
    node.className = `block st-${st}${open.has(b.id) ? ' open' : ''}${msFocus && b.milestone === msFocus ? ' ms-in' : ''}`;
    const isOpen = open.has(b.id);
    const ms = milestones.get(b.milestone);
    const c = climb && climb.track === graph.track.id ? climb.blocks?.[b.id] : null;
    const solo = c?.testable ? c.dist[3] + c.dist[4] + c.dist[5] : 0;
    const begun = c?.testable ? c.dist.slice(1).reduce((s, v) => s + v, 0) : 0;
    const solo3 = climb?.rungs?.[3]?.name ?? 'Solo';
    node.setAttribute('aria-label',
      `${b.code}, ${b.name}. ${STATE[st].label}${b.done && st !== 'solid' ? ', done' : ''}${isOpen ? ', open: ready to learn' : ''}.`
      + `${sources.has(b.id) ? ' A source: nothing comes before it.' : ''} `
      + `${b.n_solved} of ${b.n_problems} problems solved. Level ${b.level}.${ms ? ` Milestone ${ms.m.id} ${ms.m.name}.` : ''}`
      + `${begun ? ` ${solo} of ${c.testable} propositions at ${solo3} or above.` : ''}`);
    const top = node.firstChild;
    const code = top.querySelector('.b-code');
    const tag = top.querySelector('.b-ms');
    const glyph = top.querySelector('.b-glyph');
    top.querySelector('.b-src').hidden = !sources.has(b.id);
    const ring = top.querySelector('.b-climb');
    ring.hidden = !begun;                    // a ring once any of its propositions has begun to climb
    ring.style.setProperty('--share', begun ? (solo / c.testable).toFixed(3) : '0');
    ring.title = begun ? `${solo} of ${c.testable} propositions at ${solo3} or above` : '';
    code.textContent = b.code;
    tag.hidden = !ms;
    tag.lastChild.textContent = ms ? ms.m.id : '';
    tag.title = ms ? `Milestone ${ms.m.id}: ${ms.m.name}` : '';
    node.style.setProperty('--ms-c', ms ? milestoneColour(ms.i) : null);
    glyph.textContent = STATE[st].glyph;
    node.children[1].textContent = b.short || b.name;
    const [bar, n] = node.children[2].children;
    const total = Math.max(1, b.n_problems);
    bar.children[0].style.width = `${(100 * b.n_solved) / total}%`;
    bar.children[1].style.width = `${(100 * b.n_failed) / total}%`;
    n.textContent = b.n_problems ? `${b.n_solved}/${b.n_problems}` : '–';
  }

  function build() {
    const chapterIndex = new Map(graph.chapters.map((c, i) => [c.id, i]));
    layout = computeLayout(graph.blocks, graph.edges, graph.chapters, room());
    paths = edgePaths(graph.edges, layout.pos);
    world.style.width = `${layout.width}px`;
    world.style.height = `${layout.height}px`;
    edgesSvg.setAttribute('width', layout.width);
    edgesSvg.setAttribute('height', layout.height);
    edgesSvg.setAttribute('viewBox', `0 0 ${layout.width} ${layout.height}`);

    bandsEl.replaceChildren(...layout.levels.map((band) => el('div.level-band', {
      style: { top: `${band.y0}px`, height: `${band.y1 - band.y0}px` },
    }, el('span', `L${band.level}`))));

    nodes.clear();
    lit = [];
    const frag = document.createDocumentFragment();
    for (const row of [...layout.rows].reverse()) {          // DOM order: top row first, left to right
      for (const id of [...row].sort((a, b) => layout.pos.get(a).x - layout.pos.get(b).x)) {
        const b = byId.get(id);
        const p = layout.pos.get(id);
        const node = el('button.block', {
          type: 'button', role: 'option', tabindex: -1, 'aria-selected': 'false', dataset: { id },
          style: { translate: `${p.x}px ${p.y}px`, '--ch-h': chapterHue(chapterIndex.get(b.chapter) ?? 0) },
        },
        el('span.b-top', el('span.b-code'), el('span.b-src', { 'aria-hidden': 'true', hidden: true }, '✦'),
          el('span.b-ms', { 'aria-hidden': 'true' }, el('i'), el('span')),
          el('span.b-climb', { 'aria-hidden': 'true', hidden: true }), el('span.b-glyph', { 'aria-hidden': 'true' })),
        el('span.b-short'),
        el('span.b-meter', el('span.meter', el('i'), el('i.bad')), el('span.b-n')),
        el('span.b-badge'));
        fillBlock(node, b);
        nodes.set(id, node);
        frag.append(node);
      }
    }
    nodesEl.replaceChildren(frag);

    edgeEls.clear();
    links = new Map(graph.blocks.map((b) => [b.id, []]));
    const order = { relates: 0, helps: 1, needs: 2 };       // needs drawn last, on top
    const sorted = [...paths.entries()].sort((a, b) => order[a[1].kind] - order[b[1].kind]);
    const efrag = document.createDocumentFragment();
    for (const [key, p] of sorted) {
      const path = svg('path', { class: `edge k-${p.kind}`, d: p.d });
      edgeEls.set(key, path);
      efrag.append(path);
      links.get(p.src)?.push({ key, other: p.dst, kind: p.kind, dir: 'out' });
      links.get(p.dst)?.push({ key, other: p.src, kind: p.kind, dir: 'in' });
    }
    gEdges.replaceChildren(efrag);
    gTrace.replaceChildren();
  }

  function setGraph(next) {
    const sig = `${next.track.id}|${next.blocks.map((b) => `${b.id}@${b.level}`).join(',')}|${next.edges.length}`;
    const trackChanged = graph && graph.track.id !== next.track.id;
    if (trackChanged) views.set(graph.track.id, { ...view, auto });
    graph = next;
    byId = new Map(graph.blocks.map((b) => [b.id, b]));
    open = openBlocks(graph);
    const needed = new Set(graph.edges.filter((e) => e.kind === 'needs').map((e) => e.dst));
    sources = new Set(graph.blocks.filter((b) => b.level === 0 && !needed.has(b.id)).map((b) => b.id));
    milestones = new Map((graph.milestones ?? []).map((m, i) => [m.id, { m, i }]));
    if (sig === signature) {
      for (const b of graph.blocks) fillBlock(nodes.get(b.id), b);
      if (selected) nodes.get(selected)?.setAttribute('aria-selected', 'true');
      paint();
      decorate();
      applyFocus();
      return;
    }
    signature = sig;
    selected = byId.has(selected) ? selected : null;
    hover = null;
    trace = null;
    world.classList.remove('tracing');
    build();
    decorate();
    const saved = views.get(graph.track.id);
    if (saved) { setView(saved); auto = saved.auto; } else home();
    setRoving(selected ?? [...open][0] ?? graph.blocks[0]?.id ?? null);
    paint();
    applyFocus();
  }

  /* ── milestone focus: the blocks outside it step back (a trace, drawn over everything, wins: see app.css) ── */

  function applyFocus() {
    const on = !!msFocus && !!graph?.blocks.some((b) => b.milestone === msFocus);
    const inside = (id) => on && byId.get(id)?.milestone === msFocus;
    world.classList.toggle('ms-focus', on);
    for (const [id, node] of nodes) node.classList.toggle('ms-in', inside(id));
    for (const [key, p] of paths) {
      const path = edgeEls.get(key);
      if (!path) continue;
      path.classList.toggle('ms-in', inside(p.src) && inside(p.dst));
      path.classList.toggle('ms-touch', inside(p.src) !== inside(p.dst));   // what the milestone stands on, or feeds
    }
  }

  /* ── highlight ── */

  function paint() {
    for (const node of lit) node.classList.remove('hl', 'pointed');
    lit = [];
    const aimed = !hover && !trace && !route && point && point !== selected && nodes.has(point) ? point : null;
    const id = hover ?? selected;
    const on = !!aimed || (!!id && !trace && !route && nodes.has(id));
    world.classList.toggle('dim', on);
    world.classList.toggle('needs-only', needsOnly);
    if (!on) return;
    const mark = (node, extra) => { if (node) { node.classList.add('hl'); if (extra) node.classList.add(extra); lit.push(node); } };
    if (aimed) {                                             // the pointed block, the selected one, the link between them
      mark(nodes.get(aimed), 'pointed');
      mark(nodes.get(selected));
      for (const l of links.get(aimed) ?? []) {
        if (l.other !== selected || (needsOnly && l.kind !== 'needs')) continue;
        const path = edgeEls.get(l.key);
        mark(path);
        path.parentNode.append(path);
      }
      return;
    }
    mark(nodes.get(id));
    for (const l of links.get(id) ?? []) {
      if (needsOnly && l.kind !== 'needs') continue;
      const path = edgeEls.get(l.key);
      mark(path);
      path.parentNode.append(path);                         // above the dimmed ones
      mark(nodes.get(l.other));
    }
  }

  function setRoving(id) {
    if (roving && nodes.get(roving)) nodes.get(roving).tabIndex = -1;
    roving = id && nodes.has(id) ? id : null;
    if (roving) nodes.get(roving).tabIndex = 0;
  }

  function setSelected(id, { focus = false } = {}) {
    if (selected && nodes.get(selected)) nodes.get(selected).setAttribute('aria-selected', 'false');
    selected = id && nodes.has(id) ? id : null;
    if (selected) {
      const node = nodes.get(selected);
      node.setAttribute('aria-selected', 'true');
      setRoving(selected);
      if (focus) node.focus({ preventScroll: true });
      if (homing) home();
    }
    paint();
  }

  /* ── trace ── */

  function segment(lower, upper) {
    for (const kind of ['needs', 'helps', 'relates']) {
      const fwd = paths.get(`${lower}>${upper}>${kind}`);
      if (fwd) return { d: fwd.d, rev: false };
      const back = paths.get(`${upper}>${lower}>${kind}`);
      if (back) return { d: back.d, rev: true };
    }
    const a = layout.pos.get(lower);
    const b = layout.pos.get(upper);
    if (!a || !b) return null;
    return { d: `M${a.x + BW / 2} ${a.y}L${b.x + BW / 2} ${b.y + BH}`, rev: false };
  }

  function clearTrace() {
    for (const node of nodes.values()) {
      node.classList.remove('on-path', 'suspect', 'trace-origin', 'ai-pick', 'fade');
      node.style.removeProperty('--score');
      node.lastChild.textContent = '';
    }
    gTrace.replaceChildren();
  }

  function drawTrace() {
    clearTrace();
    world.classList.toggle('tracing', !!trace);
    if (!trace) return;
    const t = trace.data;
    const top = Math.max(...t.suspects.map((s) => s.score), 1e-6);
    nodes.get(t.origin)?.classList.add('trace-origin', 'on-path');
    for (const s of [...t.suspects].reverse()) {             // best suspect drawn last, on top
      const norm = Math.max(0.08, s.score / top);
      for (const id of s.path ?? []) nodes.get(id)?.classList.add('on-path');
      const node = nodes.get(s.block_id);
      if (node) {
        node.classList.add('suspect', 'on-path');
        node.style.setProperty('--score', norm.toFixed(3));
        node.lastChild.textContent = s.score.toFixed(2);
      }
      for (let i = 0; i + 1 < (s.path?.length ?? 0); i++) {
        const seg = segment(s.path[i + 1], s.path[i]);
        if (!seg) continue;
        gTrace.append(svg('path', {
          class: 'trace-path', d: seg.d, dataset: { suspect: s.block_id },
          style: { '--score': norm.toFixed(3), 'animation-direction': seg.rev ? 'reverse' : null },
        }));
      }
    }
    const pick = trace.ai && nodes.get(trace.ai);
    if (pick) {
      pick.classList.add('ai-pick', 'on-path');
      if (!pick.lastChild.textContent) pick.lastChild.textContent = 'AI';
      else pick.lastChild.textContent += ' · AI';
    }
  }

  function setTrace(data, { ai = null, frame = false, inset } = {}) {
    trace = data ? { data, ai } : null;
    if (!layout) return;
    decorate();
    paint();
    if (data && frame) {
      const ids = new Set([data.origin, ...data.suspects.flatMap((s) => s.path ?? [s.block_id])]);
      fit([...ids], { maxK: 1, inset });
    }
  }

  /* ── a roadmap's path: badges only (the step), the rest steps back, "you are here" ringed ── */

  function drawRoute() {
    for (const node of nodes.values()) {
      node.classList.remove('on-route', 'route-done', 'route-here');
      node.removeAttribute('aria-description');
    }
    world.classList.toggle('routed', !!route);
    if (!route) return;
    for (const s of route.steps) {
      const node = nodes.get(s.id);
      if (!node) continue;
      node.classList.add('on-route');
      node.classList.toggle('route-done', !!s.done);
      node.lastChild.textContent = String(s.step);
      node.setAttribute('aria-description', s.id === route.here ? `Step ${s.step} of the path: you are here` : `Step ${s.step} of the path${s.done ? ', done' : ''}`);
    }
    nodes.get(route.here)?.classList.add('route-here');
  }

  /** The trace, then the path (the trace clears every badge first). */
  function decorate() {
    drawTrace();
    drawRoute();
  }

  function setRoute(data, { frame = false, inset } = {}) {
    route = data ?? null;
    if (!layout) return;
    decorate();
    paint();
    if (route && frame && route.steps.length) fit(route.steps.map((s) => s.id), { maxK: 1, inset });
  }

  function emphasize(suspectId) {
    for (const path of gTrace.children) path.classList.toggle('fade', !!suspectId && path.dataset.suspect !== suspectId);
    if (!trace) return;
    for (const s of trace.data.suspects) {
      nodes.get(s.block_id)?.classList.toggle('fade', !!suspectId && s.block_id !== suspectId && s.block_id !== trace.data.origin);
    }
  }

  /* ── keyboard: arrows follow the edges ── */

  function neighbour(id, key) {
    const p = layout.pos.get(id);
    if (!p) return null;
    const cx = (q) => q.x + BW / 2;
    if (key === 'ArrowLeft' || key === 'ArrowRight') {
      const row = [...layout.rows[p.row]].sort((a, b) => layout.pos.get(a).x - layout.pos.get(b).x);
      return row[row.indexOf(id) + (key === 'ArrowLeft' ? -1 : 1)] ?? null;
    }
    const up = key === 'ArrowUp';
    const visible = (links.get(id) ?? []).filter((l) => !needsOnly || l.kind === 'needs');
    const pick = (list) => {
      let best = null;
      for (const other of list) {
        const q = layout.pos.get(other);
        if (!q || (up ? q.y >= p.y : q.y <= p.y)) continue;
        const cost = Math.abs(cx(q) - cx(p)) + Math.abs(q.y - p.y) * 0.6;
        if (!best || cost < best.cost) best = { other, cost };
      }
      return best?.other ?? null;
    };
    return pick(visible.filter((l) => l.kind === 'needs' && l.dir === (up ? 'out' : 'in')).map((l) => l.other))
      ?? pick(visible.map((l) => l.other))
      ?? pick(layout.rows[p.row + (up ? 1 : -1)] ?? []);
  }

  nodesEl.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    const id = e.target.closest?.('.block')?.dataset.id;
    if (!id) return;
    const next = neighbour(id, e.key);
    if (!next) return;                                      // nothing that way: let the key through
    e.preventDefault();
    setRoving(next);
    nodes.get(next).focus({ preventScroll: true });
    reveal(next);
    hooks.onSelect?.(next, { via: 'key' });
  });

  /* ── pointer ── */

  nodesEl.addEventListener('pointerover', (e) => {
    if (e.pointerType !== 'mouse' || drag?.moved) return;
    const id = e.target.closest?.('.block')?.dataset.id ?? null;
    if (id === hover) return;
    hover = id;
    paint();
    hooks.onHover?.(id ? byId.get(id) : null);
    hooks.onPoint?.(id ? { block: id, prop: null } : null);
  });
  nodesEl.addEventListener('pointerleave', () => {
    if (!hover) return;
    hover = null;
    paint();
    hooks.onHover?.(null);
    hooks.onPoint?.(null);
  });
  nodesEl.addEventListener('focusin', (e) => {
    const id = e.target.closest?.('.block')?.dataset.id;
    if (id) hooks.onHover?.(byId.get(id));
  });

  const pointers = new Map();
  let drag = null;
  let pinch = null;
  let swallowClick = false;

  const local = (e) => {
    const r = viewport.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };

  viewport.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    pointers.set(e.pointerId, local(e));
    if (pointers.size === 1) {
      drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, moved: false };
    } else if (pointers.size === 2) {
      const [a, b] = [...pointers.values()];
      pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, k: view.k, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, vx: view.x, vy: view.y };
      drag = null;
    }
  });
  viewport.addEventListener('pointermove', (e) => {
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, local(e));
    if (pinch && pointers.size >= 2) {
      const [a, b] = [...pointers.values()];
      const d = Math.hypot(a.x - b.x, a.y - b.y) || 1;
      const mx = (a.x + b.x) / 2;
      const my = (a.y + b.y) / 2;
      const k = Math.min(MAX_K, Math.max(MIN_K, pinch.k * (d / pinch.d)));
      const f = k / pinch.k;
      setView({ k, x: mx - (pinch.mx - pinch.vx) * f, y: my - (pinch.my - pinch.vy) * f }, { user: true });
      swallowClick = true;
    } else if (drag && drag.id === e.pointerId) {
      const dx = e.clientX - drag.sx;
      const dy = e.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) > 4) {
        drag.moved = true;
        viewport.classList.add('panning');
        try { viewport.setPointerCapture(e.pointerId); } catch { /* pointer already gone */ }
      }
      if (drag.moved) setView({ k: view.k, x: drag.vx + dx, y: drag.vy + dy }, { user: true });
    }
  });
  const release = (e) => {
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinch = null;
    if (drag?.id === e.pointerId) {
      if (drag.moved) {
        swallowClick = true;
        viewport.classList.remove('panning');
      }
      drag = null;
    }
    if (swallowClick) setTimeout(() => { swallowClick = false; }, 0);
  };
  viewport.addEventListener('pointerup', release);
  viewport.addEventListener('pointercancel', release);
  viewport.addEventListener('click', (e) => {
    if (swallowClick) {
      swallowClick = false;
      e.stopPropagation();
      e.preventDefault();
      return;
    }
    const id = e.target.closest?.('.block')?.dataset.id;
    if (id) hooks.onSelect?.(id, { via: e.detail === 0 ? 'key' : 'pointer', activate: true });
    else if (!e.target.closest?.('button, a, input')) hooks.onSelect?.(null, { via: 'pointer' });
  }, true);

  viewport.addEventListener('wheel', (e) => {
    e.preventDefault();
    const p = local(e);
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? size().h : 1;
    if (e.ctrlKey || e.metaKey) zoomAt(Math.exp(-e.deltaY * unit * 0.011), p.x, p.y);
    else setView({ k: view.k, x: view.x - e.deltaX * unit, y: view.y - e.deltaY * unit }, { user: true });
  }, { passive: false });

  // Safari sends pinch as gesture events, not ctrl+wheel
  let gestureK = 1;
  viewport.addEventListener('gesturestart', (e) => { e.preventDefault(); gestureK = view.k; });
  viewport.addEventListener('gesturechange', (e) => {
    e.preventDefault();
    const p = local(e);
    zoomAt((gestureK * e.scale) / view.k, p.x, p.y);
  });

  // While the view is still the fitted one, a resize refits; if another row width would show the map clearly
  // larger (the panel was closed, the window turned), the map is laid out again for the new shape.
  let relayout = 0;
  new ResizeObserver(() => {
    if (!layout || !auto || !viewport.clientWidth) return;
    fit(null, { glide: false });
    clearTimeout(relayout);
    relayout = setTimeout(() => {
      if (!layout || !auto || !viewport.clientWidth) return;
      const { w, h } = room();
      const now = Math.min(w / layout.width, h / layout.height, 1);
      if (!layout.counts.length) return;
      const best = bestCapacity(layout.counts, w, h);
      if (best.cap === layout.cap || best.scale < now * 1.06) return;
      build();
      if (selected) nodes.get(selected)?.setAttribute('aria-selected', 'true');
      setRoving(selected ?? roving);
      paint();
      decorate();
      applyFocus();
      fit(null, { glide: false });
    }, 220);
  }).observe(viewport);

  return {
    setGraph,
    setSelected,
    setTrace,
    setRoute,
    emphasize,
    fit: () => fit(null),
    fitTo: (ids, opts) => fit(ids, opts),
    zoomBy: (factor) => zoomAt(factor, undefined, undefined, { glide: true }),
    reveal,
    setNeedsOnly(on) { needsOnly = !!on; paint(); },
    spotlightOpen(on) { world.classList.toggle('spot-open', !!on); },
    setPoint(next) {
      const id = next?.block ?? null;
      if (id === point) return;
      point = id;
      paint();
    },
    setMilestoneFocus(id) { msFocus = id ?? null; applyFocus(); },
    /** climb: the /api/climb payload, or null. Shown while its track is the one on the map. */
    setClimb(next) {
      climb = next ?? null;
      if (!graph || !layout) return;
      for (const b of graph.blocks) if (nodes.get(b.id)) fillBlock(nodes.get(b.id), b);
    },
    focus() { (nodes.get(roving) ?? nodesEl.querySelector('.block'))?.focus({ preventScroll: true }); },
    get open() { return open; },
    get view() { return view; },
    get selected() { return selected; },
  };
}
