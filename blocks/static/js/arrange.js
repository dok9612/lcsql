/* arrange.js: where the node graph starts and where each arrangement pulls its nodes. Pure: no DOM.
 *
 *   seed(model, graph, mode)           a calm start: the layered layout of layout.js (rows by level, crossings
 *                                      reduced), shrunk to graph scale, and for 'free' wrapped into rings around
 *                                      the foundations; propositions start around their block
 *   linkPhysics(model, needsOnly)      rest length and strength of every link (hidden links are switched off)
 *   arrange(model, graph, mode) -> {sim: options for createSim, linkScale, guides}
 *       sets node.tx / node.ty (null = left to the physics) for mode 'free' | 'depth' | 'chapter' | 'mastery' |
 *       'milestone' (only for a track with milestones: graph.js falls back to 'free' for one without)
 *       guides: [{text, y}] a row label at height y  |  [{text, members: [node], hue?, ms?}] a cluster label
 *       (hue: a chapter's index; ms: a milestone's index, with ms id in msId)
 */
import { computeLayout, BW, BH } from './layout.js';
import { createSim } from './sim.js';
import { STATE } from './ui.js';

export const ARRANGEMENTS = [
  ['free', 'Free', 'Pure physics: linked ideas pull together'],
  ['depth', 'Depth', 'Rows by depth: the foundations at the bottom, reasoning runs upward'],
  ['chapter', 'Chapter', 'One cluster per chapter'],
  ['mastery', 'Mastery', 'One cluster per mastery state'],
  ['milestone', 'Milestone', 'One cluster per milestone, in order: m1 on the left, the last on the right'],
];

/** The label of a milestone's cluster: its id and name, how many of its blocks are solid, reached or next. */
export function milestoneGuide(m, next) {
  return `${m.id} ${m.name} · ${m.done ?? m.solid}/${m.blocks} done${m.reached ? ' ✓' : m === next ? ' · next' : ''}`;
}

const ROW = { blocks: 96, props: 40 };                       // distance between two depth rows
const ROOM = { blocks: 15, props: 7.5 };                     // space a node takes in a cluster, beyond its radius
const LINK = {                                               // rest length (plus both radii) and strength per kind
  needs: [36, 0.9], helps: [66, 0.22], relates: [80, 0.1], chain: [16, 0.9], cross: [56, 0.08],
};
// a block's propositions are drawn in a box (graph.js: their extent plus 8, the block's code and name on a line above
// it): the boxes keep this gap, and are at least as wide as a short name
const BOX = { pad: 8, top: 16, gap: 16, minW: 60, stiff: 0.5, passes: 2 };
const SIM = {
  blocks: { charge: 200, chargeRange: 240, pad: 6 },
  props: { charge: 45, chargeRange: 160, pad: 4, gravity: 0.03, groupPull: 0.4, groupRoom: 11, groupPad: 26, groupBox: BOX },
};
const SINK = { blocks: 5, props: 2 };                         // how much harder gravity pulls what the most is built on

/* The layered layout costs much on a large track (more than half a second for 150 blocks) and depends only on the
   structure: kept for the last few structures seen, so a level switch or a reset does not pay it again. */
const layered = new Map();
function layeredLayout(graph) {
  const key = `${graph.track?.id}|${graph.blocks.map((b) => `${b.id}@${b.level}:${b.chapter}`).join(',')}`
    + `|${graph.edges.map((e) => `${e.src}>${e.dst}>${e.kind}`).join(',')}`;
  let layout = layered.get(key);
  if (!layout) {
    layout = computeLayout(graph.blocks, graph.edges, graph.chapters, { w: 1500, h: 900 });
    layered.set(key, layout);
    if (layered.size > 4) layered.delete(layered.keys().next().value);
  }
  return layout;
}

export function seed(model, graph, mode) {
  const layout = layeredLayout(graph);
  const at = new Map();
  for (const [id, p] of layout.pos) {
    const x = (p.x + BW / 2 - layout.width / 2) * 0.5;
    const y = (p.y + BH / 2 - layout.height / 2) * 0.84;
    if (mode === 'free') {                                  // the same order, wrapped around the foundations
      const a = (x / (layout.width * 0.5)) * Math.PI * 2;
      const d = 30 + (layout.height * 0.42 - y) * 0.5;
      at.set(id, { x: Math.cos(a) * d, y: Math.sin(a) * d });
    } else {
      at.set(id, { x, y });
    }
  }
  if (model.level === 'blocks') {
    for (const n of model.nodes) Object.assign(n, at.get(n.id) ?? { x: 0, y: 0 });
    return;
  }
  for (const g of model.groups) {
    const c = at.get(g.id) ?? { x: 0, y: 0 };
    g.members.forEach((n, i) => {                           // a small sunflower around the block's place
      const a = i * 2.39996;
      const d = 9 * Math.sqrt(i + 0.5);
      n.x = c.x * 2.1 + Math.cos(a) * d;
      n.y = c.y * 1.5 + Math.sin(a) * d;
    });
  }
}

export function linkPhysics(model, needsOnly) {
  for (const l of model.links) {
    const kind = l.kind === 'chain' && l.s.g !== l.t.g ? 'cross' : l.kind;
    const [len, k] = LINK[kind];
    l.len = len + l.s.r + l.t.r;
    l.k = needsOnly && (l.kind === 'helps' || l.kind === 'relates') ? 0 : k;
  }
}

