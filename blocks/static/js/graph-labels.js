/* graph-labels.js: which labels of the node graph are shown, and where. Labels keep one size on screen, so at any
 * zoom this picks the ones that fit: a large dot carries its code inside; otherwise the code sits under the dot,
 * unless it would run into a dot or a label already placed. What matters goes first (the selection, the hovered
 * node, a trace, search matches), then the larger nodes.
 *
 *   placeLabel(n, e, k)       set the transforms of node n's label (and state glyph) for e.where: 'below' | 'up' |
 *                             'right' | 'left' | 'in', e.named (its name on a second line), e.below (what is drawn
 *                             around the dot beyond its radius, in world units: a label outside the dot clears it)
 *   declutter(ctx)            ctx: {model, view {x, y, k}, size {w, h} (of the surface), els: Map(id -> {g, lab, glyph,
 *                             where, below}), guideEls, forced: Set(node) (labelled first), keep: Set(node) (labelled
 *                             next: these and the forced ones always carry their code, a block's also its short name
 *                             when there is room; a label that would collide moves under, over, right or left of its
 *                             node, and stays under it when there is no room anywhere), chosen (id of the selected
 *                             node: it shows its name too), matches: Set(block id), glyphs (node) -> bool (its dot
 *                             carries a state glyph),
 *                             below (node) -> world units drawn around its dot (rings), fullAt (zoom from which every
 *                             label may show), muted (node) -> bool: stepped back (outside the milestone in focus),
 *                             unlabelled unless forced}
 *                             A cluster's name that would run into another moves up a line or two (guide.lift, in
 *                             screen px, which graph.js render() keeps) before it is hidden. A node outside the view
 *                             is not labelled (nothing to see, nothing to measure), unless forced.
 *   placeGuide(guide, lab, k) set the transform of a guide's label from guide.at and guide.lift
 */
const CHAR = 6.6;                                          // width of one label character on screen (10.5px mono)
const LINE = 17;                                           // height of a cluster's name on screen
const f1 = (v) => v.toFixed(1);

export function placeGuide(guide, lab, k) {
  lab.setAttribute('transform', `translate(${f1(guide.at.x)} ${f1(guide.at.y - (guide.lift ?? 0) / k)}) scale(${(1 / k).toFixed(4)})`);
}

export function placeLabel(n, e, k) {
  const r = n.r + (e.below ?? 0);
  const lines = e.named ? 2 : 1;                            // a code, or a code and a name under it
  const [x, y] = e.where === 'in' ? [0, (e.glyphed ? n.r * 0.36 : 0) - 7.3 / k]
    : e.where === 'up' ? [0, -r - (3 + 14 * lines) / k]
      : e.where === 'right' ? [r + 3 / k, -7 * lines / k]
        : e.where === 'left' ? [-r - 3 / k, -7 * lines / k] : [0, r];
  e.lab.setAttribute('transform', `translate(${f1(x)} ${f1(y)}) scale(${(1 / k).toFixed(4)})`);
  e.glyph.setAttribute('transform', e.where === 'in' && e.glyphed ? `translate(0 ${f1(-n.r * 0.34)}) scale(${f1(n.r * 0.5)})` : `scale(${f1(n.r)})`);
}

/** The label of a block's box (proposition level): its code and state, and its name when it fits in the box and
 *  `nameAt` allows it; above the box, or just inside its top when that is taken ('in'). Sets h.where and the
 *  box's classes `named` and `lab-off`. Returns the rectangle it took on screen, or null. */
function placeBox({ h, tier }, { k, vx, vy, blocked, nameAt }) {
  const { cx, cy, hw, hh } = h.rect;
  const g = h.group;
  const sx = cx * k + vx;
  const top = (cy - hh) * k + vy;
  const code = (g.code.length + 2) * 6.8 + 8;
  const both = code + (g.short || g.name).length * 6.2 + 6;
  const fits = tier === 1 || (both <= hw * 2 * k + 4 && (k >= nameAt || tier < 3));
  const spots = [];
  for (const where of tier < 3 ? ['above', 'in'] : ['above']) {
    const y = where === 'above' ? top - 17 : top + 3;
    if (fits) spots.push([where, true, [sx - both / 2, y, both, 15]]);
    spots.push([where, false, [sx - code / 2, y, code, 15]]);
  }
  let pick = spots.find(([, , r]) => !blocked(r)) ?? null;
  if (!pick && tier === 1) pick = spots[0];                 // the selected, pointed or hovered box: always named
  h.g.classList.toggle('lab-off', !pick);
  h.g.classList.toggle('named', !!pick?.[1]);
  if (pick) h.where = pick[0];
  return pick?.[2] ?? null;
}

