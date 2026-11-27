/* layout.js: where every block goes. Pure functions, no DOM.
 *
 * Layered by `level`, level 0 at the bottom, reasoning upward. A level wider than the chosen row capacity wraps
 * into sub-rows. Within a level, blocks are ordered to reduce crossings (barycentre sweeps over `needs` edges,
 * pulled gently toward the other blocks of their chapter), then each row is placed as close to its neighbours'
 * barycentre as the spacing allows (isotonic regression: least squares under "keep the order, keep the gap").
 */

export const BW = 148;        // block width
export const BH = 56;         // block height
const GX = 16;                // gap between blocks in a row
const GSUB = 22;              // gap between sub-rows of one level
const GLEVEL = 58;            // gap between levels (room for the edges)
const PAD = 36;
const GUTTER = 30;            // left margin for the level labels
const STEP = BW + GX;

/** Least squares positions x[i] close to want[i] with x[i+1] - x[i] >= gap, inside [lo, hi]. */
function place(want, gap, lo, hi) {
  const n = want.length;
  if (!n) return [];
  const blocks = [];                                   // pool adjacent violators on y = x - i*gap
  for (let i = 0; i < n; i++) {
    blocks.push({ sum: want[i] - i * gap, n: 1 });
    while (blocks.length > 1) {
      const b = blocks[blocks.length - 1];
      const a = blocks[blocks.length - 2];
      if (a.sum / a.n <= b.sum / b.n) break;
      a.sum += b.sum;
      a.n += b.n;
      blocks.pop();
    }
  }
  const out = [];
  const top = Math.max(lo, hi - (n - 1) * gap);
  for (const b of blocks) {
    const y = Math.min(top, Math.max(lo, b.sum / b.n));
    for (let k = 0; k < b.n; k++) out.push(y + out.length * gap);
  }
  return out;
}

/** The row capacity that lets the whole map fit the viewport at the largest scale: {cap, scale}. */
export function bestCapacity(counts, vw, vh) {
  const widest = Math.max(...counts);
  let best = null;
  for (let cap = Math.min(6, widest); cap <= Math.min(26, widest); cap++) {
    const rows = counts.map((n) => Math.ceil(n / cap));
    const w = PAD * 2 + GUTTER + cap * STEP - GX;
    const h = PAD * 2 + rows.reduce((s, r) => s + r * BH + Math.max(0, r - 1) * GSUB, 0) + (counts.length - 1) * GLEVEL;
    const scale = Math.min(vw / w, vh / h, 1);
    const subRows = rows.reduce((s, r) => s + r, 0);
    if (!best || scale > best.scale + 1e-6 || (Math.abs(scale - best.scale) <= 1e-6 && subRows < best.subRows)) {
      best = { cap, scale, subRows };
    }
  }
  return { cap: best.cap, scale: best.scale };
}

/**
 * computeLayout(blocks, edges, chapters, viewport {w, h}, opts {cap, tries: [[chapterPull, sweeps], ...]}) ->
 *   { pos: Map(id -> {x, y, level, row}), width, height, levels: [{level, y0, y1}], rows: [[id, ...], ...], cap, counts }
 * x, y are the top-left corner of a block in map units (1 unit = 1 CSS px at zoom 1). rows run bottom to top.
 */
