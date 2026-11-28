// workspace-copy.js: what the workspace's Copy button puts on the clipboard: the problem and the code in the editor,
// as Markdown, to paste into a chat, a note or an issue.
//
//   problemMarkdown(problem, code, lang) -> string
//       problem   the /api/problem payload (num, title, diff, premium, url, slug, content, track)
//       code      the editor's text exactly as it is (unsaved edits included); it is never trimmed or changed
//       lang      the solution's language: 'postgresql' | 'mysql' | 'python3'
//       The number, title, difficulty and LeetCode URL; the statement as text; the code in a fenced block tagged
//       `sql` or `python`, under a line naming the dialect.
//   statementText(html) -> string
//       LeetCode's statement as readable text, no HTML: paragraphs, lists as "- " / "1. ", LeetCode's <pre> blocks
//       (examples, the ASCII tables of SQL problems) fenced as they are drawn, HTML tables as Markdown tables,
//       x<sup>2</sup> as x^2. The HTML goes through workspace-sanitize.js into a document of its own, which has no
//       browsing context, so nothing in it runs or loads.
//   copyText(text) -> Promise   writes to the clipboard (the Clipboard API, else a selected off-screen textarea for a
//                               browser that refuses it); rejects with an Error whose message says why, in words

import { el } from './ui.js';
import { sanitize, httpsUrl } from './workspace-sanitize.js';

const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const DIALECT = { postgresql: 'PostgreSQL', mysql: 'MySQL' };
const BLOCKS = new Set(['p', 'div', 'pre', 'ul', 'ol', 'li', 'table']);
const INVISIBLE = /[​‌‍⁠﻿]/g;      // zero-width characters LeetCode's statements carry

