/* graph-model.js: turns the /api/graph and /api/props payloads into what the node graph draws. Pure: no DOM.
 *
 *   blockModel(graph, open) -> model      one node per block, one link per edge
 *   propModel(graph, props, open) -> model   one node per proposition, one link per chain (premise -> conclusion),
 *                                         one group per block that has propositions
 *   model = {level: 'blocks' | 'props', nodes, links, byId: Map, groups: [{id, code, name, members: [node]}],
 *            groupLinks: [[group index, group index]], blockLinks: [{key, s: group index, t: group index, kind}]
 *            (every edge between two blocks that have propositions: drawn from box to box at that level),
 *            maxDepth, bigR (radius of the largest tenth of the nodes), rMin (radius of the smallest possible node)}
 *   node  = {id, blockId, block (the /api/graph block), label, r, depth, built (how many nodes depend on it, through
 *            `needs` or chains, at any distance), gen (a generating idea: a level-0 block, an axiom or a definition),
 *            source (nothing comes before it: a level-0 block that needs nothing, an axiom or a definition: a place to
 *            start), open, g (group index or -1), ms (position of the block's milestone, -1 when the track has none),
 *            prop (the /api/props row, propositions only), in: [link], out: [link],
 *            climb (graph.js: its entry of the /api/climb payload, or null)}
 *   link  = {key, s: node, t: node, kind: 'needs' | 'helps' | 'relates' | 'chain', cross (a chain between two
 *            blocks)}     s is used by t
 */

const BLOCK_R = [6.5, 25];          // node radius: nothing built on it .. the most built on
const PROP_R = [3.8, 9.5];

/** For every id, how many ids can be reached by following `out` (id -> [id]) at any distance. */
function reachCounts(ids, out) {
  const counts = new Map();
  for (const start of ids) {
    const seen = new Set([start]);
    const stack = [start];
    while (stack.length) {
      for (const next of out.get(stack.pop()) ?? []) {
        if (!seen.has(next)) { seen.add(next); stack.push(next); }
      }
    }
    counts.set(start, seen.size - 1);
  }
  return counts;
}

/** Position of each block's milestone in the track's order: block id -> index (-1 when it has none). */
function milestonePos(graph) {
  const pos = new Map((graph.milestones ?? []).map((m, i) => [m.id, i]));
  return (block) => pos.get(block.milestone) ?? -1;
}

function finish(model, [rMin, rMax]) {
  const out = new Map(model.nodes.map((n) => [n.id, []]));
  for (const n of model.nodes) { n.in = []; n.out = []; }
  for (const l of model.links) {
    l.s.out.push(l);
    l.t.in.push(l);
    l.cross = l.kind === 'chain' && l.s.blockId !== l.t.blockId;
    if (l.kind === 'needs' || l.kind === 'chain') out.get(l.s.id).push(l.t.id);
  }
  const built = reachCounts(out.keys(), out);
  const most = Math.max(1, ...built.values());
  for (const n of model.nodes) {
    n.built = built.get(n.id);
    n.r = rMin + (rMax - rMin) * Math.sqrt(n.built / most);
    n.source = n.gen && !n.in.some((l) => l.kind === 'needs' || l.kind === 'chain');
    n.climb = null;
  }
  model.rMin = rMin;
  const radii = model.nodes.map((n) => n.r).sort((p, q) => q - p);
  model.bigR = radii[Math.min(radii.length - 1, Math.floor(radii.length * 0.1))] ?? 0;   // the largest tenth: labelled at any zoom
  model.byId = new Map(model.nodes.map((n) => [n.id, n]));
  model.maxDepth = Math.max(0, ...model.nodes.map((n) => n.depth));
  return model;
}

export function blockModel(graph, open) {
  const msOf = milestonePos(graph);
  const nodes = graph.blocks.map((b) => ({
    id: b.id, blockId: b.id, block: b, label: b.code, depth: b.level, gen: b.level === 0, open: open.has(b.id), g: -1,
    ms: msOf(b),
  }));
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const links = [];
  for (const e of graph.edges) {
    const s = byId.get(e.src);
    const t = byId.get(e.dst);
    if (s && t && s !== t) links.push({ key: `${e.src}>${e.dst}>${e.kind}`, s, t, kind: e.kind });
  }
  return finish({ level: 'blocks', nodes, links, groups: [], groupLinks: [], blockLinks: [] }, BLOCK_R);
}

export function propModel(graph, props, open) {
  const blocks = new Map(graph.blocks.map((b) => [b.id, b]));
  const msOf = milestonePos(graph);
  const groups = [];
  const groupOf = new Map();
  const nodes = [];
  for (const p of props.props) {
    const block = blocks.get(p.block_id);
    if (!block) continue;
    if (!groupOf.has(block.id)) {
      groupOf.set(block.id, groups.length);
      groups.push({ id: block.id, code: block.code, name: block.name, short: block.short, members: [] });
    }
    const node = {
      id: p.id, blockId: block.id, block, prop: p, label: `p${p.id.split('/p').pop()}`, depth: 0,
      gen: p.kind === 'axiom' || p.kind === 'definition', open: open.has(block.id), g: groupOf.get(block.id),
      ms: msOf(block),
    };
    groups[node.g].members.push(node);
    nodes.push(node);
  }
  const byId = new Map(nodes.map((n) => [n.id, n]));
  const links = [];
  const premises = new Map(nodes.map((n) => [n.id, []]));
  for (const c of props.chains) {
    const s = byId.get(c.premise);
    const t = byId.get(c.conclusion);
    if (!s || !t || s === t) continue;
    links.push({ key: `${s.id}>${t.id}>chain`, s, t, kind: 'chain' });
    premises.get(t.id).push(s);
  }
  // depth of a proposition = 1 + its deepest premise (an accepted truth with no premises is 0)
  const state = new Map();
  const depth = (n) => {
    if (state.get(n) === 'done') return n.depth;
    if (state.get(n) === 'open') return 0;                   // a cycle in the chains: cut it here
    state.set(n, 'open');
    n.depth = premises.get(n.id).reduce((d, p) => Math.max(d, depth(p) + 1), 0);
    state.set(n, 'done');
    return n.depth;
  };
  nodes.forEach(depth);
  const groupLinks = graph.edges
    .filter((e) => e.kind === 'needs' && groupOf.has(e.src) && groupOf.has(e.dst))
    .map((e) => [groupOf.get(e.src), groupOf.get(e.dst)]);
  const blockLinks = graph.edges
    .filter((e) => groupOf.has(e.src) && groupOf.has(e.dst) && e.src !== e.dst)
    .map((e) => ({ key: `${e.src}>${e.dst}>${e.kind}`, s: groupOf.get(e.src), t: groupOf.get(e.dst), kind: e.kind }));
  return finish({ level: 'props', nodes, links, groups, groupLinks, blockLinks }, PROP_R);
}

/** The first sentence, or first clause up to a semicolon, of a text (for the hover card). */
export function firstSentence(text) {
  const t = String(text ?? '').trim();
  let end = t.length;
  for (const m of t.matchAll(/(?<!\.|\b(?:e\.g|i\.e|vs|etc))[.!?;](?=\s|$)/g)) {
    if (m.index < 24) continue;                              // too short to be a sentence
    end = m.index + (m[0] === ';' ? 0 : 1);
    break;
  }
  const s = t.slice(0, end);
  return s.length > 200 ? `${s.slice(0, 197).trimEnd()}…` : s;
}
