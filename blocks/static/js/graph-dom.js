/* graph-dom.js: the SVG of the node graph. Construction only: graph.js moves these elements and sets their classes;
 * app.css ("node graph") decides what each class looks like.
 *
 *   skeleton() -> {root, world, gHulls, gGuides, gEdges, gRoute, gTrace, gNodes}     the layers, bottom to top
 *   buildNodes(model, graph, matches) -> Map(node id -> {g, lab, badge, glyph, where, glyphed})
 *   buildEdges(model) -> Map(link key -> path)       needs and chains drawn last, on top
 *   buildHulls(model) -> [{group, g, box, lab}]      one rounded box per block (proposition level)
 *   buildGuides(guides) -> [{guide, g, lab, line}]   row and cluster labels of an arrangement
 *   nodeClass(n, matched), nodeLabel(n, milestones), paintHull(h), GLYPH        for repainting when the states move
 *
 * A node's style carries its chapter hue (--ch-h) and, on a track with milestones, its milestone colour (--ms-c):
 * the colour modes pick one of them.
 */
import { svg, STATE, milestoneColour } from './ui.js';
import { chapterHue } from './map.js';

export const GLYPH = {                                     // drawn in a circle of radius 1
  weak: 'M-.36 -.36L.36 .36M.36 -.36L-.36 .36',
  shaky: 'M0 -.56A.56 .56 0 0 0 0 .56Z',
  solid: 'M-.42 .02L-.13 .31L.42 -.29',
};
const f1 = (v) => v.toFixed(1);

const stateOf = (block) => (STATE[block.state] ? block.state : 'unseen');

export function skeleton() {
  const marker = (id) => svg('marker', {
    id, viewBox: '0 0 8 8', refX: 7, refY: 4, markerWidth: 6.5, markerHeight: 6.5, orient: 'auto', markerUnits: 'userSpaceOnUse',
  }, svg('path', { d: 'M0.8 1.2 L7.4 4 L0.8 6.8 Z' }));
  const gHulls = svg('g.ghulls');
  const gGuides = svg('g.gguides', { 'aria-hidden': 'true' });
  const gEdges = svg('g.gedges', { 'aria-hidden': 'true' });
  const gRoute = svg('g.groute', { 'aria-hidden': 'true' });       // a roadmap's path (graph-route.js)
  const gTrace = svg('g.gtrace', { 'aria-hidden': 'true' });
  const gNodes = svg('g.gnodes', { role: 'listbox' });
  const world = svg('g.gworld', gHulls, gGuides, gEdges, gRoute, gTrace, gNodes);
  const root = svg('svg.graph', { dataset: { level: 'blocks' } },
    svg('defs', marker('g-arr'), marker('g-arr-hi'),
      svg('radialGradient', { id: 'g-glow' }, svg('stop', { offset: '30%' }), svg('stop', { offset: '100%' }))),
    world);
  return { root, world, gHulls, gGuides, gEdges, gRoute, gTrace, gNodes };
}

export function nodeClass(n, matched) {
  return ['gnode', `st-${stateOf(n.block)}`, n.gen ? 'gen' : '', n.open ? 'open' : '', n.prop?.kind === 'trap' ? 'trap' : '',
    n.fx != null ? 'pinned' : '', matched ? 'match' : ''].filter(Boolean).join(' ');
}

/** milestones: the /api/graph `milestones` (for the name of the node's milestone; [] or absent when none) */
export function nodeLabel(n, milestones = []) {
  const b = n.block;
  if (n.prop) return `${b.code} ${n.label}, ${n.prop.kind}: ${n.prop.text}`;
  const ms = milestones[n.ms];
  return `${b.code}, ${b.name}. ${STATE[stateOf(b)].label}${n.open ? ', open: ready to learn' : ''}. `
    + `${b.n_solved} of ${b.n_problems} problems solved. Level ${b.level}.${ms ? ` Milestone ${ms.id} ${ms.name}.` : ''} `
    + `${n.built} blocks are built on it.`;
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
    const glyph = svg('path.glyph', { d: GLYPH[stateOf(n.block)] ?? '', transform: `scale(${f1(n.r)})` });
    const badge = svg('g.gbadge', svg('rect', { y: -8, height: 16, rx: 8 }), svg('text', { y: 3.6 }));
    const g = svg('g', {
      class: nodeClass(n, matches.has(n.blockId)), role: 'option', tabindex: -1, 'aria-selected': 'false',
      'aria-label': nodeLabel(n, milestones), dataset: { id: n.id },
      style: { '--ch-h': chapterHue(chapterIndex.get(n.block.chapter) ?? 0), '--ms-c': n.ms >= 0 ? milestoneColour(n.ms) : null },
    },
    svg('circle.halo', { r: f1(n.prop ? n.r * 1.7 + 5 : n.r * 2 + 9), fill: 'url(#g-glow)' }),
    svg('circle.hit', { r: f1(Math.max(n.r + 3, 10)) }),
    svg('circle.ring.open-ring', { r: f1(n.r + 3.5) }),
    svg('circle.ring.sus-ring', { r: f1(n.r + 4) }),
    svg('circle.ring.pulse', { r: f1(n.r + 4) }),
    dot,
    glyph,
    svg('circle.ring.sel-ring', { r: f1(n.r + 3.5) }),
    svg('circle.ring.focus-ring', { r: f1(n.r + 6.5) }),
    svg('path.pin', { d: 'M0 0L3.4 3.4M-2.6 -.4L.4 -2.6', transform: `translate(${f1(n.r * 0.72 + 1.5)} ${f1(-n.r * 0.72 - 1.5)})` }),
    lab,
    badge);
    els.set(n.id, { g, lab, badge, glyph, where: 'below', glyphed: false });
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
      svg('g.glab', svg('text', { y: -5 }, group.code, svg('tspan.gstate', { dx: 4 }))));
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
