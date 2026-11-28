/* graph.js: the node graph. Blocks (or propositions) are round SVG nodes held by a force simulation (sim.js); the
 * arrangement (arrange.js) pulls them into rows or clusters; viewport.js pans, zooms and reports drags.
 * createGraph() returns the same controls as createMap() in map.js, plus the graph's own (level, colour by,
 * arrange, pins), so main.js can drive either view.
 *
 *   hooks: onSelect(blockId | null, {via: 'pointer' | 'key', activate, prop}), onView(view), onState(),
 *          onPoint({block, prop} | null) (what the pointer is on, or nothing),
 *          definition(blockId) -> Promise<string>, store {get(key, fallback), set(key, value)}
 *
 * Links are drawn to be read: at rest a plain line with a head; the links of the node in focus are bright (`needs`
 * and reasoning steps; `helps` and `relates` lit but quieter), and a flow runs along them in the direction of the
 * arrow. At the proposition level every block is a box and the blocks' own links run from box to box, under the
 * other boxes (`needs` always; `helps` and `relates` for the block in focus); a step between two propositions of
 * different blocks is faint until one of its ends is in focus. With a whole block in focus its box links and its own
 * steps are lit, not its steps into other blocks (the box links carry them).
 * A hover dims the rest strongly; a selection alone dims it only a little, so the map stays readable.
 * setPoint({block, prop} | null) points at a block or a proposition from outside the map (a row of the side panel
 * under the pointer): it is lit together with the selected block and the link between them, and when it is outside
 * the view a marker at the edge of the view shows which way it lies.
 *
 * setClimb(climb | null) shows the /api/climb payload (it may come late, or be for another track: it is shown while
 * its track is): with colour by mastery, each proposition takes its own standing and a ring of rungs, a block an arc
 * for the share of its propositions at Solo or above (graph-dom.js); the hover cards say the rung and the next step.
 * The proposition in focus (setSelected(id, {prop})) carries a sight that keeps one size on screen.
 *
 * A new layout is computed in slices of a frame while its seed stays on screen (the page keeps answering), then the
 * nodes glide to it; under prefers-reduced-motion the rest is computed in slices too and shown once.
 *
 * Colour by and arrange by 'milestone' are kept as chosen, but a track without milestones is shown by mastery and
 * arranged freely (state.colour and state.arrange report what is shown). setMilestoneFocus(id) steps back every node
 * outside that milestone. setRoute(route, {frame, inset}) draws a roadmap's path (graph-route.js); like a trace it
 * shows the blocks level and suspends the milestone focus while it is drawn.
 */
import { openBlocks, chapterHue } from './map.js';
import { el, milestoneInfo } from './ui.js';
import { createSim } from './sim.js';
import { blockModel, propModel } from './graph-model.js';
import { seed, arrange, linkPhysics, milestoneGuide, ARRANGEMENTS } from './arrange.js';
import { createViewport, reducedMotion } from './viewport.js';
import { createTooltip, blockCard, propCard } from './tooltip.js';
import { declutter, placeLabel, placeGuide } from './graph-labels.js';
import {
  skeleton, buildNodes, buildEdges, buildBlockEdges, buildHulls, buildGuides, nodeClasses, paintNode, paintHull, nodeState,
  ringRadius,
} from './graph-dom.js';
import { drawTrace, emphasize } from './graph-trace.js';
import { drawRoute } from './graph-route.js';

const FULL_LABELS = { blocks: 0.42, props: 1.05 };         // below this zoom only the labels that matter are shown
const TINY = 3;                                            // a proposition this small on screen (radius, px) carries no mark
const ROOMY = 5.5;                                         // from this large it shows its rungs
const LARGE = 8;                                           // and from this large its state glyph
const f1 = (v) => v.toFixed(1);

