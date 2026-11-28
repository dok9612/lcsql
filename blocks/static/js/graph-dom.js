/* graph-dom.js: the SVG of the node graph. Construction only: graph.js moves these elements and sets their classes;
 * app.css ("node graph") and graph-climb.css decide what each class looks like.
 *
 *   skeleton() -> {root, world, gBlockEdges, gHulls, gGuides, gBlockLit, gEdges, gRoute, gTrace, gNodes, mark}
 *                                                    the layers, bottom to top. The blocks' links run under the boxes
 *                                                    (gBlockEdges) and, when lit, over them (gBlockLit); `mark` is the
 *                                                    sight on the proposition in focus.
 *   buildNodes(model, graph, matches) -> Map(node id -> {g, lab, badge, glyph, spark, flags, rung, arc, where, glyphed,
 *                                                       cls})
 *   buildEdges(model) -> Map(link key -> path)       needs and chains drawn last, on top
 *   buildBlockEdges(model) -> Map(link key -> path)  block-to-block arrows between the boxes (proposition level)
 *   buildHulls(model) -> [{group, g, box, lab}]      one rounded box per block (proposition level)
 *   buildGuides(guides) -> [{guide, g, lab, line}]   row and cluster labels of an arrangement
 *   nodeState(n)                                     the standing a node shows: a proposition's own once the climb is
 *                                                    known, else its block's
 *   nodeClasses(n, matched) -> [class], nodeLabel(n, milestones, climb), paintNode(n, e, ctx), paintHull(h), GLYPH
 *                                                    for repainting when the states or the climb move
 *   ringRadius(n)                                    radius of a proposition's ring of rungs
 *
 * A node's style carries its chapter hue (--ch-h) and, on a track with milestones, its milestone colour (--ms-c):
 * the colour modes pick one of them.
 *
 * The climb (node.climb, from /api/climb) on a node: a proposition gets a ring of up to five arcs, one per rung it
 * can reach (`top`), the ones climbed drawn heavy (`rung`), and small marks for `slipped` (a falling triangle) and
 * `due` (a clock); one with no problem (`top` 0) is drawn hollow. A block gets one arc outside its open ring: the
 * share of its testable propositions at Solo or above. A source (nothing comes before it) carries a small four-point
 * star at its upper left in every colour mode.
 */
import { svg, STATE, milestoneColour } from './ui.js';
import { chapterHue } from './map.js';

export const GLYPH = {                                     // drawn in a circle of radius 1
  weak: 'M-.36 -.36L.36 .36M.36 -.36L-.36 .36',
  shaky: 'M0 -.56A.56 .56 0 0 0 0 .56Z',
  solid: 'M-.42 .02L-.13 .31L.42 -.29',
};
const f1 = (v) => v.toFixed(1);
const TAU = Math.PI * 2;

const stateOf = (block) => (STATE[block.state] ? block.state : 'unseen');

/** The standing a node shows: a proposition's own once the climb has it, else its block's. */
export function nodeState(n) {
  const own = n.prop ? n.climb?.state : null;
  return own && STATE[own] ? own : stateOf(n.block);
}

/** Share of a block's testable propositions at Solo (rung 3) or above, 0..1; null when none is testable. */
export function soloShare(c) {
  if (!c?.testable || !Array.isArray(c.dist)) return null;
  return (c.dist[3] + c.dist[4] + c.dist[5]) / c.testable;
}

/** How many of a block's testable propositions have left the ground (rung 1 or above). */
const begun = (c) => (Array.isArray(c?.dist) ? c.dist.slice(1).reduce((s, v) => s + v, 0) : 0);

