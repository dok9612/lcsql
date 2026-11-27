/* viewport.js: pan and zoom for the node graph, and the pointer gestures on it. No knowledge of what is drawn.
 *
 *   createViewport(el, hooks) -> vp
 *     hooks.pick(event) -> item | null       what is under the pointer (a node); null is the background
 *     hooks.onView(view, {user})             the view changed: apply it ({x, y, k}: screen = world * k + (x, y))
 *     hooks.onDragStart(item, world) / onDrag(item, world) / onDragEnd(item)      an item is being dragged
 *     hooks.onClick(item | null, event) / onDblClick(item, event)
 *   vp.view                 the current {x, y, k}
 *   vp.set(view, {glide, user})     glide animates the change (not under prefers-reduced-motion)
 *   vp.zoomAt(factor, sx, sy, opts) zoom around a point of the element (default: its centre)
 *   vp.size() -> {w, h};  vp.dragging -> bool (a drag or a pan is under way)
 *
 * Drag the background to pan; wheel, pinch (two pointers, ctrl + wheel, Safari gesture events) to zoom.
 */

export const reducedMotion = () => matchMedia('(prefers-reduced-motion: reduce)').matches;

export function createViewport(el, hooks, { minK = 0.12, maxK = 4 } = {}) {
  let view = { x: 0, y: 0, k: 1 };
  let glide = 0;
  const clamp = (k) => Math.min(maxK, Math.max(minK, k));
  const size = () => ({ w: el.clientWidth || 800, h: el.clientHeight || 600 });
  const local = (e) => {
    const r = el.getBoundingClientRect();
    return { x: e.clientX - r.left, y: e.clientY - r.top };
  };
  const toWorld = (clientX, clientY) => {
    const p = local({ clientX, clientY });
    return { x: (p.x - view.x) / view.k, y: (p.y - view.y) / view.k };
  };

  function apply(next, user) {
    view = { x: next.x, y: next.y, k: clamp(next.k) };
    hooks.onView?.(view, { user });
  }

  function set(next, { glide: smooth = false, user = false } = {}) {
    cancelAnimationFrame(glide);
    if (!smooth || reducedMotion()) { apply(next, user); return; }
    const from = view;
    const to = { ...next, k: clamp(next.k) };
    const t0 = performance.now();
    const step = (t) => {
      const u = Math.min(1, (t - t0) / 280);
      const e = 1 - (1 - u) ** 3;
      // interpolate the zoom geometrically, and the point at the centre of the screen linearly, so nothing swings
      const k = from.k * (to.k / from.k) ** e;
      const { w, h } = size();
      const cx = ((w / 2 - from.x) / from.k) * (1 - e) + ((w / 2 - to.x) / to.k) * e;
      const cy = ((h / 2 - from.y) / from.k) * (1 - e) + ((h / 2 - to.y) / to.k) * e;
      apply(u < 1 ? { k, x: w / 2 - cx * k, y: h / 2 - cy * k } : to, user);
      if (u < 1) glide = requestAnimationFrame(step);
    };
    glide = requestAnimationFrame(step);
  }

  function zoomAt(factor, sx, sy, opts = {}) {
    const { w, h } = size();
    const px = sx ?? w / 2;
    const py = sy ?? h / 2;
    const k = clamp(view.k * factor);
    const f = k / view.k;
    set({ k, x: px - (px - view.x) * f, y: py - (py - view.y) * f }, { user: true, ...opts });
  }

  /* ── pointers ── */

  const pointers = new Map();
  let drag = null;
  let pinch = null;
  let swallowClick = false;

  el.addEventListener('pointerdown', (e) => {
    if (e.pointerType === 'mouse' && e.button !== 0) return;
    pointers.set(e.pointerId, local(e));
    if (pointers.size === 1) {
      drag = { id: e.pointerId, sx: e.clientX, sy: e.clientY, vx: view.x, vy: view.y, item: hooks.pick(e), moved: false };
    } else if (pointers.size === 2) {
      if (drag?.moved && drag.item != null) hooks.onDragEnd?.(drag.item);
      const [a, b] = [...pointers.values()];
      pinch = { d: Math.hypot(a.x - b.x, a.y - b.y) || 1, k: view.k, mx: (a.x + b.x) / 2, my: (a.y + b.y) / 2, vx: view.x, vy: view.y };
      drag = null;
    }
  });
  el.addEventListener('pointermove', (e) => {
    if (!pointers.has(e.pointerId)) return;
    pointers.set(e.pointerId, local(e));
    if (pinch && pointers.size >= 2) {
      const [a, b] = [...pointers.values()];
      const k = clamp(pinch.k * ((Math.hypot(a.x - b.x, a.y - b.y) || 1) / pinch.d));
      const f = k / pinch.k;
      set({ k, x: (a.x + b.x) / 2 - (pinch.mx - pinch.vx) * f, y: (a.y + b.y) / 2 - (pinch.my - pinch.vy) * f }, { user: true });
      swallowClick = true;
    } else if (drag && drag.id === e.pointerId) {
      const dx = e.clientX - drag.sx;
      const dy = e.clientY - drag.sy;
      if (!drag.moved && Math.hypot(dx, dy) > 4) {
        drag.moved = true;
        el.classList.add(drag.item != null ? 'dragging' : 'panning');
        try { el.setPointerCapture(e.pointerId); } catch { /* pointer already gone */ }
        if (drag.item != null) hooks.onDragStart?.(drag.item, toWorld(drag.sx, drag.sy));
      }
      if (!drag.moved) return;
      if (drag.item != null) hooks.onDrag?.(drag.item, toWorld(e.clientX, e.clientY));
      else set({ k: view.k, x: drag.vx + dx, y: drag.vy + dy }, { user: true });
    }
  });
  const release = (e) => {
    pointers.delete(e.pointerId);
    if (pointers.size < 2) pinch = null;
    if (drag?.id === e.pointerId) {
      if (drag.moved) {
        swallowClick = true;
        el.classList.remove('panning', 'dragging');
        if (drag.item != null) hooks.onDragEnd?.(drag.item);
      }
      drag = null;
    }
    if (swallowClick) setTimeout(() => { swallowClick = false; }, 0);
  };
  el.addEventListener('pointerup', release);
  el.addEventListener('pointercancel', release);
  el.addEventListener('click', (e) => {
    if (swallowClick) {
      swallowClick = false;
      e.stopPropagation();
      e.preventDefault();
      return;
    }
    hooks.onClick?.(hooks.pick(e), e);
  }, true);
  el.addEventListener('dblclick', (e) => {
    const item = hooks.pick(e);
    if (item != null) hooks.onDblClick?.(item, e);
  });

  el.addEventListener('wheel', (e) => {
    e.preventDefault();
    const p = local(e);
    const unit = e.deltaMode === 1 ? 16 : e.deltaMode === 2 ? size().h : 1;
    zoomAt(Math.exp(-e.deltaY * unit * (e.ctrlKey || e.metaKey ? 0.011 : 0.0024)), p.x, p.y);
  }, { passive: false });

  // Safari sends pinch as gesture events, not ctrl+wheel
  let gestureK = 1;
  el.addEventListener('gesturestart', (e) => { e.preventDefault(); gestureK = view.k; });
  el.addEventListener('gesturechange', (e) => {
    e.preventDefault();
    const p = local(e);
    zoomAt((gestureK * e.scale) / view.k, p.x, p.y);
  });

  return {
    set, zoomAt, size,
    get view() { return view; },
    get dragging() { return !!drag?.moved; },
  };
}
