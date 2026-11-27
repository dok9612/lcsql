/* graph.js: the node graph. Blocks (or propositions) are round SVG nodes held by a force simulation (sim.js); the
 * arrangement (arrange.js) pulls them into rows or clusters; viewport.js pans, zooms and reports drags.
 * createGraph() returns the same controls as createMap() in map.js, plus the graph's own (level, colour by,
 * arrange, pins), so main.js can drive either view.
 *
 *   hooks: onSelect(blockId | null, {via: 'pointer' | 'key', activate, prop}), onView(view), onState(),
 *          definition(blockId) -> Promise<string>, store {get(key, fallback), set(key, value)}
 *
 * Colour by and arrange by 'milestone' are kept as chosen, but a track without milestones is shown by mastery and
 * arranged freely (state.colour and state.arrange report what is shown). setMilestoneFocus(id) steps back every node
 * outside that milestone. setRoute(route, {frame, inset}) draws a roadmap's path (graph-route.js); like a trace it
 * shows the blocks level and suspends the milestone focus while it is drawn.
 */
import { openBlocks, chapterHue } from './map.js';
import { milestoneInfo } from './ui.js';
import { createSim } from './sim.js';
import { blockModel, propModel } from './graph-model.js';
import { seed, arrange, linkPhysics, milestoneGuide, ARRANGEMENTS } from './arrange.js';
import { createViewport, reducedMotion } from './viewport.js';
import { createTooltip, blockCard, propCard } from './tooltip.js';
import { declutter, placeLabel, placeGuide } from './graph-labels.js';
import { skeleton, buildNodes, buildEdges, buildHulls, buildGuides, nodeClass, nodeLabel, paintHull, GLYPH } from './graph-dom.js';
import { drawTrace, emphasize } from './graph-trace.js';
import { drawRoute } from './graph-route.js';

const FULL_LABELS = { blocks: 0.42, props: 1.05 };         // below this zoom only the labels that matter are shown
const f1 = (v) => v.toFixed(1);

