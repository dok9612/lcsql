/* tooltip.js: the hover card of the node graph. One element, reused: moving from node to node changes its content
 * and place in the same frame (no flicker). It stays inside the window, can be hovered itself and closes on Escape
 * (WCAG 1.4.13). Shown in the top layer where the Popover API exists.
 *
 *   createTooltip(parent, {id, className}) -> tip       id of the card (default 'graph-tip'), extra classes
 *   tip.show(key, content, anchor)   key: what it describes (the same key keeps the content); content: () => nodes;
 *                                    anchor: {x, y, r} in client pixels, the circle it sits beside; with `below: true`
 *                                    the card hangs under it instead (a control in the top bar)
 *   tip.move(anchor)                 the circle moved (no layout is read: the card's size is measured when its content
 *                                    is built, so it can follow a moving node every frame)
 *   tip.hide({now})                  leave after a short grace (the pointer may be on its way to the card)
 *   tip.refresh()                    build the content again (late data arrived)
 *   blockCard(node, info) / propCard(node, info)   the content for a block and for a proposition
 *
 * The card only repeats what is reachable otherwise (the node's name for assistive technology, the side panel), so
 * missing it costs nothing; a link in it (the next problem) closes it when followed.
 */
import { el, fill, STATE, stateDot, msTag } from './ui.js';
import { firstSentence } from './graph-model.js';

const GAP = 12;
const EDGE = 8;
const KIND = { axiom: 'Axiom', definition: 'Definition', derived: 'Derived', trap: 'Trap' };
const KIND_SAYS = {                                        // what a kind of proposition is, in one plain sentence
  axiom: 'An axiom: taken as given, it is not derived from anything here.',
  definition: 'A definition: it fixes what a word means here.',
  derived: 'Derived: it follows from the propositions it points back to.',
  trap: 'A trap: a tempting wrong belief, stated as its correction. The problems that punish it are listed under it in the side panel.',
};
const SOURCE_SAYS = 'A source: nothing comes before it. A place to start.';

export function createTooltip(parent, { id = 'graph-tip', className = '' } = {}) {
  const box = el('div.gtip', { role: 'tooltip', id, class: className });
  const topLayer = typeof box.showPopover === 'function';
  if (topLayer) box.setAttribute('popover', 'manual');
  else box.hidden = true;
  parent.append(box);

  let key = null;
  let build = null;
  let anchor = null;
  let timer = 0;
  let dims = null;                                         // {w, h, vw, vh}: the card's and the window's size
  const open = () => (topLayer ? box.matches(':popover-open') : !box.hidden);
  const measure = () => {
    const doc = document.documentElement;
    dims = { w: box.offsetWidth, h: box.offsetHeight, vw: doc.clientWidth, vh: doc.clientHeight };
  };

  function place() {
    if (!anchor) return;
    if (!dims) measure();
    const { w, h, vw, vh } = dims;
    if (anchor.below) {                                                         // under it, centred, inside the window
      const left = Math.min(Math.max(EDGE, anchor.x - w / 2), vw - w - EDGE);
      const top = Math.min(anchor.y + anchor.r + GAP / 2, vh - h - EDGE);
      box.style.translate = `${Math.round(left)}px ${Math.round(top)}px`;
      return;
    }
    let left = anchor.x + anchor.r + GAP;
    if (left + w > vw - EDGE) left = anchor.x - anchor.r - GAP - w;           // no room on the right: go left
    if (left < EDGE) left = Math.min(Math.max(EDGE, anchor.x - w / 2), vw - w - EDGE);
    let top = anchor.y - Math.min(h / 2, 28);
    if (left < anchor.x + anchor.r && left + w > anchor.x - anchor.r) top = anchor.y + anchor.r + GAP;   // neither side: below
    top = Math.max(EDGE, Math.min(top, vh - h - EDGE));
    box.style.translate = `${Math.round(left)}px ${Math.round(top)}px`;
  }

  function show(nextKey, content, at) {
    clearTimeout(timer);
    anchor = at;
    const fresh = nextKey !== key || !open();
    if (fresh) {
      key = nextKey;
      build = content;
      fill(box, build());
    }
    if (!open()) {
      if (topLayer) box.showPopover(); else box.hidden = false;
    }
    if (fresh || !dims) measure();
    place();
  }

  function hide({ now = false } = {}) {
    clearTimeout(timer);
    const close = () => {
      key = null;
      if (!open()) return;
      if (topLayer) box.hidePopover(); else box.hidden = true;
    };
    if (now) close(); else timer = setTimeout(close, 130);
  }

  box.addEventListener('pointerenter', () => clearTimeout(timer));
  box.addEventListener('pointerleave', () => hide());
  box.addEventListener('click', (e) => { if (e.target.closest('a[href]')) hide({ now: true }); });   // it was followed
  addEventListener('resize', () => { dims = null; });
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !open()) return;
    hide({ now: true });
    e.stopPropagation();                                     // this Escape closed the card; the next one is the page's
  }, true);

  return {
    show, hide,
    move(at) { if (open()) { anchor = at; place(); } },
    refresh() { if (open() && build) { fill(box, build()); measure(); place(); } },
    get key() { return open() ? key : null; },
  };
}

/** The milestone line of a card: its mark, its name, and whether it is reached or the next one. */
function milestoneLine(ms) {
  if (!ms) return null;
  return el('div.gtip-ms', msTag(ms.id, ms.index), el('span', ms.name),
    ms.status === 'reached' ? el('span.ms-status', '✓ reached') : ms.status === 'next' ? el('span.ms-status', 'next') : null);
}

