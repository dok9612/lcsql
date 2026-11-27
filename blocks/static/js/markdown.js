/* markdown.js: a small, safe renderer for model output. It understands paragraphs, headings, bullet and
 * numbered lists, fenced code, inline code, bold, italics and http(s) links. Every node is created with
 * createElement / textContent; nothing from the text is ever parsed as HTML.
 *
 *   renderMarkdown(text, {linkify}) -> DocumentFragment
 *       linkify(plainText) -> array of strings and nodes; used on ordinary text (not code) to turn block codes
 *       into links.
 */
import { el } from './ui.js';

const INLINE = /(`+)([^`\n]+?)\1|\*\*([^\n]+?)\*\*|(?<![\w*])\*([^*\n]+?)\*(?![\w*])|\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g;

function inline(text, linkify) {
  const out = [];
  const plain = (s) => { if (s) out.push(...(linkify ? linkify(s) : [s])); };
  let last = 0;
  for (const m of text.matchAll(INLINE)) {
    plain(text.slice(last, m.index));
    if (m[2] != null) out.push(el('code', m[2]));
    else if (m[3] != null) out.push(el('strong', inline(m[3], linkify)));
    else if (m[4] != null) out.push(el('em', inline(m[4], linkify)));
    else out.push(el('a', { href: m[6], target: '_blank', rel: 'noopener noreferrer' }, m[5]));
    last = m.index + m[0].length;
  }
  plain(text.slice(last));
  return out;
}

export function renderMarkdown(text, { linkify } = {}) {
  const root = el('div.md');
  const lines = String(text ?? '').replace(/\r\n?/g, '\n').split('\n');
  let para = [];
  let list = null;                   // {node, ordered}
  const flush = () => {
    if (para.length) root.append(el('p', inline(para.join(' '), linkify)));
    para = [];
  };
  const endList = () => { list = null; };

  for (let i = 0; i < lines.length; i++) {
    const line = lines[i];
    const fence = /^\s*(```+|~~~+)\s*([\w+-]*)\s*$/.exec(line);
    if (fence) {
      flush(); endList();
      const body = [];
      for (i++; i < lines.length && !new RegExp(`^\\s*${fence[1][0]}{3,}\\s*$`).test(lines[i]); i++) body.push(lines[i]);
      root.append(el('pre', { dataset: { lang: fence[2] || null } }, el('code', body.join('\n'))));
      continue;
    }
    if (!line.trim()) { flush(); endList(); continue; }
    const head = /^\s{0,3}(#{1,6})\s+(.*?)\s*#*\s*$/.exec(line);
    if (head) {
      flush(); endList();
      root.append(el('h4', inline(head[2], linkify)));
      continue;
    }
    const item = /^\s*(?:([-*+•])|(\d{1,3})[.)])\s+(.*)$/.exec(line);
    if (item) {
      flush();
      const ordered = item[2] != null;
      if (!list || list.ordered !== ordered) {
        const node = el(ordered ? 'ol' : 'ul', ordered && item[2] !== '1' ? { start: item[2] } : null);
        root.append(node);
        list = { node, ordered };
      }
      list.node.append(el('li', inline(item[3], linkify)));
      continue;
    }
    if (list && /^\s{2,}\S/.test(line) && list.node.lastChild) {           // a wrapped list item
      list.node.lastChild.append(' ', ...inline(line.trim(), linkify));
      continue;
    }
    endList();
    para.push(line.trim());
  }
  flush();
  const frag = document.createDocumentFragment();
  frag.append(root);
  return frag;
}