export function skeleton() {
  // graph.js sizes the markers with the zoom (data-size: how large on screen at 100%; data-cap: at most this many
  // times the smallest node's radius, so a head is never larger than the nodes when zoomed far out)
  const marker = (id, size, cap) => svg('marker', {
    id, viewBox: '0 0 10 10', refX: 9.2, refY: 5, markerWidth: size, markerHeight: size, orient: 'auto', markerUnits: 'userSpaceOnUse',
    dataset: { size, cap },
  }, svg('path', { d: 'M0.6 0.9 L9.6 5 L0.6 9.1 L2.6 5 Z' }));
  const gBlockEdges = svg('g.gbedges', { 'aria-hidden': 'true' });   // block to block, under the boxes
  const gHulls = svg('g.ghulls');
  const gGuides = svg('g.gguides', { 'aria-hidden': 'true' });
  const gBlockLit = svg('g.gbedges.lit', { 'aria-hidden': 'true' }); // the lit ones, over the boxes
  const gEdges = svg('g.gedges', { 'aria-hidden': 'true' });
  const gRoute = svg('g.groute', { 'aria-hidden': 'true' });       // a roadmap's path (graph-route.js)
  const gTrace = svg('g.gtrace', { 'aria-hidden': 'true' });
  const gNodes = svg('g.gnodes', { role: 'listbox' });
  // the sight on the proposition in focus: a ring and four ticks, one size on screen (graph.js places it)
  const mark = svg('g.gmark', { 'aria-hidden': 'true', visibility: 'hidden' },
    svg('circle.mk-case'), svg('path.mk-case.mk-ticks'), svg('circle.mk-ring'), svg('path.mk-ticks'));
  const world = svg('g.gworld', gBlockEdges, gHulls, gGuides, gBlockLit, gEdges, gRoute, gTrace, gNodes, mark);
  const root = svg('svg.graph', { dataset: { level: 'blocks' } },
    svg('defs', marker('g-arr', 9, 1.5), marker('g-arr-hi', 13, 2.1), marker('g-arr-2', 10, 1.7),
      marker('g-arr-b', 10, 2.6), marker('g-arr-b-hi', 15, 4), marker('g-arr-b-2', 11, 3),
      svg('radialGradient', { id: 'g-glow' }, svg('stop', { offset: '30%' }), svg('stop', { offset: '100%' }))),
    world);
  return { root, world, gBlockEdges, gHulls, gGuides, gBlockLit, gEdges, gRoute, gTrace, gNodes, mark };
}

/** The classes that say what a node is (not the passing ones: hl, pointed, label-off, a trace's, a path's). */
export function nodeClasses(n, matched) {
  const c = n.climb;
  const share = n.prop ? null : soloShare(c);
  return ['gnode', `st-${nodeState(n)}`, n.gen ? 'gen' : '', n.source ? 'source' : '', n.open ? 'open' : '',
    n.prop?.kind === 'trap' ? 'trap' : '', n.fx != null ? 'pinned' : '', matched ? 'match' : '',
    n.prop && c ? (c.top ? 'rungs' : 'bare') : '', ...(n.prop && c ? (c.flags ?? []).map((f) => `fl-${f}`) : []),
    share != null && begun(c) > 0 ? 'climbed' : ''].filter(Boolean);
}

export const nodeClass = (n, matched) => nodeClasses(n, matched).join(' ');

/** milestones: the /api/graph `milestones` (for the name of the node's milestone; [] or absent when none);
 *  climb: the /api/climb payload shown (for the rung names), or null */
export function nodeLabel(n, milestones = [], climb = null) {
  const b = n.block;
  const c = n.climb;
  const rung = (i) => climb?.rungs?.[i]?.name ?? `rung ${i}`;
  const src = n.source ? ' A source: nothing comes before it.' : '';
  if (n.prop) {
    let text = `${b.code} ${n.label}, ${n.prop.kind}: ${n.prop.text.trim().replace(/[^.!?]$/, '$&.')}${src}`;
    if (c) {
      const flags = (c.flags ?? []).map((f) => climb?.flags?.find((x) => x.id === f)?.name ?? f);
      text += c.top ? ` ${STATE[nodeState(n)].label}. Rung: ${rung(c.rung)}; its problems go up to ${rung(c.top)}.`
        + `${flags.length ? ` ${flags.join(', ')}.` : ''}`
        : ' No problem to solve on it.';
    }
    return text;
  }
  const ms = milestones[n.ms];
  const share = soloShare(c);
  return `${b.code}, ${b.name}. ${STATE[stateOf(b)].label}${b.done && b.state !== 'solid' ? ', done' : ''}`
    + `${n.open ? ', open: ready to learn' : ''}.${src} `
    + `${b.n_solved} of ${b.n_problems} problems solved. Level ${b.level}.${ms ? ` Milestone ${ms.id} ${ms.name}.` : ''} `
    + `${n.built} blocks are built on it.`
    + (share != null ? ` ${c.dist[3] + c.dist[4] + c.dist[5]} of ${c.testable} propositions at ${rung(3)} or above.` : '');
}