export function declutter({
  model, view, size, els, guideEls, boxes = [], forced, keep = new Set(), chosen, matches, glyphs, below = null, fullAt,
  muted = null, nameAt = 0.85,
}) {
  const { x: vx, y: vy, k } = view;
  const { w: W = Infinity, h: H = Infinity } = size ?? {};
  const placed = [];
  const hits = (r) => placed.some((p) => r[0] < p[0] + p[2] && r[0] + r[2] > p[0] && r[1] < p[1] + p[3] && r[1] + r[3] > p[1]);
  // the boxes' labels (proposition level): the ones that matter first (tier 1: always; tier 2: where there is room,
  // above the box or inside its top), the cluster names next, then every other box where its label does not collide
  const ctx = { k, vx, vy, blocked: hits, nameAt };
  const boxIn = (b) => { const { cx, cy, hw, hh } = b.h.rect; const x = cx * k + vx; const y = (cy - hh) * k + vy; return x + hw * k > -40 && x - hw * k < W + 40 && y > -40 && y < H + 40; };
  const ranked = boxes.filter((b) => b.h.rect).sort((a, b) => a.tier - b.tier || a.muted - b.muted || b.size - a.size);
  const late = [];
  for (const b of ranked) {
    if (b.tier === 3 || !boxIn(b)) { late.push(b); continue; }
    if (b.tier === 2) { late.push(b); continue; }          // after the cluster names
    const r = placeBox(b, ctx);
    if (r) placed.push(r);
  }
  for (const { guide, g, lab } of [...guideEls].sort((a, b) => (b.guide.members?.length ?? 0) - (a.guide.members?.length ?? 0))) {
    if (!guide.at) continue;                                // cluster names: the largest clusters first
    const w = guide.text.length * 6.3 + 10;
    const rect = [guide.at.x * k + vx - (guide.y != null ? w : w / 2), guide.at.y * k + vy - 13, w, LINE];
    let lift = 0;
    if (guide.y == null) while (lift <= 2 * LINE && hits([rect[0], rect[1] - lift, w, LINE])) lift += LINE;
    const off = lift > 2 * LINE;
    g.classList.toggle('off', off);
    if (!off) placed.push([rect[0], rect[1] - lift, w, LINE]);
    if (!off && (guide.lift ?? 0) !== lift) { guide.lift = lift; placeGuide(guide, lab, k); }
  }
  for (const b of late) {                                   // tier 2, then the rest: only where there is room
    if (!boxIn(b)) { b.h.g.classList.add('lab-off'); continue; }
    const r = placeBox(b, ctx);
    if (r) placed.push(r);
  }
  // a stepped-back node is faint: a label may run over it, and the nodes in front are labelled first
  const M = 60;                                             // a label of a node just outside the view may reach in
  const seen = (n) => { const x = n.px * k + vx; const y = n.py * k + vy; return x > -M && x < W + M && y > -M && y < H + M; };
  const discs = model.nodes.filter((n) => !muted?.(n) && seen(n)).map((n) => [n.px * k + vx, n.py * k + vy, n.r * k + 1, n]);
  const onDisc = (r, self) => discs.some((d) => d[3] !== self && d[0] + d[2] > r[0] && d[0] - d[2] < r[0] + r[2] && d[1] + d[2] > r[1] && d[1] - d[2] < r[1] + r[3]);
  const back = (n) => (muted?.(n) ? 1 : 0);
  const first = [...forced];
  const rest = [];
  for (const n of model.nodes) {
    if (forced.has(n)) continue;
    if (!seen(n)) els.get(n.id).g.classList.add('label-off');    // outside the view: placed when it comes in
    else if (keep.has(n)) first.push(n);
    else rest.push(n);
  }
  rest.sort((a, b) => back(a) - back(b) || matches.has(b.blockId) - matches.has(a.blockId) || b.r - a.r);

  for (const n of [...first, ...rest]) {
    const e = els.get(n.id);
    const ring = below?.(n) ?? 0;
    const glyphed = !!glyphs?.(n) && !!e.glyph.getAttribute('d');
    const must = forced.has(n) || keep.has(n) || (matches.has(n.blockId) && model.level === 'blocks');
    const chose = n.id === chosen && !n.prop;               // the selected block always shows its name
    const nameable = !n.prop && (chose || forced.has(n) || keep.has(n));
    const text = n.label.length * CHAR;
    const nameW = nameable ? (n.block.short || n.block.name).length * 5.9 : 0;
    const cx = n.px * k + vx;
    const cy = n.py * k + vy;
    const R = n.r * k;
    const out = (n.r + ring) * k;                           // the rings around the dot, on screen
    const spots = (named) => {                              // where a label can go: under, over, beside
      const w = Math.max(text, named ? nameW : 0) + 8;
      const h = named ? 28 : 14;
      return [['below', [cx - w / 2, cy + out + 1, w, h]], ['up', [cx - w / 2, cy - out - h - 3, w, h]],
        ['right', [cx + out + 3, cy - h / 2, w, h]], ['left', [cx - out - 3 - w, cy - h / 2, w, h]]];
    };
    const blocked = (r) => hits(r) || onDisc(r, n);
    let where = 'below';
    let named = false;
    let off = false;
    if (!chose && (glyphed ? R >= 23 && text <= R * 1.5 : R >= text / 2 + 5)) {
      where = 'in';
    } else if (must) {                                      // always shown: moved where there is room, never dropped
      let pick = null;
      for (const withName of nameable ? [true, false] : [false]) {
        pick = spots(withName).find(([, r]) => !blocked(r));
        if (pick) { named = withName; break; }
      }
      if (!pick) { named = chose; pick = spots(named)[0]; }   // no room anywhere: under it all the same
      if (chose) named = true;
      [where] = pick;
      placed.push(pick[1]);
    } else {
      const [[, rect]] = spots(false);
      off = muted?.(n) || (k < fullAt && n.r < model.bigR) ? true : blocked(rect);
      if (!off) placed.push(rect);
    }
    e.g.classList.toggle('label-off', off);
    e.g.classList.toggle('label-in', where === 'in');
    e.g.classList.toggle('named', named);
    e.g.classList.toggle('lab-right', where === 'right');
    e.g.classList.toggle('lab-left', where === 'left');
    if (e.where !== where || e.glyphed !== glyphed || (e.below ?? 0) !== ring || !!e.named !== named) {
      e.where = where;
      e.glyphed = glyphed;
      e.below = ring;
      e.named = named;
      placeLabel(n, e, k);
    }
  }
}
