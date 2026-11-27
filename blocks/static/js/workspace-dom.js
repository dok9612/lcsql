// Small helpers for the workspace that js/ui.js does not have.

export function clear(node) {
  node.replaceChildren();
  return node;
}

export function fullTime(ts) {
  return new Date(ts * 1000).toLocaleString();
}

/** A stored value that survives a reload; reading or writing never throws (private windows, blocked storage). */
export const store = {
  get(key, fallback = null) {
    try {
      const raw = localStorage.getItem(key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch {
      return fallback;
    }
  },
  set(key, value) {
    try {
      localStorage.setItem(key, JSON.stringify(value));
    } catch { /* storage is a convenience here */ }
  },
  del(key) {
    try {
      localStorage.removeItem(key);
    } catch { /* same */ }
  },
};

export const isMac = /Mac|iPhone|iPad/.test(navigator.platform || navigator.userAgent || '');
