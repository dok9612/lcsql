/* graph-labels.js: which labels of the node graph are shown, and where. Labels keep one size on screen, so at any
 * zoom this picks the ones that fit: a large dot carries its code inside; otherwise the code sits under the dot,
 * unless it would run into a dot or a label already placed. What matters goes first (the selection, the hovered
 * node, a trace, search matches), then the larger nodes.
 *
 *   placeLabel(n, e, k)       set the transforms of node n's label (and state glyph) for e.where: 'below' | 'up' | 'in'
 *   declutter(ctx)            ctx: {model, view {x, y, k}, els: Map(id -> {g, lab, glyph, where}), guideEls, forced: Set(node),
 *                             chosen (id of the selected node: it shows its name too), matches: Set(block id),
 *                             glyphs (the dots carry a state glyph), fullAt (zoom from which every label may show),
 *                             muted (node) -> bool: stepped back (outside the milestone in focus), unlabelled unless forced}
 *                             A cluster's name that would run into another moves up a line or two (guide.lift, in
 *                             screen px, which graph.js render() keeps) before it is hidden.
 *   placeGuide(guide, lab, k) set the transform of a guide's label from guide.at and guide.lift
 */
const CHAR = 6.6;                                          // width of one label character on screen (10.5px mono)
const LINE = 17;                                           // height of a cluster's name on screen
const f1 = (v) => v.toFixed(1);

export function placeGuide(guide, lab, k) {
  lab.setAttribute('transform', `translate(${f1(guide.at.x)} ${f1(guide.at.y - (guide.lift ?? 0) / k)}) scale(${(1 / k).toFixed(4)})`);
}

export function placeLabel(n, e, k) {
  const y = e.where === 'in' ? (e.glyphed ? n.r * 0.36 : 0) - 7.3 / k : e.where === 'up' ? -n.r - 17 / k : n.r;
  e.lab.setAttribute('transform', `translate(0 ${f1(y)}) scale(${(1 / k).toFixed(4)})`);
  e.glyph.setAttribute('transform', e.where === 'in' && e.glyphed ? `translate(0 ${f1(-n.r * 0.34)}) scale(${f1(n.r * 0.5)})` : `scale(${f1(n.r)})`);
}

export function declutter({ model, view, els, guideEls, forced, chosen, matches, glyphs, fullAt, muted = null }) {
  const { x: vx, y: vy, k } = view;
  const placed = [];
  const hits = (r) => placed.some((p) => r[0] < p[0] + p[2] && r[0] + r[2] > p[0] && r[1] < p[1] + p[3] && r[1] + r[3] > p[1]);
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
  // a stepped-back node is faint: a label may run over it, and the nodes in front are labelled first
  const discs = model.nodes.filter((n) => !muted?.(n)).map((n) => [n.px * k + vx, n.py * k + vy, n.r * k + 1, n]);
  const onDisc = (r, self) => discs.some((d) => d[3] !== self && d[0] + d[2] > r[0] && d[0] - d[2] < r[0] + r[2] && d[1] + d[2] > r[1] && d[1] - d[2] < r[1] + r[3]);
  const back = (n) => (muted?.(n) ? 1 : 0);
  const wanted = [...forced, ...model.nodes.filter((n) => !forced.has(n))
    .sort((a, b) => back(a) - back(b) || matches.has(b.blockId) - matches.has(a.blockId) || b.r - a.r)];

  for (const n of wanted) {
    const e = els.get(n.id);
    const named = n.id === chosen && !n.prop;               // the selected block shows its name under its code
    const text = n.label.length * CHAR;
    const w = Math.max(text, named ? (n.block.short || n.block.name).length * 5.9 : 0) + 8;
    const h = named ? 28 : 14;
    const cx = n.px * k + vx;
    const R = n.r * k;
    const glyphed = glyphs && n.block.state !== 'unseen' && !!e.glyph.getAttribute('d');
    let where = 'below';
    let off = false;
    if (!named && (glyphed ? R >= 23 && text <= R * 1.5 : R >= text / 2 + 5)) {
      where = 'in';
    } else {
      const below = [cx - w / 2, (n.py + n.r) * k + vy + 1, w, h];
      const above = [cx - w / 2, (n.py - n.r) * k + vy - h - 3, w, h];
      const blocked = (r) => hits(r) || onDisc(r, n);
      const must = forced.has(n) || (matches.has(n.blockId) && model.level === 'blocks');
      if (must) where = blocked(below) && !blocked(above) ? 'up' : 'below';     // always shown: on the freer side
      else off = muted?.(n) || (k < fullAt && n.r < model.bigR) ? true : blocked(below);
      if (!off) placed.push(where === 'up' ? above : below);
    }
    e.g.classList.toggle('label-off', off);
    e.g.classList.toggle('label-in', where === 'in');
    if (e.where !== where || e.glyphed !== glyphed) {
      e.where = where;
      e.glyphed = glyphed;
      placeLabel(n, e, k);
    }
  }
}