export function createGraph(host, hooks = {}) {
  const store = hooks.store ?? { get: (k, fallback) => fallback, set() {} };
  const { root, world, gBlockEdges, gHulls, gGuides, gBlockLit, gEdges, gRoute, gTrace, gNodes, mark: sight } = skeleton();
  const markers = [...root.querySelectorAll('marker')];
  host.append(root);
  const chip = el('div.gpoint', { hidden: true }, el('span.gp-arrow', { 'aria-hidden': 'true' }, '➜'), el('b'));   // toward a pointed block outside the view
  host.append(chip);
  const tip = createTooltip(host.parentNode);              // beside the surface, so a press on the card is not a pan
  const pick = (key, allowed, first = allowed[0]) => { const v = store.get(`graph.${key}`, first); return allowed.includes(v) ? v : first; };

  let graph = null;
  let propsData = { props: [], chains: [] };
  let model = null;
  let sim = null;
  let signature = '';
  let open = new Set();
  let level = pick('level', ['blocks', 'props']);
  let colour = pick('colour', ['mastery', 'generators', 'chapter', 'milestone']);
  let mode = pick('arrange', ARRANGEMENTS.map((a) => a[0]), 'milestone');   // by milestone until chosen otherwise: the foundations at the bottom
  let msFocus = null;                                      // milestone id: the nodes outside it step back
  const hasMilestones = () => (graph?.milestones?.length ?? 0) > 0;
  const shownColour = () => (colour === 'milestone' && !hasMilestones() ? 'mastery' : colour);
  const shownMode = () => (mode === 'milestone' && !hasMilestones() ? ARRANGEMENTS[0][0] : mode);
  root.dataset.colour = colour;
  let needsOnly = false;
  let selected = null;                                     // block id
  let selectedProp = null;
  let hover = null;                                        // node
  let point = null;                                        // {block, prop}: pointed at from outside the map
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
  let warming = 0;                                         // the unseen part of a new layout, a slice per frame
  let climb = null;                                        // the /api/climb payload (setClimb)
  let surfaceSize = null;                                  // the surface's size and place, kept until it is resized:
  let surfaceRect = null;                                  // never read inside a frame, after the frame has written
  let sightAt = '';
  const views = new Map();                                 // track|level -> view, restored when coming back
  const defs = new Map();                                  // block id -> definition, for the hover card
  let els = new Map();                                     // node id -> {g, lab, badge, glyph, where, glyphed}
  let edgeEls = new Map();                                 // link key -> path
  let bedgeEls = new Map();                                // block link key -> path (proposition level)
  let hullEls = [];
  let guideEls = [];

  const shownLevel = () => (level === 'props' && propsData.props.length && !trace && !route ? 'props' : 'blocks');
  const nodeOf = (id) => model?.byId.get(id) ?? null;
  const linkShown = (l) => !(needsOnly && (l.kind === 'helps' || l.kind === 'relates'));
  const size = () => (surfaceSize ??= vp.size());
  const climbShown = () => (climb && graph && climb.track === graph.track.id ? climb : null);
  const climbMarks = () => shownColour() === 'mastery' && !!climbShown() && !trace && !route;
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
    const { w, h } = size();
    const left = (inset.left ?? 0) + (guides[0]?.y != null ? 30 : 0);   // room for the row labels
    const top = inset.top ?? 0;                              // a bar floating over the map
    const bottom = inset.bottom ?? 46;                       // the floating tools
    const k = Math.min((w - left - pad * 2) / Math.max(60, b.x1 - b.x0), (h - top - bottom - pad * 2) / Math.max(60, b.y1 - b.y0), maxK);
    return { k, x: left + (w - left) / 2 - ((b.x0 + b.x1) / 2) * k, y: top + (h - top - bottom) / 2 - ((b.y0 + b.y1) / 2) * k };
  }

  /** What a fitted view frames: with a milestone in focus, that milestone and the selected block (leaving the focus
   *  shows the whole map again); otherwise the whole map. */
  function framed() {
    if (!msFocus || trace || route) return model.nodes;
    const keep = model.nodes.filter((n) => n.block.milestone === msFocus || n.blockId === selected);
    return keep.length ? keep : model.nodes;
  }

  function fit(ids, { glide = true, ...opts } = {}) {
    if (!model) return;
    const want = ids && new Set(ids);                       // block ids frame their propositions at that level
    const nodes = ids ? model.nodes.filter((n) => want.has(n.id) || want.has(n.blockId)) : framed();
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
    const { w, h } = size();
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
    bedgeEls = buildBlockEdges(model);
    hullEls = buildHulls(model);
    gNodes.replaceChildren(...[...els.values()].map((e) => e.g));
    gEdges.replaceChildren(...edgeEls.values());
    gBlockEdges.replaceChildren(...bedgeEls.values());
    gBlockLit.replaceChildren();
    gHulls.replaceChildren(...hullEls.map((h) => h.g));
    lit = [];
    labelK = 0;
    sightAt = '';
    applyClimb();
  }

  /* ── layout: arrangement, pins, the simulation loop ── */

  const pinsKey = () => `graph.pins.${graph.track.id}.${model.level}.${shownMode()}`;
  const savePins = () => store.set(pinsKey(), pins);

  function layout({ fresh = false } = {}) {
    cancelAnimationFrame(raf);
    raf = 0;
    cancelAnimationFrame(warming);
    warming = 0;
    root.classList.remove('laying');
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
      const saved = views.get(`${graph.track.id}|${model.level}`);
      if (saved) { vp.set(saved); auto = saved.auto; follow = false; }
      else { fit(null, { glide: false }); follow = true; }  // the seed, framed; the camera then follows the glide
      render();
    } else if (auto) follow = true;
    applyFocus();                                           // the guides are new
    hooks.onState?.();
    // The rough part of a new layout is never seen: the physics runs ahead without cooling until its forces balance,
    // while the seed stays on screen. In slices of a frame, so the page keeps answering (a large track needs a few
    // hundred milliseconds), then the nodes glide from the seed to the result.
    if (fresh && !warm(32)) {                               // a small graph is done here, under a long task's 50ms
      root.classList.add('laying');
      const step = () => {
        warming = 0;
        if (!warm(10)) { warming = requestAnimationFrame(step); return; }
        root.classList.remove('laying');
        run();
      };
      warming = requestAnimationFrame(step);
      return;
    }
    run();
  }

  /** Tick without cooling until the forces balance (or 300 ticks), for at most `ms`: true when done. */
  function warm(ms) {
    const t0 = performance.now();
    while (sim.flow >= sim.options.flow && sim.age < 300 && performance.now() - t0 < ms) sim.tick({ cool: false });
    return sim.flow < sim.options.flow || sim.age >= 300;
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
    if (!sim || !host.clientWidth || warming) return;       // a new layout's first part: run() follows it
    if (reducedMotion() && !live) {
      cancelAnimationFrame(raf);
      raf = 0;
      const step = () => {                                  // to rest in slices of a frame, then shown at once
        raf = 0;
        const t0 = performance.now();
        while (!sim.resting && sim.age < 2000 && performance.now() - t0 < 12) sim.tick();
        if (!sim.resting && sim.age < 2000) { raf = requestAnimationFrame(step); return; }
        rest();
        if (shown) world.animate?.([{ opacity: 0.35 }, { opacity: 1 }], { duration: 180, easing: 'ease-out' });
        shown = true;
      };
      step();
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
      const want = fitView(framed());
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

  /* Paint where everything is. Called every frame while the layout moves: an attribute is written only when its
     value changed (a node at rest, a link between two of them, costs nothing to the style and layout). */
  function render() {
    const k = vp.view.k;
    for (const n of model.nodes) {
      const e = els.get(n.id);
      const at = `translate(${f1(n.px)} ${f1(n.py)})`;
      if (e.at !== at) { e.g.setAttribute('transform', at); e.at = at; }
    }
    for (const l of model.links) {
      if (!linkShown(l)) continue;
      const dx = l.t.px - l.s.px;
      const dy = l.t.py - l.s.py;
      const d = Math.hypot(dx, dy) || 1;
      const a = l.s.r + 1.5;
      const b = l.t.r + (l.kind === 'relates' ? 1.5 : 3);
      const path = d <= a + b ? '' : `M${f1(l.s.px + (dx / d) * a)} ${f1(l.s.py + (dy / d) * a)}L${f1(l.t.px - (dx / d) * b)} ${f1(l.t.py - (dy / d) * b)}`;
      if (l.d !== path) { edgeEls.get(l.key).setAttribute('d', path); l.d = path; }
    }
    for (const h of hullEls) {                               // a rounded box around the block's propositions
      const b = bounds(h.group.members, true);
      const w = b.x1 - b.x0 + 16;
      const ht = b.y1 - b.y0 + 16;
      const box = `${f1(b.x0 - 8)} ${f1(b.y0 - 8)} ${f1(w)} ${f1(ht)}`;
      if (h.at !== box) {
        h.at = box;
        for (const [name, v] of [['x', b.x0 - 8], ['y', b.y0 - 8], ['width', w], ['height', ht], ['rx', Math.min(w, ht, 44) / 2]]) h.box.setAttribute(name, f1(v));
      }
      h.rect = { cx: (b.x0 + b.x1) / 2, cy: (b.y0 + b.y1) / 2, hw: w / 2, hh: ht / 2 };
      placeHullLabel(h, k);
    }
    for (const l of model.blockLinks) {                      // from the edge of one box to the edge of the other
      if (!linkShown(l)) continue;
      const a = hullEls[l.s].rect;
      const b = hullEls[l.t].rect;
      const dx = b.cx - a.cx;
      const dy = b.cy - a.cy;
      const d = Math.hypot(dx, dy) || 1;
      const out = (r) => Math.min(dx ? r.hw / Math.abs(dx) : Infinity, dy ? r.hh / Math.abs(dy) : Infinity);
      const t0 = out(a) + 3 / d;
      const t1 = 1 - out(b) - (l.kind === 'relates' ? 3 : 5) / d;
      const path = t1 - t0 < 8 / d ? '' : `M${f1(a.cx + dx * t0)} ${f1(a.cy + dy * t0)}L${f1(a.cx + dx * t1)} ${f1(a.cy + dy * t1)}`;
      if (l.d !== path) { bedgeEls.get(l.key).setAttribute('d', path); l.d = path; }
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
    placeChip();
    placeSight();
  }

  /** The sight on the proposition in focus: a ring with four ticks around its ring of rungs, one size on screen. */
  function placeSight() {
    const n = model?.level === 'props' && selectedProp ? nodeOf(selectedProp) : null;
    if (!n) {
      if (sightAt) { sight.setAttribute('visibility', 'hidden'); sightAt = ''; }
      return;
    }
    const k = vp.view.k;
    const R = Math.max(9, ringRadius(n) * k + 5);
    const at = `translate(${f1(n.px)} ${f1(n.py)}) scale(${(1 / k).toFixed(4)})|${f1(R)}`;
    if (at === sightAt) return;
    const [transform] = at.split('|');
    if (!sightAt) sight.setAttribute('visibility', 'visible');
    sightAt = at;
    sight.setAttribute('transform', transform);
    const ticks = `M0 ${f1(-R - 2)}V${f1(-R - 8)}M${f1(R + 2)} 0H${f1(R + 8)}M0 ${f1(R + 2)}V${f1(R + 8)}M${f1(-R - 2)} 0H${f1(-R - 8)}`;
    for (const c of sight.querySelectorAll('circle')) c.setAttribute('r', f1(R));
    for (const p of sight.querySelectorAll('path')) p.setAttribute('d', ticks);
  }

  /* ── labels: constant size on screen; the ones that matter first, the rest where there is room ── */

  function scaleLabels() {
    labelK = vp.view.k;
    const s = (1 / labelK).toFixed(4);
    // heads keep a readable size on screen at any zoom, and are never larger than the smallest nodes far out
    const grow = Math.min(1.25, Math.max(0.55, Math.sqrt(labelK)));
    const rMin = model?.rMin ?? 6.5;
    for (const m of markers) {
      const size = f1(Math.min((Number(m.dataset.size) * grow) / labelK, Number(m.dataset.cap) * rMin));
      m.setAttribute('markerWidth', size);
      m.setAttribute('markerHeight', size);
    }
    root.classList.toggle('box-names', labelK >= 0.85);      // a box carries its block's name once there is room
    root.classList.toggle('far', labelK < 0.6);              // far out: the links at rest are fainter
    for (const n of model?.nodes ?? []) {
      const e = els.get(n.id);
      placeLabel(n, e, labelK);
      if (model.level === 'blocks') e.badge.setAttribute('transform', `translate(${f1(n.r * 0.8)} ${f1(-n.r * 0.8)}) scale(${s}) translate(10 -6)`);
      else {                                                // how large a proposition is on screen: what it can carry
        const R = n.r * labelK;
        e.g.classList.toggle('tiny', R < TINY);
        e.g.classList.toggle('roomy', R >= ROOMY);
        e.g.classList.toggle('large', R >= LARGE);
      }
      placeMarks(n, e, s);
    }
    placeSight();
  }

  /** A source's star at the upper left of its dot, a proposition's flags at the upper right: one size on screen. */
  function placeMarks(n, e, s = (1 / vp.view.k).toFixed(4)) {
    const R = n.prop ? ringRadius(n) * 0.72 : n.r * 0.74;
    if (e.spark) e.spark.setAttribute('transform', `translate(${f1(-R)} ${f1(-R)}) scale(${s}) translate(-2.5 -2.5)`);
    if (e.flags && n.climb?.flags?.length) e.flags.setAttribute('transform', `translate(${f1(R)} ${f1(-R)}) scale(${s}) translate(4.5 -3.5)`);
  }

  function labels() {
    if (!model) return;
    const forced = new Set(focusNodes());
    if (model.level === 'blocks' && nodeOf(selected)) forced.add(nodeOf(selected));
    if (trace) for (const id of traceIds()) if (nodeOf(id)) forced.add(nodeOf(id));
    if (route?.here && nodeOf(route.here)) forced.add(nodeOf(route.here));
    for (const n of pointing()?.targets ?? []) forced.add(n);
    // what matters always carries its code (and a block its name when there is room): the neighbours of what is in
    // focus, the steps of a drawn path, and at the block level the milestone in focus and the open blocks
    const keep = new Set();
    for (const n of focusNodes()) for (const l of [...n.in, ...n.out]) if (linkShown(l) && !l.cross) keep.add(l.s === n ? l.t : l.s);
    if (model.level === 'blocks') {
      const msOn = focusing();
      for (const n of model.nodes) {
        if (route ? route.ids.has(n.id) : !trace && (msOn ? n.block.milestone === msFocus : n.open)) keep.add(n);
      }
    }
    const k = vp.view.k;
    const marks = climbMarks();
    const mastery = shownColour() === 'mastery';
    declutter({
      model, view: vp.view, size: size(), els, guideEls, boxes: boxLabels(), forced, keep, matches,
      chosen: model.level === 'blocks' ? selected : selectedProp,
      glyphs: (n) => mastery && nodeState(n) !== 'unseen' && (!n.prop || (marks && n.r * k >= LARGE)),
      below: marks ? (n) => (n.prop ? (n.climb?.top && n.r * k >= ROOMY ? ringRadius(n) - n.r + 1.5 : 0)
        : els.get(n.id).cls.includes('climbed') ? 8.5 : 0) : null,
      fullAt: FULL_LABELS[model.level],
      muted: route ? (n) => !route.ids.has(n.blockId) : focusing() ? (n) => n.block.milestone !== msFocus : null,
    });
    for (const h of hullEls) placeHullLabel(h, k);          // above its box, or inside its top (declutter chose)
  }

  /** The boxes' labels for declutter: tier 1 the selected, pointed or hovered block's box (always labelled), tier 2
   *  the boxes linked to the selected one, of the milestone in focus (else the open blocks), and the matches of the
   *  search (labelled where there is room), tier 3 the rest (only where they collide with nothing). */
  function boxLabels() {
    if (!hullEls.length) return [];
    const linked = new Set();
    if (selected) {
      for (const l of model.blockLinks) {
        if (!linkShown(l)) continue;
        const a = model.groups[l.s].id;
        const b = model.groups[l.t].id;
        if (a === selected) linked.add(b);
        if (b === selected) linked.add(a);
      }
    }
    const aimed = pointing();
    const first = new Set([selected, hover?.blockId, aimed && !aimed.own ? point.block : null].filter(Boolean));
    const msOn = focusing();
    return hullEls.map((h) => {
      const n = h.group.members[0];
      const id = h.group.id;
      const tier = first.has(id) ? 1
        : linked.has(id) || matches.has(id) || (msOn ? n.block.milestone === msFocus : n.open) ? 2 : 3;
      return { h, tier, muted: msOn && n.block.milestone !== msFocus ? 1 : 0, size: h.group.members.length };
    });
  }

  function placeHullLabel(h, k = vp.view.k) {
    if (!h.rect) return;
    const y = h.rect.cy - h.rect.hh + (h.where === 'in' ? 19 / k : 0);
    const lab = `translate(${f1(h.rect.cx)} ${f1(y)}) scale(${(1 / k).toFixed(4)})`;
    if (h.labAt !== lab) { h.lab.setAttribute('transform', lab); h.labAt = lab; }
  }

  /* ── the climb: a proposition's own standing and rungs, a block's share at Solo or above ── */

  /** Put each node's entry of the climb shown on it, and repaint what depends on it (its classes, its glyph, its
   *  rings, its name for assistive technology). Also used when only the states moved. */
  function applyClimb() {
    if (!model) return;
    const c = climbShown();
    root.classList.toggle('climbing', !!c);
    const ctx = { milestones: graph.milestones ?? [], climb: c };
    for (const n of model.nodes) {
      n.climb = c ? (n.prop ? c.props?.[n.id] : c.blocks?.[n.id]) ?? null : null;
      const e = els.get(n.id);
      syncClasses(n, e);
      paintNode(n, e, ctx);
      if (labelK) placeMarks(n, e);
    }
    if (carded && tip.key === carded.id) tip.refresh();
  }

  /** Set the classes that say what a node is, leaving the passing ones (hl, label-off, a trace's) alone. */
  function syncClasses(n, e = els.get(n.id)) {
    const next = nodeClasses(n, matches.has(n.blockId));
    for (const c of e.cls) if (!next.includes(c)) e.g.classList.remove(c);
    e.g.classList.add(...next);
    e.cls = next;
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
    for (const l of model.blockLinks) {
      const a = inside(model.groups[l.s].members[0]);
      const b = inside(model.groups[l.t].members[0]);
      bedgeEls.get(l.key).classList.toggle('ms-in', a && b);
      bedgeEls.get(l.key).classList.toggle('ms-touch', a !== b);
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

  /** What is pointed at from outside, as nodes: {targets, mine (the selected block's nodes), own}. `own` is a
   *  proposition of the selected block: it is shown as if the pointer were on it. Null when nothing is, or when it
   *  is the selected block itself. */
  function pointing() {
    if (!point || !model || trace || route) return null;
    const prop = model.level === 'props' && point.prop ? nodeOf(point.prop) : null;
    if (prop && prop.blockId === selected) return { targets: [prop], mine: [], own: true };
    if (!prop && point.block === selected) return null;
    const targets = prop ? [prop] : model.nodes.filter((n) => n.blockId === point.block);
    if (!targets.length) return null;
    return { targets, mine: selected ? model.nodes.filter((n) => n.blockId === selected) : [], own: false };
  }

  function paint() {
    if (!model) return;
    for (const node of lit) {
      node.classList.remove('hl', 'pointed');
      if (node.parentNode === gBlockLit) gBlockEdges.append(node);     // back under the boxes
    }
    lit = [];
    const aimed = hover ? null : pointing();
    const focus = trace || route ? [] : aimed?.own ? aimed.targets : focusNodes();
    const hot = !!hover || !!aimed;                         // a passing look dims the rest strongly, a selection a little
    root.classList.toggle('dim', hot && (focus.length > 0 || !!aimed));
    root.classList.toggle('soft', !hot && focus.length > 0);
    root.classList.toggle('needs-only', needsOnly);
    const mark = (node, extra) => { if (node) { node.classList.add('hl'); if (extra) node.classList.add(extra); lit.push(node); } };
    const raise = (path) => { mark(path); path.parentNode.append(path); };      // above the dimmed ones
    // a whole block in focus at the proposition level (selected, no proposition of it): its own steps are lit and its
    // box links; its steps into other blocks are left at rest, the box links carry them
    const whole = model.level === 'props' && !hover && !aimed && !selectedProp && !!selected;
    if (aimed && !aimed.own) {                              // the pointed block, the selected one, and what joins them
      const far = new Set(aimed.targets);
      const near = new Set(aimed.mine);
      const ring = model.level === 'blocks' || !!point.prop;   // a whole block at the proposition level: its box is
      for (const n of aimed.mine) mark(els.get(n.id).g);
      for (const n of aimed.targets) mark(els.get(n.id).g, ring ? 'pointed' : null);
      for (const l of model.links) {
        if (linkShown(l) && ((far.has(l.s) && near.has(l.t)) || (near.has(l.s) && far.has(l.t)))) raise(edgeEls.get(l.key));
      }
    } else {
      for (const n of focus) {
        mark(els.get(n.id).g, aimed?.own ? 'pointed' : null);
        for (const l of [...n.in, ...n.out]) {
          if (!linkShown(l) || (whole && l.cross)) continue;
          raise(edgeEls.get(l.key));
          mark(els.get((l.s === n ? l.t : l.s).id).g);
        }
      }
    }
    // the blocks' own links between the boxes: those of the selected block, or the one to the pointed block; lit,
    // they run over the boxes
    const other = aimed && !aimed.own ? point.block : null;
    for (const l of model.blockLinks) {
      if (!linkShown(l) || trace || route) continue;
      const a = model.groups[l.s].id;
      const b = model.groups[l.t].id;
      if (other ? (a === other && b === selected) || (a === selected && b === other) || (!selected && (a === other || b === other))
        : !hover && selected && (a === selected || b === selected)) {
        const path = bedgeEls.get(l.key);
        mark(path);
        gBlockLit.append(path);
      }
    }
    for (const h of hullEls) {
      h.g.classList.toggle('sel', h.group.id === selected);
      h.g.classList.toggle('pointed', h.group.id === other);
    }
    labels();
    placeChip();
    placeSight();
  }

  /** A pointed block that lies outside the view gets a marker at the edge of the view, on the way to it. */
  function placeChip() {
    const aimed = hover || !model ? null : pointing();
    const b = aimed && !aimed.own ? bounds(aimed.targets, true) : null;
    if (!b) { chip.hidden = true; return; }
    const { w, h } = size();
    const v = vp.view;
    const x = ((b.x0 + b.x1) / 2) * v.k + v.x;
    const y = ((b.y0 + b.y1) / 2) * v.k + v.y;
    const m = 34;
    const floor = h - 46;                                   // above the floating tools
    if (x >= m && x <= w - m && y >= m && y <= floor - m) { chip.hidden = true; return; }
    const cx = w / 2;
    const cy = floor / 2;
    const dx = x - cx;
    const dy = y - cy;
    const t = Math.min(dx ? ((dx > 0 ? w - m : m) - cx) / dx : Infinity, dy ? ((dy > 0 ? floor - m : m) - cy) / dy : Infinity);
    chip.hidden = false;
    chip.lastChild.textContent = aimed.targets[0].block.code + (aimed.targets[0].prop && point.prop ? ` · ${aimed.targets[0].label}` : '');
    chip.style.translate = `${Math.round(cx + dx * t)}px ${Math.round(cy + dy * t)}px`;
    chip.firstChild.style.rotate = `${Math.atan2(dy, dx).toFixed(3)}rad`;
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
    const r = (surfaceRect ??= host.getBoundingClientRect());
    const v = vp.view;
    const reach = n.prop && n.climb?.top ? ringRadius(n) : n.r;
    return { x: r.left + n.px * v.k + v.x, y: r.top + n.py * v.k + v.y, r: reach * v.k };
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
    surfaceRect = null;                                     // read once as the card opens, kept while it follows
    if (n.prop) {
      tip.show(n.id, () => propCard(n, { pinned, milestone: milestoneOfNode(n), climb: climbShown() }), anchorOf(n));
      return;
    }
    const b = n.block;
    const ci = graph.chapters.findIndex((c) => c.id === b.chapter);
    const count = (list) => list.filter((l) => l.kind !== 'relates').length;
    const info = () => ({
      chapter: graph.chapters[ci]?.name, hue: chapterHue(Math.max(0, ci)), needs: count(n.in), unlocks: count(n.out),
      open: n.open, pinned, definition: defs.get(b.id) ?? null, milestone: milestoneOfNode(n), climb: climbShown(),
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
    hooks.onPoint?.(n ? { block: n.blockId, prop: n.prop?.id ?? null } : null);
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
    surfaceSize = null;
    surfaceRect = null;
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
      const fresh = new Map(props.props.map((q) => [q.id, q]));          // their problem counts move too
      for (const n of model.nodes) {
        n.block = blocks.get(n.blockId);
        if (n.prop) n.prop = fresh.get(n.id) ?? n.prop;
        n.open = open.has(n.blockId);
      }
      applyClimb();                                         // classes, glyphs, rings and names (the climb may be older)
      hullEls.forEach(paintHull);
      relabelGuides();
      paint();
      applyFocus();
      return;
    }
    signature = sig;
    if (!sameTrack) { defs.clear(); trace = null; point = null; auto = true; }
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
      for (const l of model.links) if (!linkShown(l)) { edgeEls.get(l.key).setAttribute('d', ''); l.d = ''; }
      for (const l of model.blockLinks) if (!linkShown(l)) { bedgeEls.get(l.key).setAttribute('d', ''); l.d = ''; }
      layout();
      paint();
    },
    spotlightOpen(on) { root.classList.toggle('spot-open', !!on); },
    setPoint(next) {
      const now = next?.block ? { block: next.block, prop: next.prop ?? null } : null;
      if ((now?.block ?? null) === (point?.block ?? null) && (now?.prop ?? null) === (point?.prop ?? null)) return;
      point = now;
      if (model) paint();
    },
    focus() { if (roving && els.get(roving)) els.get(roving).g.focus({ preventScroll: true }); },
    setMatches(ids) {
      matches = new Set(ids);
      for (const n of model?.nodes ?? []) syncClasses(n);
      labels();
    },
    /** climb: the /api/climb payload, or null. Shown while its track is the one on the map. */
    setClimb(next) {
      climb = next ?? null;
      if (!model) return;
      applyClimb();
      labels();
    },
    setMilestoneFocus(id) {
      if ((id ?? null) === msFocus) return;
      msFocus = id ?? null;
      applyFocus();
      if (model && auto) fit(null);                       // the fitted view follows the focus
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
