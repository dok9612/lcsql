/* sim.js: a small force simulation for the node graph. Pure: no DOM, no timers; the caller owns the frame loop.
 *
 *   createSim(nodes, links, opts) -> sim
 *     nodes  [{x, y, r, vx?, vy?, fx?, fy?, tx?, ty?, g?, gk?, q?}]   mutated in place. fx / fy pin a node (it
 *            does not move); tx / ty are where an arrangement wants it (null = no wish on that axis); g is the
 *            index of its group (propositions of one block), or -1; gk scales gravity for this node (heavy nodes
 *            sink to the centre); q is its charge (default 1).
 *     links  [{s, t, len, k}]   s and t are node objects, len the rest length, k the strength (0 = switched off)
 *     opts   see DEFAULTS; opts.groupLinks [[g, g], ...] are weak springs between group discs
 *   sim.tick()          one step: repulsion and collision (one pass over all pairs), springs, gravity to the origin,
 *                       the arrangement's pull, group cohesion and separation, damping, then the positions
 *   sim.alpha           the temperature: every force is scaled by it. It is held while the layout still flows
 *                       and cools once the forces balance (so what comes to rest is the equilibrium, and a later
 *                       nudge moves only what it touches); it follows sim.alphaTarget while that is set.
 *   sim.flow            mean speed per unit of alpha in the last tick; sim.balanced: it is below opts.flow
 *   sim.resting         true once alpha has fallen below alphaMin: stop calling tick()
 *   sim.reheat(a)       raise alpha to at least a (a drag, a new arrangement)
 *   sim.settle(max)     tick until resting (at most `max` ticks): the layout without the animation
 *   sim.balance(max)    tick until the forces balance, without cooling: the rough part of a new layout, unseen
 *   sim.energy()        total kinetic energy (sum of v squared), for tests
 */

const DEFAULTS = {
  charge: 200,            // repulsion: velocity change = charge * alpha * q_i * q_j / distance, along the line between them
  chargeRange: 240,       // pairs further apart than this do not repel
  gravity: 0.05,          // pull toward the origin, per unit of distance
  pad: 5,                 // collision: the gap kept between two circles
  collide: 0.7,           // stiffness of that gap: velocity change per unit of overlap
  damping: 0.58,          // share of the velocity kept per tick (a little weight, no oscillation)
  maxSpeed: 40,           // per tick: a bad start cannot throw nodes across the map
  pullX: 0.12,            // strength of the arrangement's wish, per axis
  pullY: 0.12,
  groupPull: 0,           // cohesion toward the centroid of a node's group
  groupRoom: 8,           // space a node takes in its group's disc, beyond its radius
  groupPad: 22,           // gap kept between two groups' discs
  groupLinks: [],
  groupLinkLen: 40,       // rest gap between the discs of two linked groups
  flow: 0.15,             // balanced: the mean speed, per unit of alpha, is below this (px per tick)
  maxHot: 500,            // ticks after which it cools anyway
  alphaDecay: 0.06,
  alphaMin: 0.004,
};