/** Radius of a proposition's ring of rungs: just outside its dot (a trap's diamond reaches further). */
export const ringRadius = (n) => (n.prop?.kind === 'trap' ? n.r * 1.13 : n.r) + 3.2;

/** An arc of radius R around the origin from turn a0 to turn a1 (0 = twelve o'clock, clockwise). */
function arc(R, a0, a1) {
  const at = (t) => `${f1(Math.sin(t * TAU) * R)} ${f1(-Math.cos(t * TAU) * R)}`;
  if (a1 - a0 >= 0.999) return `M${at(0)}A${f1(R)} ${f1(R)} 0 1 1 ${at(0.5)}A${f1(R)} ${f1(R)} 0 1 1 ${at(0)}`;
  return `M${at(a0)}A${f1(R)} ${f1(R)} 0 ${a1 - a0 > 0.5 ? 1 : 0} 1 ${at(a1)}`;
}

/** The arcs of rungs from+1 .. to, out of five around the circle, with a gap between two. */
function rungArcs(R, from, to) {
  let d = '';
  for (let i = from; i < to; i++) d += arc(R, i / 5 + 0.03, (i + 1) / 5 - 0.03);
  return d;
}

/** Bring a node's climb marks up to date with node.climb (ctx: {milestones, climb} for its label). */
export function paintNode(n, e, ctx) {
  const c = n.climb;
  if (e.rung) {
    const R = ringRadius(n);
    const top = c ? Math.max(0, Math.min(5, c.top ?? 0)) : 0;
    const rung = c ? Math.max(0, Math.min(top, c.rung ?? 0)) : 0;
    e.rung.firstChild.setAttribute('d', rungArcs(R, rung, top));    // what is left to climb
    e.rung.lastChild.setAttribute('d', rungArcs(R, 0, rung));       // what was climbed
  }
  if (e.arc) {
    const share = soloShare(c);
    const R = n.r + 7;
    e.arc.firstChild.setAttribute('d', share != null && begun(c) ? arc(R, 0, 1) : '');
    e.arc.lastChild.setAttribute('d', share ? arc(R, 0, Math.min(1, share)) : '');
  }
  e.glyph.setAttribute('d', GLYPH[nodeState(n)] ?? '');
  e.g.setAttribute('aria-label', nodeLabel(n, ctx.milestones, ctx.climb));
}