/** Centres for clusters that should not overlap; clusters that share links end up side by side. */
function placeClusters(clusters, links) {
  const total = clusters.reduce((s, c) => s + c.r, 0);
  const discs = clusters.map((c, i) => {
    const a = (i / clusters.length) * Math.PI * 2 - Math.PI / 2;
    return { x: Math.cos(a) * total * 0.42, y: Math.sin(a) * total * 0.26, r: c.r, q: 1 + c.r / 60 };
  });
  const weight = new Map();
  const index = new Map(clusters.map((c, i) => [c.key, i]));
  for (const [a, b] of links) {
    const i = index.get(a);
    const j = index.get(b);
    if (i == null || j == null || i === j) continue;
    const key = i < j ? `${i}|${j}` : `${j}|${i}`;
    weight.set(key, (weight.get(key) ?? 0) + 1);
  }
  const springs = [...weight].map(([key, w]) => {
    const [i, j] = key.split('|').map(Number);
    return { s: discs[i], t: discs[j], len: discs[i].r + discs[j].r + 26, k: Math.min(1, 0.2 + w * 0.12) };
  });
  createSim(discs, springs, { charge: 14, chargeRange: 4000, pad: 34, collide: 0.9, gravity: 0.05, maxHot: 400 }).settle(600);
  clusters.forEach((c, i) => { c.x = discs[i].x; c.y = discs[i].y * 0.82; });
}

function clusterRadius(members, room, sim) {
  if (sim.groupRoom == null) return Math.max(44, Math.sqrt(members.reduce((s, n) => s + (n.r + room) ** 2, 0)) * 1.12);   // at least room for its name
  // propositions pack into one disc per block (sim.js), and those discs keep a gap: a cluster holds the discs
  const discs = new Map();
  for (const n of members) discs.set(n.g, (discs.get(n.g) ?? 0) + (n.r + sim.groupRoom) ** 2);
  const area = [...discs.values()].reduce((s, a) => s + (Math.sqrt(a) * 1.05 + sim.groupPad / 2) ** 2, 0);
  return Math.max(44, Math.sqrt(area) * 1.12);
}

export function arrange(model, graph, mode) {
  const room = ROOM[model.level];
  const base = SIM[model.level];
  const sim = { ...base, groupLinks: model.groupLinks };
  let guides = [];
  let linkScale = 1;
  const most = Math.max(1, ...model.nodes.map((n) => n.built));
  for (const n of model.nodes) {
    n.tx = null;
    n.ty = null;
    n.gk = mode === 'free' ? 0.6 + SINK[model.level] * Math.sqrt(n.built / most) : 1;   // what much is built on sinks to the centre
  }

  if (mode === 'depth') {
    const gap = ROW[model.level];
    const y = (d) => (model.maxDepth / 2 - d) * gap;
    for (const n of model.nodes) n.ty = y(n.depth);
    Object.assign(sim, { pullY: 0.3, gravity: 0.014, groupPad: 40 });   // rows are tall: more room sideways
    guides = Array.from({ length: model.maxDepth + 1 }, (_, d) => ({ text: `L${d}`, y: y(d) }));
  } else if (mode === 'chapter' || mode === 'mastery' || mode === 'milestone') {
    const clusters = [];
    const of = new Map();
    const add = (key, text, extra) => { of.set(key, clusters.length); clusters.push({ key, text, members: [], ...extra }); };
    const milestones = graph.milestones ?? [];
    const next = milestones.find((m) => !m.reached);
    if (mode === 'chapter') graph.chapters.forEach((c, i) => add(c.id, c.name, { hue: i }));
    else if (mode === 'milestone') milestones.forEach((m, i) => add(m.id, milestoneGuide(m, next), { ms: i }));
    else for (const s of ['unseen', 'weak', 'shaky', 'solid']) add(s, STATE[s].label);
    const keyOf = (block) => (mode === 'chapter' ? block.chapter : mode === 'milestone' ? block.milestone
      : (STATE[block.state] ? block.state : 'unseen'));
    for (const n of model.nodes) clusters[of.get(keyOf(n.block))]?.members.push(n);
    // blocks that need each other sit near each other inside a cluster; across two clusters that pull would drag
    // the clusters into one another (propositions only: the springs between the blocks' discs)
    sim.groupLinks = model.groupLinks.filter(([i, j]) => keyOf(model.groups[i].members[0].block) === keyOf(model.groups[j].members[0].block));
    const live = clusters.filter((c) => c.members.length);
    for (const c of live) c.r = clusterRadius(c.members, room, sim);
    if (mode === 'chapter') {
      placeClusters(live, model.links.filter((l) => l.kind === 'needs' || l.kind === 'chain').map((l) => [l.s.block.chapter, l.t.block.chapter]));
    } else {                            // in a row: the four states toward solid, the milestones in their order
      const gap = mode === 'milestone' ? 90 : 60;           // a milestone's name and count need the room
      let x = 0;
      for (const c of live) { c.x = x + c.r; c.y = 0; x += c.r * 2 + gap; }
      for (const c of live) c.x -= (x - gap) / 2;
    }
    for (const c of live) for (const n of c.members) { n.tx = c.x; n.ty = c.y; }
    Object.assign(sim, { pullX: 0.13, pullY: 0.13 });
    linkScale = mode === 'chapter' ? 0.2 : 0.04;            // links still shape a cluster, without tearing it apart
    guides = live.map((c) => ({
      text: mode === 'mastery' ? `${c.text} · ${c.members.length}` : c.text, members: c.members, hue: c.hue,
      ms: c.ms, msId: mode === 'milestone' ? c.key : undefined,
    }));
  }
  return { sim, linkScale, guides };
}
