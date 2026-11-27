/* tooltip.js: the hover card of the node graph. One element, reused: moving from node to node changes its content
 * and place in the same frame (no flicker). It stays inside the window, can be hovered itself and closes on Escape
 * (WCAG 1.4.13). Shown in the top layer where the Popover API exists.
 *
 *   createTooltip(parent, {id, className}) -> tip       id of the card (default 'graph-tip'), extra classes
 *   tip.show(key, content, anchor)   key: what it describes (the same key keeps the content); content: () => nodes;
 *                                    anchor: {x, y, r} in client pixels, the circle it sits beside; with `below: true`
 *                                    the card hangs under it instead (a control in the top bar)
 *   tip.move(anchor)                 the circle moved
 *   tip.hide({now})                  leave after a short grace (the pointer may be on its way to the card)
 *   tip.refresh()                    build the content again (late data arrived)
 *   blockCard(node, info) / propCard(node, info)   the content for a block and for a proposition
 */
import { el, fill, STATE, stateDot, msTag } from './ui.js';
import { firstSentence } from './graph-model.js';

const GAP = 12;
const EDGE = 8;
const KIND = { axiom: 'Axiom', definition: 'Definition', derived: 'Derived', trap: 'Trap' };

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
  const open = () => (topLayer ? box.matches(':popover-open') : !box.hidden);

  function place() {
    if (!anchor) return;
    const w = box.offsetWidth;
    const h = box.offsetHeight;
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;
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
    if (nextKey !== key || !open()) {
      key = nextKey;
      build = content;
      fill(box, build());
    }
    if (!open()) {
      if (topLayer) box.showPopover(); else box.hidden = false;
    }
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
  document.addEventListener('keydown', (e) => {
    if (e.key !== 'Escape' || !open()) return;
    hide({ now: true });
    e.stopPropagation();                                     // this Escape closed the card; the next one is the page's
  }, true);

  return {
    show, hide,
    move(at) { if (open()) { anchor = at; place(); } },
    refresh() { if (open() && build) { fill(box, build()); place(); } },
    get key() { return open() ? key : null; },
  };
}

/** The milestone line of a card: its mark, its name, and whether it is reached or the next one. */
function milestoneLine(ms) {
  if (!ms) return null;
  return el('div.gtip-ms', msTag(ms.id, ms.index), el('span', ms.name),
    ms.status === 'reached' ? el('span.ms-status', '✓ reached') : ms.status === 'next' ? el('span.ms-status', 'next') : null);
}

/** info: {chapter, hue, needs, unlocks, open, pinned, definition (string | null while loading),
 *         milestone: {id, name, index, status: 'reached' | 'next' | 'later'} | null} */
export function blockCard(node, info) {
  const b = node.block;
  const st = STATE[b.state] ? b.state : 'unseen';
  const seen = st !== 'unseen';
  return [
    el('div.gtip-head', stateDot(st), el('b.mono', b.code), el('span.gtip-name', b.name)),
    el('div.gtip-meta',
      `${seen ? `${STATE[st].label} · p ${Number(b.p).toFixed(2)}` : 'Unseen: no evidence yet'} · level ${b.level}`,
      info.chapter ? [' · ', el('span.gtip-ch', { style: { '--ch-h': info.hue } }, el('i'), info.chapter)] : null),
    milestoneLine(info.milestone),
    el('p.gtip-def', { class: info.definition == null ? 'loading' : null }, info.definition == null ? '' : firstSentence(info.definition)),
    el('div.gtip-foot', `${b.n_problems ? `${b.n_solved}/${b.n_problems} problems solved` : 'no problems yet'} · builds on ${info.needs} · unlocks ${info.unlocks}`),
    info.open ? el('div.gtip-notes', 'Open: everything it needs is solid') : null,
    info.pinned ? el('div.gtip-notes', 'Pinned: double-click to release') : null,
  ];
}

/** info: {pinned, milestone (as for blockCard)} */
export function propCard(node, info) {
  const p = node.prop;
  return [
    el('div.gtip-head', el('b.mono', `${node.block.code} · ${node.label}`),
      el('span.tag', { class: `k-${p.kind}` }, KIND[p.kind] ?? p.kind)),
    el('p.gtip-text', p.text),
    el('div.gtip-foot', `in ${node.block.code} · ${node.block.name}`),
    milestoneLine(info.milestone),
    el('div.gtip-foot', `follows from ${node.in.length} · leads to ${node.out.length}`),
    info.pinned ? el('div.gtip-notes', 'Pinned: double-click to release') : null,
  ];
}
