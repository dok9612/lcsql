// The statement comes from LeetCode as HTML. It is never inserted as a string: it is parsed into an inert document,
// and a new tree is built from it node by node, keeping only whitelisted elements and attributes.

const ALLOWED = new Set(['p', 'pre', 'code', 'strong', 'b', 'em', 'i', 'u', 'ul', 'ol', 'li',
  'table', 'thead', 'tbody', 'tr', 'th', 'td', 'sup', 'sub', 'br', 'span', 'div', 'img', 'a']);

// Removed together with everything inside them.
const DROPPED = new Set(['script', 'style', 'iframe', 'frame', 'frameset', 'object', 'embed', 'applet', 'template',
  'noscript', 'svg', 'math', 'form', 'input', 'button', 'select', 'option', 'textarea', 'label', 'fieldset',
  'link', 'meta', 'base', 'head', 'title', 'audio', 'video', 'source', 'track', 'canvas', 'picture', 'map', 'area',
  'dialog', 'slot', 'portal', 'marquee', 'hr']);

// Not allowed as themselves, but their text must stay a paragraph of its own.
const AS_DIV = new Set(['h1', 'h2', 'h3', 'h4', 'h5', 'h6', 'blockquote', 'section', 'article', 'header', 'footer',
  'main', 'nav', 'aside', 'figure', 'figcaption', 'details', 'summary', 'dl', 'dt', 'dd', 'center', 'address']);

const SPAN_ATTRS = { td: ['colspan', 'rowspan'], th: ['colspan', 'rowspan'] };
const BASE = 'https://leetcode.com/';
const MAX_DEPTH = 64;

/** An absolute https URL, or '' when the value is anything else (javascript:, data:, http:, garbage). */
export function httpsUrl(value) {
  if (typeof value !== 'string' || !value.trim()) return '';
  let url;
  try {
    url = new URL(value.trim(), BASE);
  } catch {
    return '';
  }
  return url.protocol === 'https:' ? url.href : '';
}

function parse(html) {
  // DOMParser gives a document without a browsing context: nothing in it runs or loads. (The native
  // Document.parseHTML() is not used as a first pass: it drops unknown elements together with their text, so the
  // statement would read differently from one browser to the next.)
  return new DOMParser().parseFromString(html, 'text/html');
}

function copy(src, into, doc, depth) {
  for (const node of src.childNodes) {
    if (node.nodeType === 3) {                      // text
      into.append(doc.createTextNode(node.nodeValue));
      continue;
    }
    if (node.nodeType !== 1) continue;              // comments, processing instructions: gone
    const tag = node.localName;
    // Only real HTML elements: an <svg:a> or a MathML node is never treated as its HTML namesake.
    if (node.namespaceURI !== 'http://www.w3.org/1999/xhtml' || DROPPED.has(tag) || depth >= MAX_DEPTH) continue;

    if (!ALLOWED.has(tag)) {
      if (AS_DIV.has(tag)) {
        const div = doc.createElement('div');
        copy(node, div, doc, depth + 1);
        into.append(div);
      } else {
        copy(node, into, doc, depth + 1);           // unknown inline wrapper (font, mark, …): keep what is inside
      }
      continue;
    }

    if (tag === 'img') {
      const raw = node.getAttribute('src') || '';
      const src = /^\s*https:\/\//i.test(raw) ? httpsUrl(raw) : '';     // absolute https only; a link may be relative
      if (!src) continue;
      const img = doc.createElement('img');
      img.setAttribute('src', src);
      img.setAttribute('alt', node.getAttribute('alt') || '');
      img.setAttribute('loading', 'lazy');
      img.setAttribute('decoding', 'async');
      img.setAttribute('referrerpolicy', 'no-referrer');
      into.append(img);
      continue;
    }

    if (tag === 'a') {
      const href = httpsUrl(node.getAttribute('href'));
      const a = doc.createElement(href ? 'a' : 'span');
      if (href) {
        a.setAttribute('href', href);
        a.setAttribute('target', '_blank');
        a.setAttribute('rel', 'noopener noreferrer');
      }
      copy(node, a, doc, depth + 1);
      into.append(a);
      continue;
    }

    const out = doc.createElement(tag);
    for (const name of SPAN_ATTRS[tag] || []) {
      const n = Number.parseInt(node.getAttribute(name), 10);
      if (Number.isInteger(n) && n > 1 && n <= 100) out.setAttribute(name, String(n));
    }
    if (tag !== 'br') copy(node, out, doc, depth + 1);
    // LeetCode pads statements with <p>&nbsp;</p>: a paragraph with nothing to show is left out.
    if (tag === 'p' && !out.firstElementChild && !out.textContent.trim()) continue;
    into.append(out);
  }
}

/** A DocumentFragment holding the cleaned statement. */
export function sanitize(html, doc = document) {
  const fragment = doc.createDocumentFragment();
  if (typeof html !== 'string' || !html) return fragment;
  const parsed = parse(html);
  if (parsed && parsed.body) copy(parsed.body, fragment, doc, 0);
  return fragment;
}

/** Replace the children of `container` with the cleaned statement. */
export function sanitizeInto(container, html) {
  container.replaceChildren(sanitize(html, container.ownerDocument));
  return container;
}