export function buildNodes(model, graph, matches) {
  const chapterIndex = new Map(graph.chapters.map((c, i) => [c.id, i]));
  const milestones = graph.milestones ?? [];
  const els = new Map();
  for (const n of [...model.nodes].sort((a, b) => b.r - a.r)) {         // small nodes on top of large ones
    const dot = n.prop?.kind === 'trap'
      ? svg('rect.dot', { x: -n.r * 0.8, y: -n.r * 0.8, width: n.r * 1.6, height: n.r * 1.6, rx: 1, transform: 'rotate(45)' })
      : svg('circle.dot', { r: f1(n.r) });
    const text = svg('text.glabel', { y: 11 }, svg('tspan.gcode', n.label));
    if (!n.prop) text.append(svg('tspan.gname', { x: 0, dy: '1.25em' }, n.block.short || n.block.name));
    const lab = svg('g.glab', text);
    const glyph = svg('path.glyph', { d: GLYPH[nodeState(n)] ?? '', transform: `scale(${f1(n.r)})` });
    const badge = svg('g.gbadge', svg('rect', { y: -8, height: 16, rx: 8 }), svg('text', { y: 3.6 }));
    // a source's star and a proposition's flags keep one size on screen (graph.js scales them back, like the badge)
    const spark = n.source ? svg('path.spark', { d: 'M0 -5.2L1.5 -1.5L5.2 0L1.5 1.5L0 5.2L-1.5 1.5L-5.2 0L-1.5 -1.5Z' }) : null;
    const flags = n.prop ? svg('g.gflags',
      svg('path.fl-slip', { d: 'M-4 -3H4L0 3.6Z' }),                                  // slipped: it fell back
      svg('g.fl-clock', { transform: 'translate(10 0)' }, svg('circle', { r: 3.8 }), svg('path', { d: 'M0 -2.2V0H1.8' }))) : null;   // due
    const rung = n.prop ? svg('g.rung', svg('path.rung-off'), svg('path.rung-on')) : null;
    const climbArc = n.prop ? null : svg('g.climb', svg('path.climb-track'), svg('path.climb-arc'));
    const matched = matches.has(n.blockId);
    const cls = nodeClasses(n, matched);
    const g = svg('g', {
      class: cls, role: 'option', tabindex: -1, 'aria-selected': 'false',
      'aria-label': nodeLabel(n, milestones), dataset: { id: n.id },
      style: { '--ch-h': chapterHue(chapterIndex.get(n.block.chapter) ?? 0), '--ms-c': n.ms >= 0 ? milestoneColour(n.ms) : null },
    },
    svg('circle.halo', { r: f1(n.prop ? n.r * 1.7 + 5 : n.r * 2 + 9), fill: 'url(#g-glow)' }),
    svg('circle.hit', { r: f1(Math.max(n.r + 3, 10)) }),
    svg('circle.ring.open-ring', { r: f1(n.r + 3.5) }),
    svg('circle.ring.sus-ring', { r: f1(n.r + 4) }),
    svg('circle.ring.pulse', { r: f1(n.r + 4) }),
    climbArc,
    dot,
    glyph,
    rung,
    svg('circle.ring.sel-ring', { r: f1(n.prop ? ringRadius(n) + 1.6 : n.r + 3.5) }),
    svg('circle.ring.focus-ring', { r: f1(n.prop ? ringRadius(n) + 4 : n.r + 10.5) }),
    svg('path.pin', { d: 'M0 0L3.4 3.4M-2.6 -.4L.4 -2.6', transform: `translate(${f1(n.r * 0.72 + 1.5)} ${f1(-n.r * 0.72 - 1.5)})` }),
    lab,
    spark,
    flags,
    badge);
    els.set(n.id, { g, lab, badge, glyph, spark, flags, rung, arc: climbArc, where: 'below', glyphed: false, cls });
  }
  return els;
}

export function buildEdges(model) {
  const order = { relates: 0, helps: 1, needs: 2, chain: 2 };
  const edgeEls = new Map();
  for (const l of [...model.links].sort((a, b) => order[a.kind] - order[b.kind])) {
    edgeEls.set(l.key, svg('path', { class: `gedge k-${l.kind}${l.s.g !== l.t.g ? ' cross' : ''}` }));
  }
  return edgeEls;
}

export function buildBlockEdges(model) {
  const order = { relates: 0, helps: 1, needs: 2 };
  const out = new Map();
  for (const l of [...model.blockLinks].sort((a, b) => order[a.kind] - order[b.kind])) {
    out.set(l.key, svg('path', { class: `gbedge k-${l.kind}` }));
  }
  return out;
}

/** The block's state on its hull: a class for the edge and the glyph beside the code. */
export function paintHull(h) {
  const st = stateOf(h.group.members[0].block);
  h.g.setAttribute('class', `ghull st-${st}`);
  h.lab.querySelector('.gstate').textContent = st === 'unseen' ? '' : STATE[st].glyph;
}

export function buildHulls(model) {
  return model.groups.map((group) => {
    const ms = group.members[0]?.ms ?? -1;                 // the block's milestone colour edges it when coloured so
    const g = svg('g', { dataset: { id: group.id }, style: { '--ms-c': ms >= 0 ? milestoneColour(ms) : null } }, svg('rect'),
      svg('g.glab', svg('text', { y: -5 }, svg('tspan.gcode', group.code), svg('tspan.gstate', { dx: 4 }),
        svg('tspan.gname', { dx: 6 }, group.short || group.name))));
    const h = { group, g, box: g.firstChild, lab: g.lastChild };
    paintHull(h);
    return h;
  });
}

export function buildGuides(guides) {
  return guides.map((guide) => {
    const row = guide.y != null;
    const lab = svg('g.glab', svg('text', guide.text));
    const style = guide.hue != null ? { '--ch-h': chapterHue(guide.hue) } : guide.ms != null ? { '--ms-c': milestoneColour(guide.ms) } : null;
    const g = svg('g.gguide', { class: [row ? 'row' : 'cluster', guide.ms != null ? 'ms' : ''], style }, row ? svg('path') : null, lab);
    return { guide, g, lab, line: row ? g.firstChild : null };
  });
}