/** A source's line: the star of the map and what it means. */
const sourceLine = (node) => (node.source ? el('div.gtip-src', el('span.gtip-star', { 'aria-hidden': 'true' }, '✦'), SOURCE_SAYS) : null);

/** The next step of the climb: a link to the problem and what solving it shows; or when to come back. */
function nextLine(c) {
  if (c?.next?.slug) {
    const n = c.next;
    const name = n.title ? `${n.num ? `${n.num}. ` : ''}${n.title}` : n.slug;
    return el('div.gtip-next', el('span.gtip-k', 'Next'),
      el('a', { href: `#/p/${encodeURIComponent(n.slug)}`, class: n.title ? null : 'mono' }, name),
      n.why ? el('span.gtip-why', n.why) : null);
  }
  if (c?.wait_until > Date.now() / 1000) {
    const day = new Date(c.wait_until * 1000).toLocaleDateString(undefined, { month: 'short', day: 'numeric' });
    return el('div.gtip-next', el('span.gtip-k', 'Next'), el('span', `Come back on ${day}.`));
  }
  return null;
}

/** info: {chapter, hue, needs, unlocks, open, pinned, definition (string | null while loading),
 *         milestone: {id, name, index, status: 'reached' | 'next' | 'later'} | null,
 *         climb: the /api/climb payload shown (its rung names), or null; node.climb is the block's entry} */
export function blockCard(node, info) {
  const b = node.block;
  const st = STATE[b.state] ? b.state : 'unseen';
  const seen = st !== 'unseen';
  const c = node.climb;
  const rung = (i) => info.climb?.rungs?.[i]?.name ?? `rung ${i}`;
  const climbed = c?.testable ? c.dist[3] + c.dist[4] + c.dist[5] : 0;
  return [
    el('div.gtip-head', stateDot(st), el('b.mono', b.code), el('span.gtip-name', b.name)),
    el('div.gtip-meta',
      `${seen ? `${STATE[st].label} · p ${Number(b.p).toFixed(2)}` : 'Unseen: no evidence yet'} · level ${b.level}`,
      info.chapter ? [' · ', el('span.gtip-ch', { style: { '--ch-h': info.hue } }, el('i'), info.chapter)] : null),
    sourceLine(node),
    milestoneLine(info.milestone),
    el('p.gtip-def', { class: info.definition == null ? 'loading' : null }, info.definition == null ? '' : firstSentence(info.definition)),
    el('div.gtip-foot', `${b.n_problems ? `${b.n_solved}/${b.n_problems} problems solved` : 'no problems yet'} · builds on ${info.needs} · unlocks ${info.unlocks}`),
    c?.testable ? el('div.gtip-climb', el('span.gtip-k', 'Climb'),
      `${climbed} of ${c.testable} propositions at ${rung(3)} or above`,
      (c.floor ?? c.rung) != null ? ` · the lowest at ${rung(c.floor ?? c.rung)}` : '') : null,
    nextLine(c),
    b.done && st !== 'solid' ? el('div.gtip-notes', `Done: its listed problems are solved on your own. Standing: ${STATE[st].label.toLowerCase()}.`) : null,
    info.open ? el('div.gtip-notes', 'Open: everything it needs is done') : null,
    el('div.gtip-do', 'Click to read it and solve its problems'),
    info.pinned ? el('div.gtip-notes', 'Pinned: double-click to release') : null,
  ];
}

/** info: {pinned, milestone (as for blockCard), climb (as for blockCard; node.climb is the proposition's entry)} */
export function propCard(node, info) {
  const p = node.prop;
  const c = node.climb;
  const rung = (i) => info.climb?.rungs?.[i]?.name ?? `rung ${i}`;
  const flag = (id) => info.climb?.flags?.find((f) => f.id === id);
  const st = c && STATE[c.state] ? c.state : null;
  return [
    el('div.gtip-head', el('b.mono', `${node.block.code} · ${node.label}`),
      el('span.tag', { class: `k-${p.kind}` }, KIND[p.kind] ?? p.kind)),
    el('p.gtip-text', p.text),
    KIND_SAYS[p.kind] ? el('div.gtip-kind', KIND_SAYS[p.kind]) : null,
    sourceLine(node),
    el('div.gtip-foot', `in ${node.block.code} · ${node.block.name}`),
    milestoneLine(info.milestone),
    c && !c.top ? el('div.gtip-climb', el('span.gtip-k', 'Climb'), 'No problem turns on it: nothing to solve here.') : null,
    c?.top ? el('div.gtip-climb', el('span.gtip-k', 'Climb'), el('b', rung(c.rung)),
      c.rung < c.top ? ` · its problems go up to ${rung(c.top)}` : ' · as high as its problems go') : null,
    st ? el('div.gtip-meta', stateDot(st), ` ${STATE[st].label}${st === 'unseen' ? '' : ` · p ${Number(c.p).toFixed(2)}`}`) : null,
    ...(c?.flags ?? []).map((id) => el('div.gtip-flag', { class: `fl-${id}` }, el('b', flag(id)?.name ?? id),
      flag(id)?.explain ? `: ${flag(id).explain}` : '')),
    nextLine(c),
    el('div.gtip-foot', `follows from ${node.in.length} · leads to ${node.out.length}`),
    el('div.gtip-foot', p.n_problems
      ? `${p.n_problems} ${p.n_problems === 1 ? 'problem turns' : 'problems turn'} on it · ${p.n_solved} solved`
      : 'No single problem turns on it'),
    info.pinned ? el('div.gtip-notes', 'Pinned: double-click to release') : null,
    el('div.gtip-do', p.n_problems ? 'Click to read it and see its problems' : 'Click to read it'),
  ];
}
