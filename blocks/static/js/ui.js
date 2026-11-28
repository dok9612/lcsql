/* ui.js: small DOM helpers shared by the map page and the workspace. Owner: frontend.
 *
 *   el(tag, attrs, ...children) -> Element
 *       tag       'div', or with classes / an id: 'button.btn.primary', 'ul#list.problems'
 *       attrs     optional plain object. class | className (string or array), dataset {k: v}, style (string or
 *                 object; '--custom' keys work), text (textContent), on<event> functions (onclick, oninput, ...),
 *                 anything else is set as an attribute (true -> present, false / null / undefined -> left out).
 *       children  nodes, strings, numbers, arrays of those; null / false are skipped. Strings become text nodes:
 *                 nothing is ever parsed as HTML.
 *   svg(tag, attrs, ...children) -> SVGElement        the same, in the SVG namespace
 *   fill(node, ...children) -> node                    replace a node's children (same child rules as el)
 *   toast(message, {action, onAction, kind, timeout}) -> {close()}
 *       A notification at the bottom left. It leaves by itself after `timeout` ms (default 6000, or 9000 when it
 *       has an `action`, a button label whose click calls onAction; 0 keeps it until it is closed), and waits while
 *       the pointer or the keyboard focus is on it. The same notice again replaces the one on screen instead of
 *       stacking under it. What a notice says must also be findable without it (a failure's trace is in the
 *       workspace's results and in the map's open traces). kind: 'info' | 'error'.
 *   STATE     {unseen|weak|shaky|solid: {label, glyph, cssVar}}   the mastery states: text label, the glyph that
 *             goes with the colour, and the name of the CSS custom property holding the colour.
 *   stateDot(state) -> Element    the round state mark (also takes a problem status: accepted | failed | unseen)
 *   ago(ts) -> string             '3 h ago' from Unix seconds
 *   announce(text)                say something to screen readers without showing it
 *
 *   milestoneInfo(graph) -> {list, has, pos, byId, next, status(id)}   where the learner stands on the track's
 *             milestones (the /api/graph `milestones`, in order; a track without has an empty list)
 *   milestoneColour(i) -> 'var(--ms-N)'   the colour of the milestone at position i (app.css --ms-1 .. --ms-4)
 *   msTag(id, i) -> Element       a milestone mark: a swatch of its colour and its id as text (never colour alone)
 *   msBar(m) -> Element           a milestone's blocks as a thin stacked bar: solid, shaky, weak, then unseen
 */

export const STATE = {
  unseen: { label: 'Unseen', glyph: '○', cssVar: '--st-unseen' },
  weak: { label: 'Weak', glyph: '✕', cssVar: '--st-weak' },
  shaky: { label: 'Shaky', glyph: '◐', cssVar: '--st-shaky' },
  solid: { label: 'Solid', glyph: '✓', cssVar: '--st-solid' },
};

const SVG_NS = 'http://www.w3.org/2000/svg';

function build(node, attrs, children) {
  if (attrs != null && (typeof attrs !== 'object' || attrs instanceof Node || Array.isArray(attrs))) {
    children = [attrs, ...children];
    attrs = null;
  }
  for (const [k, v] of Object.entries(attrs ?? {})) {
    if (v == null || v === false) continue;
    if (k === 'class' || k === 'className') {
      const names = (Array.isArray(v) ? v : String(v).split(/\s+/)).filter(Boolean);
      if (names.length) node.classList.add(...names);
    } else if (k === 'dataset') {
      for (const [dk, dv] of Object.entries(v)) if (dv != null) node.dataset[dk] = dv;
    } else if (k === 'style') {
      if (typeof v === 'string') node.style.cssText = v;
      else for (const [sk, sv] of Object.entries(v)) if (sv != null) node.style.setProperty(sk, String(sv));
    } else if (k === 'text') {
      node.textContent = v;
    } else if (k.startsWith('on') && typeof v === 'function') {
      node.addEventListener(k.slice(2).toLowerCase(), v);
    } else {
      node.setAttribute(k, v === true ? '' : String(v));
    }
  }
  const add = (c) => {
    if (c == null || c === false || c === true) return;
    if (Array.isArray(c)) c.forEach(add);
    else node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  };
  children.forEach(add);
  return node;
}