export function computeLayout(blocks, edges, chapters, viewport, opts = {}) {
  if (!blocks.length) return { pos: new Map(), width: 400, height: 200, levels: [], rows: [], cap: 1, counts: [] };
  const ids = new Set(blocks.map((b) => b.id));
  const byId = new Map(blocks.map((b) => [b.id, b]));
  const chapterPos = new Map(chapters.map((c, i) => [c.id, c.pos ?? i]));
  const order0 = new Map(blocks.map((b, i) => [b.id, i]));
  const chapterOf = (id) => byId.get(id).chapter;
  const maxLevel = Math.max(0, ...blocks.map((b) => b.level));
  const levels = Array.from({ length: maxLevel + 1 }, () => []);
  for (const b of blocks) levels[b.level].push(b.id);
  for (const members of levels) {
    members.sort((a, b) => (chapterPos.get(chapterOf(a)) ?? 0) - (chapterPos.get(chapterOf(b)) ?? 0) || order0.get(a) - order0.get(b));
  }

  const below = new Map(blocks.map((b) => [b.id, []]));     // needs: what a block stands on
  const above = new Map(blocks.map((b) => [b.id, []]));     // needs: what stands on it
  const softBelow = new Map(blocks.map((b) => [b.id, []])); // helps across levels, used when a block has no needs on that side
  const softAbove = new Map(blocks.map((b) => [b.id, []]));
  const hard = [];                                          // needs edges as [lower id, upper id]
  for (const e of edges) {
    if (!ids.has(e.src) || !ids.has(e.dst) || e.src === e.dst) continue;
    const ls = byId.get(e.src).level;
    const ld = byId.get(e.dst).level;
    if (e.kind === 'needs') {
      below.get(e.dst).push(e.src);
      above.get(e.src).push(e.dst);
      hard.push([e.src, e.dst]);
    } else if (ls !== ld) {
      const [lo, hi] = ls < ld ? [e.src, e.dst] : [e.dst, e.src];
      softBelow.get(hi).push(lo);
      softAbove.get(lo).push(hi);
    }
  }
  const lift = (id) => above.get(id).length + softAbove.get(id).length - below.get(id).length - softBelow.get(id).length;

  const counts = levels.map((l) => l.length);
  const cap = opts.cap ?? bestCapacity(counts, viewport.w, viewport.h).cap;
  const cols = Math.min(cap, Math.max(...counts));
  const innerW = cols * STEP - GX;
  const mean = (list) => list.reduce((s, v) => s + v, 0) / list.length;

  // one attempt: order every level with the given chapter pull and number of sweeps, refine, and score the result
  function attempt(blend, sweeps) {
    const x = new Map();                               // id -> centre x (inner coordinates)
    const levelRows = levels.map(() => []);
    const bary = (id, side) => {
      if (side === 'self') return null;
      const strong = side === 'below' ? below.get(id) : side === 'above' ? above.get(id) : [...below.get(id), ...above.get(id)];
      if (strong.length) return mean(strong.map((n) => x.get(n)));
      const soft = side === 'below' ? softBelow.get(id) : side === 'above' ? softAbove.get(id)
        : [...softBelow.get(id), ...softAbove.get(id)];
      return soft.length ? mean(soft.map((n) => x.get(n))) : null;
    };
    const settleRow = (row, want) => {
      place(row.map((id) => want.get(id) - BW / 2), STEP, 0, innerW - BW).forEach((left, i) => x.set(row[i], left + BW / 2));
    };
    function arrange(level, side, reorder) {
      const members = levels[level];
      if (!members.length) return;
      const own = new Map(members.map((id) => [id, bary(id, side) ?? x.get(id)]));
      if (reorder) {
        const byChapter = new Map();
        for (const id of members) {
          if (!byChapter.has(chapterOf(id))) byChapter.set(chapterOf(id), []);
          byChapter.get(chapterOf(id)).push(own.get(id));
        }
        const key = new Map(members.map((id) => [id, (1 - blend) * own.get(id) + blend * mean(byChapter.get(chapterOf(id)))]));
        const seq = [...members].sort((a, b) => key.get(a) - key.get(b)
          || (chapterPos.get(chapterOf(a)) ?? 0) - (chapterPos.get(chapterOf(b)) ?? 0) || order0.get(a) - order0.get(b));
        const k = Math.ceil(members.length / cap);
        const rows = Array.from({ length: k }, () => []);
        // a wrapped level: neighbours in the order share a column; inside a column, what is used more goes on top
        for (let c = 0; c * k < seq.length; c++) {
          const column = seq.slice(c * k, c * k + k).sort((a, b) => lift(b) - lift(a) || order0.get(a) - order0.get(b));
          column.forEach((id, r) => rows[r].push(id));
        }
        levelRows[level] = rows;
      }
      for (const row of levelRows[level]) settleRow(row, own);
    }

    levels.forEach((members, level) => {                // start: chapter order, evenly spread
      const k = Math.ceil(members.length / cap) || 1;
      const perRow = Math.ceil(members.length / k);
      members.forEach((id, i) => x.set(id, ((Math.floor(i / k) + 0.5) / perRow) * innerW));
      arrange(level, 'self', true);
    });
    for (let sweep = 0; sweep < sweeps; sweep++) {
      for (let l = 1; l <= maxLevel; l++) arrange(l, 'below', true);
      for (let l = maxLevel - 1; l >= 0; l--) arrange(l, 'above', true);
    }

    // rank of a row from the bottom, to compare heights without real y values
    const rank = new Map();
    let r = 0;
    for (let l = 0; l <= maxLevel; l++) {
      for (let i = levelRows[l].length - 1; i >= 0; i--, r++) for (const id of levelRows[l][i]) rank.set(id, r);
    }
    const crosses = (e, f) => {
      if (e[0] === f[0] || e[1] === f[1] || e[0] === f[1] || e[1] === f[0]) return false;
      const ax = x.get(e[0]), ay = rank.get(e[0]), bx = x.get(e[1]), by = rank.get(e[1]);
      const cx = x.get(f[0]), cy = rank.get(f[0]), dx = x.get(f[1]), dy = rank.get(f[1]);
      const o = (px, py, qx, qy, sx, sy) => Math.sign((qx - px) * (sy - py) - (qy - py) * (sx - px));
      return o(ax, ay, bx, by, cx, cy) !== o(ax, ay, bx, by, dx, dy) && o(cx, cy, dx, dy, ax, ay) !== o(cx, cy, dx, dy, bx, by);
    };
    const incident = new Map(blocks.map((b) => [b.id, []]));
    for (const e of hard) { incident.get(e[0]).push(e); incident.get(e[1]).push(e); }
    const cost = (list) => {                            // crossings and sideways length of the given edges
      let c = 0;
      for (const e of list) {
        c += Math.abs(x.get(e[0]) - x.get(e[1])) / STEP * 0.35;
        for (const f of hard) if (f !== e && crosses(e, f)) c += list.includes(f) ? 0.5 : 1;
      }
      return c;
    };
    const together = (row, i) => (i > 0 && chapterOf(row[i - 1]) === chapterOf(row[i]) ? 1 : 0)
      + (i < row.length - 1 && chapterOf(row[i + 1]) === chapterOf(row[i]) ? 1 : 0);

    // refine: swap neighbours in a row while that removes crossings (a chapter kept together is worth a little)
    for (let pass = 0; pass < 10; pass++) {
      let improved = false;
      for (const rows of levelRows) {
        for (const row of rows) {
          for (let i = 0; i + 1 < row.length; i++) {
            const a = row[i];
            const b = row[i + 1];
            const touched = [...new Set([...incident.get(a), ...incident.get(b)])];
            if (!touched.length) continue;
            const before = cost(touched) - 0.6 * (together(row, i) + together(row, i + 1));
            const xa = x.get(a);
            const xb = x.get(b);
            x.set(a, xb); x.set(b, xa); row[i] = b; row[i + 1] = a;
            const after = cost(touched) - 0.6 * (together(row, i) + together(row, i + 1));
            if (after < before - 1e-9) improved = true;
            else { x.set(a, xa); x.set(b, xb); row[i] = a; row[i + 1] = b; }
          }
        }
      }
      if (!improved) break;
    }
    for (let pass = 0; pass < 2; pass++) {              // settle positions with both sides in view, order kept
      for (let l = 0; l <= maxLevel; l++) arrange(l, 'both', false);
    }
    let adjacent = 0;
    for (const rows of levelRows) for (const row of rows) for (let i = 1; i < row.length; i++) adjacent += chapterOf(row[i]) === chapterOf(row[i - 1]) ? 1 : 0;
    return { x, levelRows, score: cost(hard) - 0.6 * adjacent };
  }

  let best = null;
  const tries = opts.tries ?? [[0.25, 4], [0.25, 12], [0.4, 6], [0.4, 12], [0.15, 8], [0.55, 8]];
  for (const [blend, sweeps] of tries) {
    const t = attempt(blend, sweeps);
    if (!best || t.score < best.score - 1e-9) best = t;
  }
  const { x, levelRows } = best;

  // vertical: top level first
  const pos = new Map();
  const bands = [];
  const rows = [];
  let y = PAD;
  for (let level = maxLevel; level >= 0; level--) {
    const y0 = y;
    for (const row of levelRows[level]) {
      for (const id of row) pos.set(id, { x: PAD + GUTTER + x.get(id) - BW / 2, y, level, row: 0 });
      rows.push(row);
      y += BH + GSUB;
    }
    y -= GSUB;
    bands.push({ level, y0: y0 - GLEVEL / 2, y1: y + GLEVEL / 2 });
    y += GLEVEL;
  }
  const height = y - GLEVEL + PAD;
  rows.reverse();                                      // bottom to top
  rows.forEach((row, i) => row.forEach((id) => { pos.get(id).row = i; }));
  return { pos, width: PAD * 2 + GUTTER + innerW, height, levels: bands, rows, score: best.score, cap, counts };
}