export function createGraph(host, hooks = {}) {
  const store = hooks.store ?? { get: (k, fallback) => fallback, set() {} };
  const { root, world, gHulls, gGuides, gEdges, gRoute, gTrace, gNodes } = skeleton();
  host.append(root);
  const tip = createTooltip(host.parentNode);              // beside the surface, so a press on the card is not a pan
  const pick = (key, allowed) => { const v = store.get(`graph.${key}`, allowed[0]); return allowed.includes(v) ? v : allowed[0]; };

  let graph = null;
  let propsData = { props: [], chains: [] };
  let model = null;
  let sim = null;
  let signature = '';
  let open = new Set();
  let level = pick('level', ['blocks', 'props']);
  let colour = pick('colour', ['mastery', 'generators', 'chapter', 'milestone']);
  let mode = pick('arrange', ARRANGEMENTS.map((a) => a[0]));
  let msFocus = null;                                      // milestone id: the nodes outside it step back
  const hasMilestones = () => (graph?.milestones?.length ?? 0) > 0;
  const shownColour = () => (colour === 'milestone' && !hasMilestones() ? 'mastery' : colour);
  const shownMode = () => (mode === 'milestone' && !hasMilestones() ? ARRANGEMENTS[0][0] : mode);
  root.dataset.colour = colour;
  let needsOnly = false;
  let selected = null;                                     // block id
  let selectedProp = null;
  let hover = null;                                        // node
  let carded = null;                                       // node the hover card is about (hovered, or focused by keyboard)
  let roving = null;                                       // node id with tabindex 0
  let trace = null;
  let tracePaths = [];
  let route = null;                                        // a roadmap's path: {steps, stages, here, ids: Set}
  let routeLines = [];
  let matches = new Set();
  let guides = [];
  let pins = {};
  let lit = [];
  let follow = false;                                      // the camera keeps the moving layout in frame
  let auto = true;                                         // the view is still the fitted one
  let raf = 0;
  let shown = false;                                       // something was painted already (a later layout fades in)
  let grab = null;                                         // the node being dragged
  let inFrame = false;
  let last = 0;
  let frames = 0;
  let labelK = 0;
  const views = new Map();                                 // track|level -> view, restored when coming back
  const defs = new Map();                                  // block id -> definition, for the hover card
  let els = new Map();                                     // node id -> {g, lab, badge, glyph, where, glyphed}
  let edgeEls = new Map();                                 // link key -> path
  let hullEls = [];
  let guideEls = [];

  const shownLevel = () => (level === 'props' && propsData.props.length && !trace && !route ? 'props' : 'blocks');
  const nodeOf = (id) => model?.byId.get(id) ?? null;
  const linkShown = (l) => !(needsOnly && (l.kind === 'helps' || l.kind === 'relates'));
  const focusNodes = () => {
    if (hover) return [hover];
    if (!model) return [];
    if (model.level === 'blocks') return selected && nodeOf(selected) ? [nodeOf(selected)] : [];
    if (selectedProp && nodeOf(selectedProp)) return [nodeOf(selectedProp)];
    return selected ? model.nodes.filter((n) => n.blockId === selected) : [];
  };

  /* ── view ── */

  const vp = createViewport(host, {
    pick: (e) => e.target.closest?.('.gnode')?.dataset.id ?? null,
    onView(view, { user }) {
      if (user) { auto = false; follow = false; }
      world.setAttribute('transform', `translate(${f1(view.x)} ${f1(view.y)}) scale(${view.k.toFixed(4)})`);
      if (view.k !== labelK) scaleLabels();
      if (!inFrame && model) { render(); labels(); }
      hooks.onView?.(view);
    },
    onDragStart(id, p) {
      const n = nodeOf(id);
      if (!n) return;
      tip.hide({ now: true });
      follow = false;
      grab = { n, dx: n.px - p.x, dy: n.py - p.y };          // held where it was taken, not by its centre
      sim.alphaTarget = 0.28;                               // its neighbours follow through the springs
      run(true);
    },
    onDrag(id, p) {
      if (grab?.n.id !== id) return;
      const { n } = grab;
      n.fx = p.x + grab.dx; n.fy = p.y + grab.dy;
      n.x = n.fx; n.y = n.fy; n.px = n.fx; n.py = n.fy;
    },
    onDragEnd(id) {
      const n = nodeOf(id);
      grab = null;
      if (!n || n.fx == null) return;
      sim.alphaTarget = 0;
      sim.reheat(0.2);
      pins[id] = [Math.round(n.fx), Math.round(n.fy)];      // it stays where it was dropped
      savePins();
      els.get(id).g.classList.add('pinned');
      run(true);
      hooks.onState?.();
    },
    onClick(id) {
      const n = id && nodeOf(id);
      if (n) hooks.onSelect?.(n.blockId, { via: 'pointer', activate: true, prop: n.prop?.id ?? null });
      else hooks.onSelect?.(null, { via: 'pointer' });
    },
    onDblClick: (id) => release(id),
  });

  /* Every node has two places: x, y where the physics has it, and px, py where it is painted. The painted place
     glides after the physical one, so the simulation can run ahead (several ticks a frame) and nothing jerks. */
  function bounds(nodes, painted = false) {
    let x0 = Infinity; let y0 = Infinity; let x1 = -Infinity; let y1 = -Infinity;
    for (const n of nodes) {
      const x = painted ? n.px : n.x;
      const y = painted ? n.py : n.y;
      x0 = Math.min(x0, x - n.r); y0 = Math.min(y0, y - n.r); x1 = Math.max(x1, x + n.r); y1 = Math.max(y1, y + n.r);
    }
    return Number.isFinite(x0) ? { x0, y0, x1, y1 } : null;
  }

  function fitView(nodes, { maxK = 1.6, pad = 44, inset = {} } = {}) {
    const b = bounds(nodes);
    if (!b) return null;
    const { w, h } = vp.size();
    const left = (inset.left ?? 0) + (guides[0]?.y != null ? 30 : 0);   // room for the row labels
    const top = inset.top ?? 0;                              // a bar floating over the map
    const bottom = inset.bottom ?? 46;                       // the floating tools
    const k = Math.min((w - left - pad * 2) / Math.max(60, b.x1 - b.x0), (h - top - bottom - pad * 2) / Math.max(60, b.y1 - b.y0), maxK);
    return { k, x: left + (w - left) / 2 - ((b.x0 + b.x1) / 2) * k, y: top + (h - top - bottom) / 2 - ((b.y0 + b.y1) / 2) * k };
  }

  function fit(ids, { glide = true, ...opts } = {}) {
    if (!model) return;
    const want = ids && new Set(ids);                       // block ids frame their propositions at that level
    const nodes = ids ? model.nodes.filter((n) => want.has(n.id) || want.has(n.blockId)) : model.nodes;
    const view = fitView(nodes, ids ? { maxK: 1.2, pad: 90, ...opts } : opts);
    if (!view) return;
    vp.set(view, { glide });
    auto = !ids;
    follow = false;
  }

  function reveal(id, { center = false, minK = 0 } = {}) {
    const members = model?.level === 'props' && !nodeOf(id) ? model.nodes.filter((n) => n.blockId === id) : [nodeOf(id)].filter(Boolean);
    const b = bounds(members);
    if (!b) return;
    const { w, h } = vp.size();
    const v = vp.view;
    const k = Math.max(v.k, minK);
    const cx = (b.x0 + b.x1) / 2;
    const cy = (b.y0 + b.y1) / 2;
    if (center || k !== v.k) {
      vp.set({ k, x: w / 2 - cx * k, y: h / 2 - cy * k }, { glide: true, user: true });
      return;
    }
    const m = 70;
    const sx = cx * k + v.x;
    const sy = cy * k + v.y;
    if (sx > m && sx < w - m && sy > m && sy < h - m - 40) return;
    vp.set({ k, x: w / 2 - cx * k, y: (h - 40) / 2 - cy * k }, { glide: true, user: true });
  }

  /* ── building ── */

  function buildDom() {
    root.dataset.level = model.level;
    gNodes.setAttribute('aria-label', model.level === 'props'
      ? 'Propositions. Arrow keys move to the nearest linked proposition.'
      : 'Blocks. Arrow keys move to the nearest linked block in that direction.');
    els = buildNodes(model, graph, matches);
    edgeEls = buildEdges(model);
    hullEls = buildHulls(model);
    gNodes.replaceChildren(...[...els.values()].map((e) => e.g));
    gEdges.replaceChildren(...edgeEls.values());
    gHulls.replaceChildren(...hullEls.map((h) => h.g));
    lit = [];
    labelK = 0;
  }

  /* ── layout: arrangement, pins, the simulation loop ── */

  const pinsKey = () => `graph.pins.${graph.track.id}.${model.level}.${shownMode()}`;
  const savePins = () => store.set(pinsKey(), pins);

  function layout({ fresh = false } = {}) {
    cancelAnimationFrame(raf);
    raf = 0;
    linkPhysics(model, needsOnly);
    const a = arrange(model, graph, shownMode());
    for (const l of model.links) l.k *= a.linkScale;
    guides = a.guides;
    guideEls = buildGuides(guides);
    gGuides.replaceChildren(...guideEls.map((e) => e.g));
    pins = store.get(pinsKey(), {});
    for (const n of model.nodes) {
      const p = pins[n.id];
      n.fx = p ? p[0] : null;
      n.fy = p ? p[1] : null;
      els.get(n.id).g.classList.toggle('pinned', !!p);
    }
    sim = createSim(model.nodes, model.links, a.sim);
    sim.alpha = 0.6;
    if (fresh) {
      for (const n of model.nodes) { n.px = n.x; n.py = n.y; }   // painted from the seed, gliding to the layout
      sim.balance();                                        // the rough part of a new layout is never seen
    }
    if (fresh || auto) {
      const saved = fresh ? views.get(`${graph.track.id}|${model.level}`) : null;
      if (saved) { vp.set(saved); auto = saved.auto; follow = false; }
      else if (fresh) { fit(null, { glide: false }); follow = true; }
      else follow = true;
    }
    applyFocus();                                           // the guides are new
    run();
    hooks.onState?.();
  }

  function rebuild() {
    hover = null;
    tip.hide({ now: true });
    model = shownLevel() === 'props' ? propModel(graph, propsData, open) : blockModel(graph, open);
    seed(model, graph, shownMode());
    buildDom();
    layout({ fresh: true });
    setRoving(model.level === 'blocks' ? selected : selectedProp);
    markSelected();
    paint();
    showTrace();
    applyFocus();
  }

  /* Start the frame loop. Under prefers-reduced-motion a layout is not animated: it is computed to rest and shown
     (with a short fade, which is not motion). `live` is for a drag: that motion is the user's own. */
  function run(live = false) {
    if (!sim || !host.clientWidth) return;
    if (reducedMotion() && !live) {
      cancelAnimationFrame(raf);
      raf = 0;
      sim.settle();
      rest();
      if (shown) world.animate?.([{ opacity: 0.35 }, { opacity: 1 }], { duration: 180, easing: 'ease-out' });
      shown = true;
      return;
    }
    if (raf) return;
    last = performance.now();
    raf = requestAnimationFrame(frame);
  }

  function frame(t) {
    raf = 0;
    if (!host.clientWidth) return;                          // hidden: resumed by the resize observer
    const beats = Math.min(3, Math.max(1, Math.round((t - last) / 16.7)));
    last = t;
    // the physics runs ahead while the layout is still finding its balance, and in step with a drag
    const steps = beats * (sim.alphaTarget > 0 ? 2 : sim.balanced ? 4 : 8);
    const began = performance.now();
    for (let i = 0; i < steps && !sim.resting && performance.now() - began < 6; i++) sim.tick();
    let gliding = false;
    const ease = 1 - 0.8 ** beats;
    for (const n of model.nodes) {
      if (n === grab?.n) continue;
      n.px += (n.x - n.px) * ease;
      n.py += (n.y - n.py) * ease;
      if (Math.abs(n.x - n.px) + Math.abs(n.y - n.py) > 0.3) gliding = true;
    }
    if (follow) {
      const want = fitView(model.nodes);
      const v = vp.view;
      inFrame = true;
      if (want) vp.set({ k: v.k + (want.k - v.k) * 0.14, x: v.x + (want.x - v.x) * 0.14, y: v.y + (want.y - v.y) * 0.14 });
      inFrame = false;
    }
    render();
    if (++frames % 8 === 0) labels();
    if (sim.resting && !gliding) rest(); else raf = requestAnimationFrame(frame);
  }

  function rest() {
    for (const n of model.nodes) { n.px = n.x; n.py = n.y; }
    render();
    if (follow) fit(null, { glide: !reducedMotion() });
    follow = false;
    labels();
  }

  function render() {
    const k = vp.view.k;
    for (const n of model.nodes) els.get(n.id).g.setAttribute('transform', `translate(${f1(n.px)} ${f1(n.py)})`);
    for (const l of model.links) {
      if (!linkShown(l)) continue;
      const dx = l.t.px - l.s.px;
      const dy = l.t.py - l.s.py;
      const d = Math.hypot(dx, dy) || 1;
      const a = l.s.r + 1.5;
      const b = l.t.r + (l.kind === 'relates' ? 1.5 : 3);
      edgeEls.get(l.key).setAttribute('d', d <= a + b ? '' : `M${f1(l.s.px + (dx / d) * a)} ${f1(l.s.py + (dy / d) * a)}L${f1(l.t.px - (dx / d) * b)} ${f1(l.t.py - (dy / d) * b)}`);
    }
    for (const h of hullEls) {                               // a rounded box around the block's propositions
      const b = bounds(h.group.members, true);
      const w = b.x1 - b.x0 + 16;
      const ht = b.y1 - b.y0 + 16;
      for (const [name, v] of [['x', b.x0 - 8], ['y', b.y0 - 8], ['width', w], ['height', ht], ['rx', Math.min(w, ht, 44) / 2]]) h.box.setAttribute(name, f1(v));
      h.lab.setAttribute('transform', `translate(${f1((b.x0 + b.x1) / 2)} ${f1(b.y0 - 8)}) scale(${(1 / k).toFixed(4)})`);
    }
    if (guideEls.length) {
      const all = bounds(model.nodes, true);
      for (const { guide, lab, line } of guideEls) {
        let x; let y;
        if (guide.y != null) {
          x = all.x0 - 34 / k; y = guide.y;
          line.setAttribute('d', `M${f1(all.x0 - 14 / k)} ${f1(y)}H${f1(all.x1 + 14 / k)}`);
        } else {
          const b = bounds(guide.members, true);
          x = (b.x0 + b.x1) / 2; y = b.y0 - (hullEls.length ? 28 : 9) / k;      // above the hulls' own labels
        }
        guide.at = { x, y };
        placeGuide(guide, lab, k);                          // lifted a line where it would run into another name
      }
    }
    for (const p of tracePaths) {
      p.el.setAttribute('d', p.nodes.map((n, i) => `${i ? 'L' : 'M'}${f1(n.px)} ${f1(n.py)}`).join(''));
    }
    for (const p of routeLines) {
      p.el.setAttribute('d', p.nodes.map((n, i) => `${i ? 'L' : 'M'}${f1(n.px)} ${f1(n.py)}`).join(''));
    }
    if (carded && tip.key === carded.id) tip.move(anchorOf(carded));
  }

  /* ── labels: constant size on screen; the ones that matter first, the rest where there is room ── */

  function scaleLabels() {
    labelK = vp.view.k;
    const s = (1 / labelK).toFixed(4);
    const head = f1(Math.min(9, 6.5 / labelK ** 0.75));       // arrowheads stay small when zoomed in
    for (const m of root.querySelectorAll('marker')) { m.setAttribute('markerWidth', head); m.setAttribute('markerHeight', head); }
    for (const n of model?.nodes ?? []) {
      const e = els.get(n.id);
      placeLabel(n, e, labelK);
      e.badge.setAttribute('transform', `translate(${f1(n.r * 0.8)} ${f1(-n.r * 0.8)}) scale(${s}) translate(10 -6)`);
    }
  }

  function labels() {
    if (!model) return;
    const forced = new Set(focusNodes());
    if (model.level === 'blocks' && nodeOf(selected)) forced.add(nodeOf(selected));
    if (trace) for (const id of traceIds()) if (nodeOf(id)) forced.add(nodeOf(id));
    if (route?.here && nodeOf(route.here)) forced.add(nodeOf(route.here));
    declutter({
      model, view: vp.view, els, guideEls, forced, matches, chosen: model.level === 'blocks' ? selected : selectedProp,
      glyphs: shownColour() === 'mastery' && model.level === 'blocks', fullAt: FULL_LABELS[model.level],
      muted: route ? (n) => !route.ids.has(n.blockId) : focusing() ? (n) => n.block.milestone !== msFocus : null,
    });
  }

  /* ── milestone focus: what lies outside the chosen milestone steps back (a trace or a path, drawn over
     everything, wins) ── */

  const focusing = () => !!msFocus && !trace && !route && !!model?.nodes.some((n) => n.block.milestone === msFocus);

  function applyFocus() {
    if (!model) return;
    const on = focusing();
    const inside = (n) => on && n.block.milestone === msFocus;
    root.classList.toggle('ms-focus', on);
    for (const n of model.nodes) els.get(n.id).g.classList.toggle('ms-in', inside(n));
    for (const l of model.links) {
      const path = edgeEls.get(l.key);
      path.classList.toggle('ms-in', inside(l.s) && inside(l.t));
      path.classList.toggle('ms-touch', inside(l.s) !== inside(l.t));      // what the milestone stands on, or feeds
    }
    for (const h of hullEls) h.g.classList.toggle('ms-in', inside(h.group.members[0]));
    for (const e of guideEls) e.g.classList.toggle('ms-in', on && e.guide.msId === msFocus);
    labels();
  }

  /* The cluster labels of the milestone arrangement count solid blocks: say the new numbers when the states move. */
  function relabelGuides() {
    const info = milestoneInfo(graph);
    for (const e of guideEls) {
      const m = e.guide.msId != null && info.byId.get(e.guide.msId);
      if (!m) continue;
      e.guide.text = milestoneGuide(m, info.next);
      e.lab.firstChild.textContent = e.guide.text;
    }
  }

  /* ── highlight and selection ── */

  function paint() {
    if (!model) return;
    for (const node of lit) node.classList.remove('hl');
    lit = [];
    const focus = trace || route ? [] : focusNodes();
    root.classList.toggle('dim', focus.length > 0);
    root.classList.toggle('needs-only', needsOnly);
    const mark = (node) => { if (node) { node.classList.add('hl'); lit.push(node); } };
    for (const n of focus) {
      mark(els.get(n.id).g);
      for (const l of [...n.in, ...n.out]) {
        if (!linkShown(l)) continue;
        const path = edgeEls.get(l.key);
        mark(path);
        path.parentNode.append(path);                       // above the dimmed ones
        mark(els.get((l.s === n ? l.t : l.s).id).g);
      }
    }
    for (const h of hullEls) h.g.classList.toggle('sel', h.group.id === selected);
    labels();
  }

  function setRoving(id) {
    if (roving && els.get(roving)) els.get(roving).g.setAttribute('tabindex', -1);
    const fallback = model?.nodes.find((n) => n.open) ?? model?.nodes[0];
    roving = id && els.has(id) ? id : fallback?.id ?? null;
    if (roving) els.get(roving).g.setAttribute('tabindex', 0);
  }

  function markSelected() {
    for (const e of gNodes.querySelectorAll('[aria-selected="true"]')) e.setAttribute('aria-selected', 'false');
    const id = model?.level === 'props' ? selectedProp : selected;
    if (id && els.has(id)) {
      const { g } = els.get(id);
      g.setAttribute('aria-selected', 'true');
      if (!g.nextSibling) return;                           // its label goes above its neighbours
      const focused = document.activeElement === g;
      if (gNodes.moveBefore) gNodes.moveBefore(g, null);    // keeps the focus where it is
      else { gNodes.append(g); if (focused) g.focus({ preventScroll: true }); }
    }
  }

  function setSelected(id, { focus = false, prop = null } = {}) {
    selected = id && graph?.blocks.some((b) => b.id === id) ? id : null;
    selectedProp = selected && prop && nodeOf(prop)?.blockId === selected ? prop : null;
    if (!model) return;
    if (!hover && carded && carded.blockId !== selected) tip.hide({ now: true });    // a card left by the keyboard
    markSelected();
    const own = model.level === 'props' ? selectedProp ?? model.nodes.find((n) => n.blockId === selected)?.id : selected;
    if (own) {
      setRoving(own);
      if (focus) els.get(own).g.focus({ preventScroll: true });
    }
    paint();
    hooks.onState?.();
  }

  /* ── pins ── */

  function release(id) {
    const n = nodeOf(id);
    if (!n || n.fx == null) return;
    n.fx = null; n.fy = null;
    delete pins[id];
    savePins();
    els.get(id).g.classList.remove('pinned');
    sim.reheat(0.3);
    run();
    hooks.onState?.();
  }

  function resetLayout() {
    if (!model) return;
    store.set(pinsKey(), {});
    views.delete(`${graph.track.id}|${model.level}`);
    auto = true;
    seed(model, graph, shownMode());
    layout({ fresh: true });
    paint();
  }

  /* ── trace ── */

  const traceIds = () => (trace ? [trace.data.origin, ...trace.data.suspects.flatMap((s) => s.path ?? [s.block_id])] : []);

  /** The trace and the roadmap's path, drawn over the nodes (the trace clears every badge, so it goes first). */
  function showTrace() {
    tracePaths = drawTrace({ root, gTrace, els, nodeOf }, model.level === 'blocks' ? trace : null);
    routeLines = drawRoute({ root, gRoute, els, nodeOf }, model.level === 'blocks' ? route : null);
    render();
  }

  function setTrace(data, { ai = null, frame: frameIt = false, inset } = {}) {
    const was = shownLevel();
    trace = data ? { data, ai } : null;
    if (!model) return;
    if (shownLevel() !== was) rebuild(); else { showTrace(); paint(); applyFocus(); }
    if (data && frameIt) fit([...new Set(traceIds())], { inset });
    hooks.onState?.();
  }

  /* ── a roadmap's path ── */

  function setRoute(data, { frame: frameIt = false, inset } = {}) {
    const was = shownLevel();
    route = data ? { ...data, ids: new Set(data.steps.map((s) => s.id)) } : null;
    if (!model) return;
    if (shownLevel() !== was) rebuild(); else { showTrace(); paint(); applyFocus(); }
    if (route && frameIt && route.ids.size) fit([...route.ids], { inset });
    hooks.onState?.();
  }

  /* ── hover card ── */

  function anchorOf(n) {
    const r = host.getBoundingClientRect();
    const v = vp.view;
    return { x: r.left + n.px * v.k + v.x, y: r.top + n.py * v.k + v.y, r: n.r * v.k };
  }

  /** The node's milestone for the hover card: {id, name, index, status}, or null on a track without milestones. */
  function milestoneOfNode(n) {
    const info = milestoneInfo(graph);
    const m = info.byId.get(n.block.milestone);
    return m ? { id: m.id, name: m.name, index: info.pos.get(m.id), status: info.status(m.id) } : null;
  }

  function showCard(n) {
    const pinned = n.fx != null;
    carded = n;
    if (n.prop) {
      tip.show(n.id, () => propCard(n, { pinned, milestone: milestoneOfNode(n) }), anchorOf(n));
      return;
    }
    const b = n.block;
    const ci = graph.chapters.findIndex((c) => c.id === b.chapter);
    const count = (list) => list.filter((l) => l.kind !== 'relates').length;
    const info = () => ({
      chapter: graph.chapters[ci]?.name, hue: chapterHue(Math.max(0, ci)), needs: count(n.in), unlocks: count(n.out),
      open: n.open, pinned, definition: defs.get(b.id) ?? null, milestone: milestoneOfNode(n),
    });
    tip.show(n.id, () => blockCard(n, info()), anchorOf(n));
    if (!defs.has(b.id) && hooks.definition) {
      defs.set(b.id, null);
      hooks.definition(b.id).then((text) => {
        defs.set(b.id, text ?? '');
        if (tip.key === n.id) tip.refresh();
      }, () => defs.delete(b.id));
    }
  }

  function setHover(n) {
    if (n === hover) return;
    hover = n;
    paint();
    if (n) showCard(n); else tip.hide();
  }

  gNodes.addEventListener('pointerover', (e) => {
    if (e.pointerType !== 'mouse' || vp.dragging) return;
    const n = nodeOf(e.target.closest?.('.gnode')?.dataset.id);
    if (n) setHover(n);
  });
  gNodes.addEventListener('pointerout', (e) => {
    if (e.pointerType !== 'mouse' || e.relatedTarget?.closest?.('.gnode')) return;
    setHover(null);
  });
  gNodes.addEventListener('focusin', (e) => {
    const n = nodeOf(e.target.closest?.('.gnode')?.dataset.id);
    if (n && e.target.matches(':focus-visible')) showCard(n);
  });
  gNodes.addEventListener('focusout', () => { if (!hover) tip.hide(); });

  /* ── keyboard: arrows go to the nearest neighbour in that direction ── */

  function neighbour(n, key) {
    const [ux, uy] = { ArrowUp: [0, -1], ArrowDown: [0, 1], ArrowLeft: [-1, 0], ArrowRight: [1, 0] }[key];
    const pick = (list) => {
      let best = null;
      for (const o of list) {
        const dx = o.px - n.px;
        const dy = o.py - n.py;
        const d = Math.hypot(dx, dy);
        const along = d ? (dx * ux + dy * uy) / d : 0;
        if (along < 0.5) continue;                          // outside a 60 degree cone around the arrow
        const cost = d / (along * along);
        if (!best || cost < best.cost) best = { o, cost };
      }
      return best?.o ?? null;
    };
    const linked = [...n.in, ...n.out].filter(linkShown).map((l) => (l.s === n ? l.t : l.s));
    return pick(linked) ?? pick(model.nodes.filter((o) => o !== n));
  }

  gNodes.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.altKey || e.ctrlKey || e.metaKey || e.shiftKey) return;
    const n = nodeOf(e.target.closest?.('.gnode')?.dataset.id);
    if (!n) return;
    if (e.key === 'Enter' || e.key === ' ') {
      e.preventDefault();
      hooks.onSelect?.(n.blockId, { via: 'key', activate: true, prop: n.prop?.id ?? null });
      return;
    }
    if (!['ArrowUp', 'ArrowDown', 'ArrowLeft', 'ArrowRight'].includes(e.key)) return;
    const next = neighbour(n, e.key);
    if (!next) return;                                      // nothing that way: let the key through
    e.preventDefault();
    setRoving(next.id);
    els.get(next.id).g.focus({ preventScroll: true });
    hooks.onSelect?.(next.blockId, { via: 'key', prop: next.prop?.id ?? null });
    reveal(next.id);
  });

  new ResizeObserver(() => {
    if (!model || !host.clientWidth) return;
    if (sim && !sim.resting) run();
    else if (auto) fit(null, { glide: false });
    else labels();
  }).observe(host);

  /* ── the controls ── */

  function setGraph(next, props = propsData) {
    const sig = `${next.track.id}|${next.blocks.map((b) => `${b.id}@${b.level}:${b.milestone ?? ''}`).join(',')}`
      + `|${(next.milestones ?? []).map((m) => m.id).join(',')}|${next.edges.length}|${props.props.length}|${props.chains.length}`;
    if (graph && model && graph.track.id !== next.track.id) views.set(`${graph.track.id}|${model.level}`, { ...vp.view, auto });
    const sameTrack = graph?.track.id === next.track.id;
    graph = next;
    propsData = props;
    open = openBlocks(graph);
    root.dataset.colour = shownColour();                    // a track without milestones is not coloured by them
    if (sig === signature && model) {                       // same structure: only the states moved
      const blocks = new Map(graph.blocks.map((b) => [b.id, b]));
      for (const n of model.nodes) {
        n.block = blocks.get(n.blockId);
        n.open = open.has(n.blockId);
        const { g, glyph } = els.get(n.id);
        const keep = ['hl', 'label-off', 'label-in', 'on-path', 'suspect', 'trace-origin', 'ai-pick', 'fade', 'ms-in',
          'on-route', 'route-done', 'route-here'].filter((c) => g.classList.contains(c));
        g.setAttribute('class', `${nodeClass(n, matches.has(n.blockId))} ${keep.join(' ')}`);
        g.setAttribute('aria-label', nodeLabel(n, graph.milestones));
        glyph.setAttribute('d', GLYPH[n.block.state] ?? '');
      }
      hullEls.forEach(paintHull);
      relabelGuides();
      paint();
      applyFocus();
      return;
    }
    signature = sig;
    if (!sameTrack) { defs.clear(); trace = null; auto = true; }
    selected = graph.blocks.some((b) => b.id === selected) ? selected : null;
    selectedProp = null;
    rebuild();
  }

  function change(key, value, apply) {
    store.set(`graph.${key}`, value);
    if (model) apply();
    hooks.onState?.();
  }

  return {
    setGraph,
    setSelected,
    setTrace,
    setRoute,
    emphasize: (suspectId) => emphasize({ els }, trace, tracePaths, suspectId),
    fit: () => fit(null),
    fitTo: (ids, opts) => fit(ids, opts),
    zoomBy: (factor) => vp.zoomAt(factor, undefined, undefined, { glide: true }),
    reveal,
    setNeedsOnly(on) {
      if (needsOnly === !!on) return;
      needsOnly = !!on;
      if (!model) return;
      for (const l of model.links) if (!linkShown(l)) edgeEls.get(l.key).setAttribute('d', '');
      layout();
      paint();
    },
    spotlightOpen(on) { root.classList.toggle('spot-open', !!on); },
    focus() { if (roving && els.get(roving)) els.get(roving).g.focus({ preventScroll: true }); },
    setMatches(ids) {
      matches = new Set(ids);
      for (const n of model?.nodes ?? []) els.get(n.id).g.classList.toggle('match', matches.has(n.blockId));
      labels();
    },
    setMilestoneFocus(id) {
      if ((id ?? null) === msFocus) return;
      msFocus = id ?? null;
      applyFocus();
    },
    setColour(value) { colour = value; root.dataset.colour = shownColour(); change('colour', value, labels); },
    setArrange(value) {
      if (value === mode) return;
      const was = shownMode();
      mode = value;
      change('arrange', value, () => { if (shownMode() !== was) { auto = true; layout(); } });
    },
    setLevel(value) {
      if (value === level) return;
      const was = shownLevel();
      if (model) views.set(`${graph.track.id}|${model.level}`, { ...vp.view, auto });
      level = value;
      change('level', value, () => { if (shownLevel() !== was) { auto = true; rebuild(); } });
    },
    release,
    resetLayout,
    get state() {
      const own = model?.level === 'props' ? selectedProp : selected;
      return {
        level, colour: shownColour(), arrange: shownMode(), hasProps: propsData.props.length > 0, tracing: !!trace, routing: !!route,
        hasMilestones: hasMilestones(), pinned: Object.keys(pins).length, selectedPinned: own && pins[own] ? own : null,
      };
    },
    get open() { return open; },
    get view() { return vp.view; },
  };
}