function create(ns, spec) {
  const [tag, ...rest] = String(spec).split(/(?=[.#])/);
  const node = ns ? document.createElementNS(ns, tag || 'g') : document.createElement(tag || 'div');
  for (const part of rest) {
    if (part[0] === '#') node.id = part.slice(1);
    else node.classList.add(part.slice(1));
  }
  return node;
}

export function el(tag, attrs, ...children) {
  return build(create(null, tag), attrs, children);
}

export function svg(tag, attrs, ...children) {
  return build(create(SVG_NS, tag), attrs, children);
}

export function fill(node, ...children) {
  node.replaceChildren();
  return build(node, null, children);
}

export function stateDot(state, title) {
  const glyph = { accepted: '✓', failed: '✕' }[state] ?? STATE[state]?.glyph ?? '';
  const label = title ?? { accepted: 'Accepted', failed: 'Failed' }[state] ?? STATE[state]?.label ?? state;
  return el('span.state-dot', { dataset: { state }, title: label, role: 'img', 'aria-label': label },
    state === 'unseen' ? '' : glyph);
}

/* ── milestones ── */

/**
 * The track's milestones and where the learner stands: {list, has, pos: Map(id -> index), byId: Map(id -> milestone),
 * next: the first milestone not reached (null when every one is, or the track has none), status(id): 'reached' |
 * 'next' | 'later' | '' (unknown id)}. `reached` in the payload is cumulative: this one and every earlier one solid.
 */
export function milestoneInfo(graph) {
  const list = graph?.milestones ?? [];
  const byId = new Map(list.map((m) => [m.id, m]));
  const next = list.find((m) => !m.reached) ?? null;
  return {
    list, byId, next,
    has: list.length > 0,
    pos: new Map(list.map((m, i) => [m.id, i])),
    status: (id) => { const m = byId.get(id); return !m ? '' : m.reached ? 'reached' : m === next ? 'next' : 'later'; },
  };
}

export const milestoneColour = (i) => `var(--ms-${(Math.max(0, i ?? 0) % 4) + 1})`;

export function msTag(id, index) {
  return el('span.ms-tag', { style: { '--ms-c': milestoneColour(index) } }, el('i', { 'aria-hidden': 'true' }), id);
}

export function msBar(m) {
  const total = Math.max(1, m.blocks);
  return el('span.ms-bar', { 'aria-hidden': 'true' },
    ['solid', 'shaky', 'weak'].filter((s) => m[s]).map((s) => el('i', { dataset: { state: s }, style: { width: `${(100 * m[s]) / total}%` } })));
}

export function ago(ts) {
  if (!ts) return '';
  const s = Math.max(0, Date.now() / 1000 - ts);
  if (s < 90) return 'just now';
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400 * 1.5) return `${Math.round(s / 3600)} h ago`;
  if (s < 86400 * 60) return `${Math.round(s / 86400)} d ago`;
  return new Date(ts * 1000).toLocaleDateString(undefined, { year: 'numeric', month: 'short', day: 'numeric' });
}

/* ── announcements and toasts ── */

function liveRegion() {
  let live = document.getElementById('live');
  if (!live) {
    live = el('div#live.sr-only', { 'aria-live': 'polite' });
    document.body.append(el('p.sr-only', 'Announcements'), live);
  }
  return live;
}

export function announce(text) {
  if (typeof document.ariaNotify === 'function') {
    document.ariaNotify(text);
    return;
  }
  const live = liveRegion();
  live.textContent = '';
  requestAnimationFrame(() => { live.textContent = text; });
}

function toastRegion() {
  let region = document.getElementById('toasts');
  if (!region) {
    region = el('div#toasts.toasts', { role: 'region', 'aria-label': 'Notifications' });
    region.setAttribute('popover', 'manual');           // top layer, no light dismiss: toasts stay until closed
    document.body.append(region);
  }
  return region;
}

function showRegion(region, on) {
  region.classList.toggle('open', on);
  try {
    if (on && !region.matches(':popover-open')) region.showPopover();
    if (!on && region.matches(':popover-open')) region.hidePopover();
  } catch { /* no Popover API: the .open class shows it */ }
}

export function toast(message, { action, onAction, kind = 'info', timeout } = {}) {
  const region = toastRegion();
  const prior = document.activeElement;
  const life = timeout ?? (action ? 9000 : 6000);         // something to press gets a little longer
  const key = `${kind}|${String(message)}|${action ?? ''}`;
  for (const old of [...region.children]) if (old.dataset.key === key) old.remove();   // said again: once on screen
  let timer = 0;
  const node = el('div.toast', { class: kind === 'error' ? 'error' : null, dataset: { key } },
    el('span.msg', message),
    action ? el('button.btn.small', { type: 'button', onclick: () => { close(); onAction?.(); } }, action) : null,
    el('button.x', { type: 'button', 'aria-label': 'Close notification', onclick: () => close(true) }, '×'));

  function close(byUser = false) {
    clearTimeout(timer);
    if (!node.isConnected) return;
    const hadFocus = node.contains(document.activeElement);
    const next = node.nextElementSibling ?? node.previousElementSibling;
    const remove = () => {
      node.remove();
      if (!region.children.length) showRegion(region, false);
    };
    node.classList.add('leaving');
    if (node.getAnimations().length) node.addEventListener('transitionend', remove, { once: true });
    else remove();
    setTimeout(remove, 400);
    if (byUser && hadFocus) (next?.querySelector('button') ?? (prior?.isConnected ? prior : null))?.focus();
  }

  const arm = () => {
    clearTimeout(timer);
    if (life > 0) {
      timer = setTimeout(() => (node.matches(':hover') || node.contains(document.activeElement) ? arm() : close()), life);
    }
  };
  region.append(node);
  showRegion(region, true);
  announce(action ? `${message}. Actions available` : String(message));
  arm();
  return { close };
}