/**
 * edgePaths(edges, pos) -> Map(edge key 'src>dst>kind' -> {d, src, dst, kind})
 * A path leaves the side of `src` that faces `dst` and arrives at the facing side of `dst` (so: top edge of the
 * lower block to the bottom edge of the upper one). Ends are spread along the block edge, ordered by where the
 * other end is, so lines fan out instead of piling on the centre.
 */
export function edgePaths(edges, pos) {
  const ends = new Map();                              // 'id|side' -> [{edge, other x, role}]
  const items = [];
  for (const e of edges) {
    const a = pos.get(e.src);
    const b = pos.get(e.dst);
    if (!a || !b || e.src === e.dst) continue;
    let sideA;
    let sideB;
    if (b.y + BH <= a.y) { sideA = 'top'; sideB = 'bottom'; }          // dst above src: the usual case
    else if (a.y + BH <= b.y) { sideA = 'bottom'; sideB = 'top'; }     // a helper drawn above what it helps
    else { sideA = 'top'; sideB = 'top'; }                             // same row: an arc over the gap
    const item = { e, a, b, sideA, sideB };
    items.push(item);
    for (const [id, side, other, role] of [[e.src, sideA, b, 'src'], [e.dst, sideB, a, 'dst']]) {
      const key = `${id}|${side}`;
      if (!ends.has(key)) ends.set(key, []);
      ends.get(key).push({ item, role, ox: other.x });
    }
  }
  for (const list of ends.values()) {
    list.sort((p, q) => p.ox - q.ox);
    list.forEach((end, i) => {
      end.item[end.role === 'src' ? 'ta' : 'tb'] = 0.14 + 0.72 * ((i + 0.5) / list.length);
    });
  }
  const r = (v) => Math.round(v * 10) / 10;
  const out = new Map();
  for (const { e, a, b, sideA, sideB, ta, tb } of items) {
    const x1 = a.x + BW * ta;
    const x2 = b.x + BW * tb;
    const y1 = sideA === 'top' ? a.y : a.y + BH;
    const y2 = sideB === 'top' ? b.y - 2 : b.y + BH + 2;               // stop short: room for the arrowhead
    let d;
    if (sideA === sideB) {
      const lift = Math.min(GSUB - 6, 10 + Math.abs(x2 - x1) * 0.05);
      d = `M${r(x1)} ${r(y1)}C${r(x1)} ${r(y1 - lift * 1.6)} ${r(x2)} ${r(y2 - lift * 1.6)} ${r(x2)} ${r(y2)}`;
    } else {
      const dir = sideA === 'top' ? -1 : 1;
      const c = Math.max(22, Math.abs(y2 - y1) * 0.45);
      d = `M${r(x1)} ${r(y1)}C${r(x1)} ${r(y1 + dir * c)} ${r(x2)} ${r(y2 - dir * c)} ${r(x2)} ${r(y2)}`;
    }
    out.set(`${e.src}>${e.dst}>${e.kind}`, { d, src: e.src, dst: e.dst, kind: e.kind });
  }
  return out;
}