export function createSim(nodes, links, options = {}) {
  const o = { ...DEFAULTS, ...options };
  const n = nodes.length;
  for (const node of nodes) {
    node.vx ??= 0;
    node.vy ??= 0;
    node.q ??= 1;
    node.deg = 0;
  }
  for (const l of links) { l.s.deg++; l.t.deg++; }
  const groupCount = nodes.reduce((m, node) => Math.max(m, (node.g ?? -1) + 1), 0);
  const groups = Array.from({ length: groupCount }, () => ({ x: 0, y: 0, n: 0, area: 0, r: 0, vx: 0, vy: 0 }));
  for (const node of nodes) if (groups[node.g]) groups[node.g].area += (node.r + o.groupRoom) ** 2;
  for (const g of groups) g.r = Math.sqrt(g.area) * 1.05;   // the disc its members pack into
  const range2 = o.chargeRange * o.chargeRange;

  const sim = { nodes, links, alpha: 1, alphaTarget: 0, options: o, groups, flow: Infinity, age: 0 };

  /* Only pairs closer than `cell` can push each other (the charge fades out at chargeRange, a collision needs the
     circles to touch), so the nodes are put in a grid of that size and each one meets the nodes of its own and the
     eight cells around it: the same forces as every pair against every pair, in a fraction of the time. */
  const AHEAD = [[1, -1], [1, 0], [1, 1], [0, 1]];
  const cell = Math.max(o.chargeRange, 80);
  const grid = new Map();
  function pairs(a) {
    if (n < 240) {                                            // few nodes: the grid costs more than it saves
      for (let i = 0; i < n; i++) for (let j = i + 1; j < n; j++) push(i, j, a);
      return;
    }
    if (grid.size > 4 * n + 64) grid.clear();                 // cells the nodes have long left
    for (const list of grid.values()) list.length = 0;
    for (let i = 0; i < n; i++) {
      const key = Math.floor(nodes[i].x / cell) * 1e6 + Math.floor(nodes[i].y / cell);
      const list = grid.get(key);
      if (list) list.push(i); else grid.set(key, [i]);
    }
    for (const [key, list] of grid) {
      const m = list.length;
      if (!m) continue;
      for (let s = 0; s < m; s++) for (let t = s + 1; t < m; t++) push(list[s], list[t], a);
      const cx = Math.round(key / 1e6);
      const cy = key - cx * 1e6;
      for (const [ox, oy] of AHEAD) {                         // each pair of cells once: the four cells ahead
        const other = grid.get((cx + ox) * 1e6 + cy + oy);
        if (!other?.length) continue;
        for (const i of list) for (const j of other) push(i, j, a);
      }
    }
  }

  function push(i, j, a) {
    if (i > j) { const swap = i; i = j; j = swap; }          // the lower index first, as in a plain double loop
    const p = nodes[i];
    const q = nodes[j];
    let dx = q.x - p.x;
    let dy = q.y - p.y;
    let d2 = dx * dx + dy * dy;
    if (d2 > range2 && d2 > 6400) return;
    if (d2 < 1e-6) {                                         // on top of each other: part them along a fixed diagonal
      dx = ((i * 7 + j * 13) % 11) / 11 - 0.5 || 0.3;
      dy = ((i * 5 + j * 3) % 7) / 7 - 0.5 || -0.3;
      d2 = dx * dx + dy * dy;
    }
    const d = Math.sqrt(d2);
    const reach = p.r + q.r + o.pad;
    let w = 0;
    if (d2 < range2) w = (o.charge * p.q * q.q * (1 - d2 / range2)) / (d2 + 60);   // softened near, fading out at range
    if (d < reach) w += ((reach - d) / d) * o.collide;       // collision is a stiff spring, not a jump: nothing rattles
    w *= a;
    dx *= w;
    dy *= w;
    p.vx -= dx; p.vy -= dy;
    q.vx += dx; q.vy += dy;
  }

  function springs(a) {
    for (const l of links) {
      if (!l.k) continue;
      const { s, t } = l;
      const dx = t.x + t.vx - s.x - s.vx || 0.01;
      const dy = t.y + t.vy - s.y - s.vy || 0.01;
      const d = Math.sqrt(dx * dx + dy * dy);
      const f = ((d - l.len) / d) * a * l.k / Math.min(s.deg, t.deg) ** 0.6;
      const bias = s.deg / (s.deg + t.deg);                  // the busier end moves less
      t.vx -= dx * f * bias; t.vy -= dy * f * bias;
      s.vx += dx * f * (1 - bias); s.vy += dy * f * (1 - bias);
    }
  }

  function separateDiscs(a) {                               // the discs of two groups do not overlap
    for (let i = 0; i < groups.length; i++) {
      const p = groups[i];
      for (let j = i + 1; j < groups.length; j++) {
        const q = groups[j];
        const dx = q.x - p.x || 0.01;
        const dy = q.y - p.y || 0.01;
        const d = Math.sqrt(dx * dx + dy * dy);
        const over = p.r + q.r + o.groupPad - d;
        if (over <= 0) continue;
        const w = (over / d) * 0.25 * a;
        p.vx -= dx * w; p.vy -= dy * w;
        q.vx += dx * w; q.vy += dy * w;
      }
    }
  }

  /* The boxes drawn around the groups (the members' extent plus `pad`, a line for the name above, at least `minW`
     wide for that name) keep `gap` between them. This is a constraint, not a force: after the nodes have moved, two
     boxes that overlap are moved apart by a share (`stiff`) of the overlap, along the axis on which they overlap
     least, the smaller group moving more. A force would have to fight the weight of the whole crowd (and would
     overshoot); a constraint holds without adding speed. A sweep along x meets only the boxes that can overlap. */
  function separateBoxes() {
    const { pad = 8, top = 16, gap = 14, minW = 0, stiff = 0.5 } = o.groupBox;
    for (const g of groups) { g.x0 = Infinity; g.y0 = Infinity; g.x1 = -Infinity; g.y1 = -Infinity; g.n = 0; g.dx = 0; g.dy = 0; }
    for (const node of nodes) {
      const g = groups[node.g];
      if (!g) continue;
      g.n++;
      if (node.x - node.r < g.x0) g.x0 = node.x - node.r;
      if (node.x + node.r > g.x1) g.x1 = node.x + node.r;
      if (node.y - node.r < g.y0) g.y0 = node.y - node.r;
      if (node.y + node.r > g.y1) g.y1 = node.y + node.r;
    }
    const live = [];
    for (const g of groups) {
      if (!g.n) continue;
      const half = Math.max((g.x1 - g.x0) / 2 + pad, minW / 2) + gap / 2;
      const cx = (g.x0 + g.x1) / 2;
      g.x0 = cx - half; g.x1 = cx + half;
      g.y0 -= pad + top + gap / 2; g.y1 += pad + gap / 2;
      live.push(g);
    }
    live.sort((p, q) => p.x0 - q.x0);
    let moved = false;
    for (let i = 0; i < live.length; i++) {
      const p = live[i];
      for (let j = i + 1; j < live.length; j++) {
        const q = live[j];
        if (q.x0 >= p.x1) break;                              // sorted by x0: no later box reaches p
        const oy = Math.min(p.y1, q.y1) - Math.max(p.y0, q.y0);
        if (oy <= 0) continue;
        const ox = Math.min(p.x1, q.x1) - q.x0;
        const share = q.n / (p.n + q.n);                      // of the move, p takes this much
        moved = true;
        if (ox < oy) {
          const s = (p.x0 + p.x1 < q.x0 + q.x1 ? 1 : -1) * ox * stiff;
          p.dx -= s * share; q.dx += s * (1 - share);
        } else {
          const s = (p.y0 + p.y1 < q.y0 + q.y1 ? 1 : -1) * oy * stiff;
          p.dy -= s * share; q.dy += s * (1 - share);
        }
      }
    }
    if (!moved) return;
    for (const node of nodes) {
      const g = groups[node.g];
      if (!g || node.fx != null) continue;
      node.x += g.dx;
      node.y += g.dy;
    }
  }

  function groupForces(a) {
    for (const g of groups) { g.x = 0; g.y = 0; g.n = 0; g.vx = 0; g.vy = 0; }
    for (const node of nodes) {
      const g = groups[node.g];
      if (g) { g.x += node.x; g.y += node.y; g.n++; }
    }
    for (const g of groups) if (g.n) { g.x /= g.n; g.y /= g.n; }
    separateDiscs(a);
    for (const [i, j] of o.groupLinks) {                    // blocks that need each other sit near each other
      const p = groups[i];
      const q = groups[j];
      const dx = q.x - p.x || 0.01;
      const dy = q.y - p.y || 0.01;
      const d = Math.sqrt(dx * dx + dy * dy);
      const w = ((d - (p.r + q.r + o.groupLinkLen)) / d) * 0.04 * a;
      if (w <= 0) continue;
      p.vx += dx * w; p.vy += dy * w;
      q.vx -= dx * w; q.vy -= dy * w;
    }
    for (const node of nodes) {
      const g = groups[node.g];
      if (!g) continue;
      node.vx += (g.x - node.x) * o.groupPull * a + g.vx;
      node.vy += (g.y - node.y) * o.groupPull * a + g.vy;
    }
  }

  sim.tick = ({ cool = true } = {}) => {
    const a = sim.alpha;
    pairs(a);
    springs(a);
    if (groups.length) groupForces(a);
    let speed = 0;
    let free = 0;
    for (const node of nodes) {
      if (node.fx != null) {
        node.x = node.fx; node.y = node.fy; node.vx = 0; node.vy = 0;
        continue;
      }
      const gravity = o.gravity * (node.gk ?? 1);
      node.vx += (node.tx != null ? (node.tx - node.x) * o.pullX : -node.x * gravity) * a;
      node.vy += (node.ty != null ? (node.ty - node.y) * o.pullY : -node.y * gravity) * a;
      node.vx *= o.damping;
      node.vy *= o.damping;
      const v = Math.hypot(node.vx, node.vy);
      if (v > o.maxSpeed) { node.vx *= o.maxSpeed / v; node.vy *= o.maxSpeed / v; }
      node.x += node.vx;
      node.y += node.vy;
      speed += Math.min(v, o.maxSpeed);
      free++;
    }
    if (o.groupBox && groups.length) for (let i = 0; i < (o.groupBox.passes ?? 1); i++) separateBoxes();
    sim.flow = free ? speed / free / a : 0;
    sim.age++;
    if (sim.alphaTarget > 0) sim.alpha += (sim.alphaTarget - sim.alpha) * 0.12;
    else if (cool && sim.balanced) sim.alpha *= 1 - o.alphaDecay;
    if (sim.resting) for (const node of nodes) { node.vx = 0; node.vy = 0; }
  };

  Object.defineProperty(sim, 'resting', { get: () => sim.alpha < o.alphaMin && sim.alphaTarget <= 0 });
  Object.defineProperty(sim, 'balanced', { get: () => sim.flow < o.flow || sim.age > o.maxHot });
  sim.reheat = (a = 0.5) => { sim.alpha = Math.max(sim.alpha, a); sim.age = 0; };
  sim.settle = (max = 1500) => {
    let ticks = 0;
    while (!sim.resting && ticks < max) { sim.tick(); ticks++; }
    return ticks;
  };
  sim.balance = (max = 300) => {
    let ticks = 0;
    do { sim.tick({ cool: false }); ticks++; } while (sim.flow >= o.flow && ticks < max);
    return ticks;
  };
  sim.energy = () => nodes.reduce((sum, node) => sum + node.vx * node.vx + node.vy * node.vy, 0);
  return sim;
}