/** A fence for `text`: three backticks, or one more than the longest run of backticks inside it. */
function fenceFor(text) {
  const longest = Math.max(0, ...(String(text).match(/`+/g) || []).map((run) => run.length));
  return '`'.repeat(Math.max(3, longest + 1));
}

function fenced(text, tag = '') {
  const fence = fenceFor(text);
  return `${fence}${tag}\n${text}${text.endsWith('\n') || !text ? '' : '\n'}${fence}`;
}

/** Inline text: blanks collapsed, lines trimmed, at most one empty line in a row. */
function tidy(text) {
  return text.replace(INVISIBLE, '').split('\n').map((line) => line.replace(/\s+/g, ' ').trim())
    .join('\n').replace(/\n{3,}/g, '\n\n').trim();
}

/** `**text**` around the words, the blanks around them left outside the marks. */
function wrap(text, mark) {
  const [, before, words, after] = text.match(/^(\s*)([\s\S]*?)(\s*)$/);
  return words ? `${before}${mark}${words}${mark}${after}` : text;
}

function inlineOf(node) {
  let out = '';
  for (const child of node.childNodes) {
    if (child.nodeType === 3) out += child.nodeValue.replace(/\s+/g, ' ');
    else if (child.nodeType === 1) out += inline(child);
  }
  return out;
}

/** The words of a node without emphasis marks, x<sup>2</sup> as x^2 (inside `code`). */
function plainOf(node) {
  let out = '';
  for (const child of node.childNodes) {
    if (child.nodeType === 3) out += child.nodeValue;
    else if (child.nodeType !== 1) continue;
    else if (child.localName === 'sup') out += `^${plainOf(child).trim()}`;
    else if (child.localName === 'sub') out += `_${plainOf(child).trim()}`;
    else out += child.localName === 'br' ? '\n' : plainOf(child);
  }
  return out;
}

function inline(node) {
  switch (node.localName) {
    case 'br': return '\n';
    case 'code': {
      const words = plainOf(node).replace(INVISIBLE, '').replace(/\s+/g, ' ').trim();
      if (!words) return '';
      const ticks = '`'.repeat(Math.max(1, ...(words.match(/`+/g) || []).map((run) => run.length + 1)));
      return ticks.length > 1 ? `${ticks} ${words} ${ticks}` : `\`${words}\``;
    }
    case 'strong': case 'b': return wrap(inlineOf(node), '**');
    case 'em': case 'i': return wrap(inlineOf(node), '*');
    case 'sup': return `^${inlineOf(node).trim()}`;
    case 'sub': return `_${inlineOf(node).trim()}`;
    case 'img': {
      const src = node.getAttribute('src') || '';
      return src ? `[image${node.getAttribute('alt') ? `: ${node.getAttribute('alt')}` : ''}](${src})` : '';
    }
    case 'a': {
      const words = inlineOf(node);
      const href = node.getAttribute('href') || '';
      return href && tidy(words) && tidy(words) !== href ? `[${tidy(words)}](${href})` : words;
    }
    default: return inlineOf(node);                   // span, u, and a block element met inside an inline one
  }
}

function listOf(node, ordered) {
  const items = [...node.children].filter((child) => child.localName === 'li');
  return items.map((li, i) => {
    const marker = ordered ? `${i + 1}. ` : '- ';
    const pad = ' '.repeat(marker.length);
    const body = blocksOf(li).join('\n\n').split('\n').map((line, k) => (k && line ? pad + line : line)).join('\n');
    return marker + body;
  }).join('\n');
}

function tableOf(node) {
  const rows = [...node.querySelectorAll(':scope > tr, :scope > thead > tr, :scope > tbody > tr')].map((tr) =>
    [...tr.children].filter((cell) => cell.localName === 'td' || cell.localName === 'th')
      .map((cell) => blocksOf(cell).join(' ').replace(/\n+/g, ' ').replace(/\|/g, '\\|')));
  if (!rows.length) return '';
  const width = Math.max(1, ...rows.map((row) => row.length));
  const line = (row) => `| ${[...row, ...Array(width - row.length).fill('')].join(' | ')} |`;
  return [line(rows[0]), line(Array(width).fill('---')), ...rows.slice(1).map(line)].join('\n');
}

/** The blocks of a node, as text: one entry per paragraph, list, table or fenced block. */
function blocksOf(node) {
  const out = [];
  let run = '';
  const flush = () => {
    const text = tidy(run);
    if (text) out.push(text);
    run = '';
  };
  for (const child of node.childNodes) {
    if (child.nodeType === 3) {
      run += child.nodeValue.replace(/\s+/g, ' ');
      continue;
    }
    if (child.nodeType !== 1) continue;
    const tag = child.localName;
    if (!BLOCKS.has(tag)) {
      run += inline(child);
      continue;
    }
    flush();
    let block = '';
    if (tag === 'pre') {
      const drawn = plainOf(child).replace(INVISIBLE, '').replace(/ /g, ' ').replace(/\r/g, '')
        .replace(/[ \t]+$/gm, '').replace(/^\n+/, '').replace(/\s+$/, '');
      block = drawn ? fenced(drawn) : '';
    } else if (tag === 'ul' || tag === 'ol') block = listOf(child, tag === 'ol');
    else if (tag === 'table') block = tableOf(child);
    else out.push(...blocksOf(child));                // p, div, a stray li
    if (block) out.push(block);
  }
  flush();
  return out;
}

export function statementText(html) {
  if (typeof html !== 'string' || !html.trim()) return '';
  const inert = document.implementation.createHTMLDocument('');
  const holder = inert.createElement('div');
  holder.append(sanitize(html, inert));
  return blocksOf(holder).join('\n\n');
}

export function problemMarkdown(problem, code, lang) {
  const p = problem || {};
  const sql = p.track === 'sql';
  const title = `${p.num ? `${p.num}. ` : ''}${p.title || p.slug || 'Untitled problem'}`;
  const url = httpsUrl(p.url) || (p.slug ? `https://leetcode.com/problems/${p.slug}/` : '');
  const difficulty = `${DIFF[p.diff] || p.diff || 'Unknown'}${p.premium ? ' (Premium)' : ''}`;
  const statement = statementText(p.content || '') || (p.premium
    ? '(This is a premium problem and its statement is not stored here.)'
    : '(No statement is stored for this problem.)');
  const language = sql ? `Dialect: ${DIALECT[lang] || lang || 'SQL'}`
    : `Language: ${lang === 'python3' ? 'Python 3' : lang || 'Python'}`;
  const text = typeof code === 'string' ? code : '';
  return [
    `# ${title}`,
    [`- Difficulty: ${difficulty}`, url ? `- LeetCode: ${url}` : null].filter(Boolean).join('\n'),
    '## Problem',
    statement,
    '## My code so far',
    language,
    fenced(text, sql ? 'sql' : 'python'),
  ].join('\n\n') + '\n';
}

/** The reason a clipboard write failed, as a sentence. */
function reason(error) {
  if (error && error.name === 'NotAllowedError') {
    return 'the browser did not allow this page to write to the clipboard (the page must have focus, and clipboard '
      + 'access must not be blocked for it)';
  }
  if (error && error.name === 'SecurityError') return 'the browser blocks the clipboard on this page';
  return (error && error.message) || 'the browser gave no reason';
}

/** The older way, for a browser (or an embedded one) that refuses the Clipboard API: select the text in an off-screen
 * textarea and ask for a copy, then give the focus back. Still inside the click's user activation. */
function copyBySelection(text) {
  const area = el('textarea', {
    readonly: true, tabindex: '-1',
    style: { position: 'fixed', top: '0', left: '0', width: '1px', height: '1px', opacity: '0', 'pointer-events': 'none' },
  });
  area.value = text;
  const before = document.activeElement;
  document.body.append(area);
  let copied = false;
  try {
    area.focus({ preventScroll: true });
    area.select();
    copied = document.execCommand('copy');
  } catch {
    copied = false;
  } finally {
    area.remove();
    if (before && before.isConnected && typeof before.focus === 'function') before.focus({ preventScroll: true });
  }
  return copied;
}

export async function copyText(text) {
  if (!navigator.clipboard || typeof navigator.clipboard.writeText !== 'function') {
    if (copyBySelection(text)) return;
    throw new Error('this browser gives the page no clipboard access');
  }
  try {
    await navigator.clipboard.writeText(text);
  } catch (error) {
    if (copyBySelection(text)) return;
    throw new Error(reason(error));
  }
}
