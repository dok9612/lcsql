/* search.js: the one search box of the app. Owner: search.
 *
 *   createSearch({ input, list, track, graph, onMatches, onPick }) -> { close(), focus() }
 *     input       the <input role="combobox"> (index.html #search, which gives its label and placeholder); it gets
 *                 its combobox attributes here, and text correction off
 *     list        its popup, the <ul role="listbox"> (#search-list)
 *     track()     -> the id of the track to search ('sql')
 *     graph()     -> the /api/graph payload of that track, or null. Blocks are matched from it at once, as the
 *                 learner types; problems and propositions come from GET /api/search (blocks/api/search.py),
 *                 debounced, and an answer for an older query never replaces the one for the current query.
 *     onMatches(blockIds)   every matching block id while typing, best first; [] when the list closes
 *     onPick(hit) the learner chose a row; the box is cleared and left before the call:
 *                   {kind: 'block',   track, id, code, item}   item: the graph's block (or the route's)
 *                   {kind: 'problem', track, slug, item}        item: {slug, num, title, diff, premium, status, block}
 *                   {kind: 'prop',    track, id, block, label, item}   item: {id, block, label, kind, text}
 *     close()     closes the list (the text stays)
 *     focus()     puts the caret in the box and selects its text (the `/` key)
 *
 * Matching follows the rules documented in blocks/api/search.py (exact number or code, then a prefix of a code,
 * a number or a word, then every word anywhere; case and accents ignored; at least two characters); `rank` below
 * is the same rule for the blocks matched here and for choosing the row Enter opens.
 *
 * The pattern: an editable combobox with list autocomplete and automatic selection (WAI-ARIA APG). DOM focus stays
 * in the input; the list is one listbox of up to three groups (Blocks, Problems, Propositions). The best match
 * across the groups is selected as results come in (aria-selected) and Enter opens it; the arrow keys move into
 * the list (aria-activedescendant names the option), Home / End go to the first / last option while in the list,
 * Left / Right go back to the text, Escape closes the list, then clears the text, then leaves the box. Leaving the
 * box closes the list without opening anything. Enter pressed before the answer is in opens the best match once it
 * is. The result count is announced politely (ui.js announce), once typing pauses.
 */
import { api } from './api.js';
import { el, stateDot, announce } from './ui.js';

const MIN_CHARS = 2;
const DEBOUNCE_MS = 110;
const ANNOUNCE_MS = 550;
const CACHE = 40;

const HINT = 'Blocks, problems and propositions';
const NOTHING = 'Nothing matches. Try a problem number, a title word or a block code.';
const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const STATUS = { accepted: 'Accepted', failed: 'Failed', unseen: 'Not attempted' };
const GROUPS = [['blocks', 'Blocks'], ['problems', 'Problems'], ['props', 'Propositions']];

/* ── folding and ranking (the rules of blocks/api/search.py) ── */

const PLAIN = { '‘': "'", '’': "'", '‚': "'", '‛': "'", '′': "'", '“': '"', '”': '"',
  '„': '"', '″': '"', '‐': '-', '‑': '-', '‒': '-', '–': '-', '—': '-', '―': '-',
  '−': '-' };
const PLAIN_RE = new RegExp(`[${Object.keys(PLAIN).join('')}]`, 'g');
const foldChar = (ch) => ch.normalize('NFKD').replace(/[\p{M}\p{Cf}]/gu, '')
  .replace(PLAIN_RE, (c) => PLAIN[c]).toLowerCase();

/** Text as search compares it: accents dropped, case folded, typographic quotes and dashes plain, one space. */
export function fold(text) {
  return foldChar(String(text ?? '')).split(/\s+/).filter(Boolean).join(' ');
}

/** The words of folded text, each after a space (` ${w}` in it: w starts a word): letter-and-digit runs ('count')
 *  and what lies between spaces ('count(*)'). */
const wordsOf = (...folded) => ` ${folded.flatMap((t) => [...t.split(' '), ...(t.match(/[\p{L}\p{N}_]+/gu) ?? [])])
  .join(' ')}`;
const natural = (a, b) => a.localeCompare(b, undefined, { numeric: true, sensitivity: 'base' });

/** The query as the rules read it: {q, words}, or null when it is too short. '#1407' is the number 1407. */
function parse(raw) {
  let q = fold(raw);
  if (q.length < MIN_CHARS) return null;
  const n = /^#?(\d+)$/.exec(q);
  if (n) q = n[1];
  return { q, words: q.split(' ') };
}

/** [rank, sub] of one item for the query, or null when it does not match: rank 0 exact, 1 prefix, 2 anywhere; sub 0
 *  when its key (code or number) starts with the query, 1 when its head (title, name, text) does, else 2. */
function rank(t, { q, words }) {
  if (!words.every((w) => t.hay.includes(w))) return null;
  const keyed = !!t.key && t.key.startsWith(q);
  const r = t.exact.includes(q) ? 0 : keyed || words.every((w) => t.words.includes(` ${w}`)) ? 1 : 2;
  return [r, keyed ? 0 : t.head.startsWith(q) ? 1 : 2];
}

function blockTerms(b) {
  const code = fold(b.code), short = fold(b.short ?? ''), name = fold(b.name);
  return { b, hay: `${code} ${short} ${name}`, words: ` ${code}${wordsOf(short, name)}`, exact: [code, name, short],
    key: code, head: name };
}

const termsByGraph = new WeakMap();    // graph payload -> [{b, hay, words, exact, key, head, order, byKey}]
function termsOf(graph) {
  let terms = termsByGraph.get(graph);
  if (terms) return terms;
  const byMap = [...graph.blocks].sort((a, b) => (a.level ?? 0) - (b.level ?? 0) || natural(a.code, b.code));
  terms = byMap.map((b, order) => ({ ...blockTerms(b), order }));
  [...terms].sort((a, b) => natural(a.key, b.key)).forEach((t, i) => { t.byKey = i; });
  termsByGraph.set(graph, terms);
  return terms;
}

/** Every block of the graph that matches, best first. */
function matchBlocks(graph, query) {
  const found = [];
  for (const t of termsOf(graph)) {
    const r = rank(t, query);
    if (r) found.push([r[0], r[1], r[1] === 0 ? t.byKey : t.order, t.b]);
  }
  found.sort((a, b) => a[0] - b[0] || a[1] - b[1] || a[2] - b[2]);
  return found.map((x) => x[3]);
}

function problemTerms(p) {
  const num = p.num ? String(p.num) : '', title = fold(p.title), slug = fold(p.slug);
  return { hay: `${num} ${title} ${slug}`, words: wordsOf(num, title, slug), exact: num ? [num, title] : [title],
    key: num, head: title };
}
function propTerms(p) {
  const text = fold(p.text);
  return { hay: text, words: wordsOf(text), exact: [text], key: '', head: text };
}

/* ── marking the matched words ── */

/** `text` as nodes, with every occurrence of the query words (two characters or more) in <mark>. */
function marked(text, words, { from = 0 } = {}) {
  text = String(text ?? '');
  let folded = '';
  const at = [];                                    // folded position -> position in text
  for (let i = 0; i < text.length;) {
    const ch = String.fromCodePoint(text.codePointAt(i));
    const f = foldChar(ch);
    for (let k = 0; k < f.length; k++) at.push(i);
    folded += f;
    i += ch.length;
  }
  at.push(text.length);
  const ranges = [];
  for (const w of new Set(words.filter((x) => x.length >= 2))) {
    for (let p = folded.indexOf(w); p >= 0; p = folded.indexOf(w, p + w.length)) ranges.push([at[p], at[p + w.length]]);
  }
  ranges.sort((a, b) => a[0] - b[0]);
  const merged = [];
  for (const r of ranges) {
    const last = merged.at(-1);
    if (last && r[0] <= last[1]) last[1] = Math.max(last[1], r[1]);
    else merged.push([...r]);
  }
  let start = from;
  if (from < 0) {                                  // a proposition: start a little before a first match that is far in
    const first = merged.find((r) => r[1] > 0)?.[0] ?? 0;
    start = first > 64 ? Math.max(0, text.lastIndexOf(' ', first - 24) + 1) : 0;
  }
  const out = start > 0 ? ['…'] : [];
  let pos = start;
  for (const [a, b] of merged) {
    if (b <= pos) continue;
    if (a > pos) out.push(text.slice(pos, a));
    out.push(el('mark', text.slice(Math.max(a, pos), b)));
    pos = b;
  }
  out.push(text.slice(pos));
  return out;
}

/* ── the combobox ── */

export function createSearch({ input, list, track, graph, onMatches = () => {}, onPick = () => {} }) {
  const listId = list.id || (list.id = 'search-list');
  input.setAttribute('role', 'combobox');
  input.setAttribute('aria-autocomplete', 'list');
  input.setAttribute('aria-controls', listId);
  input.setAttribute('aria-expanded', 'false');
  const plain = { autocomplete: 'off', autocorrect: 'off', autocapitalize: 'none', spellcheck: 'false',
    enterkeyhint: 'go' };
  for (const [k, v] of Object.entries(plain)) input.setAttribute(k, v);
  if (!input.hasAttribute('aria-label') && !input.labels?.length) {
    input.setAttribute('aria-label', 'Find a block, a problem or a proposition');
  }
  list.setAttribute('role', 'listbox');
  if (!list.hasAttribute('aria-label')) list.setAttribute('aria-label', 'Matches');
  list.classList.add('s-combo');
  list.hidden = true;

  const cache = new Map();             // `${track}\n${q}` -> the route's answer (the last CACHE queries)
  let failure = null;                  // {key, error}: the route failed for that query (asked again on the next read)
  let query = null;                    // the parsed query on show, or null
  let key = '';                        // `${track}\n${q}` of the query on show
  let blocks = [];                     // the blocks on show (the graph's)
  let fromGraph = true;
  let options = [];                    // [{kind, item, id}] in display order
  let active = -1;                     // the selected option
  let moved = false;                   // the learner moved the selection: results coming in do not move it
  let inList = false;                  // the visual focus is in the list (aria-activedescendant is set)
  let open = false;
  let enterWhenReady = '';             // Enter came before the answer for this key
  let fetchTimer = 0;
  let sayTimer = 0;
  let marks = '';                      // the block ids last sent to onMatches

  const answer = () => cache.get(key) ?? (failure?.key === key ? { error: failure.error } : null);
  const remember = (k, v) => {
    cache.delete(k);
    cache.set(k, v);
    while (cache.size > CACHE) cache.delete(cache.keys().next().value);
  };
  const match = (ids) => {
    const sig = ids.join('\n');
    if (sig !== marks) { marks = sig; onMatches(ids); }
  };

  function setOpen(on) {
    open = on;
    list.hidden = !on;
    input.setAttribute('aria-expanded', String(on && options.length > 0));
  }

  function close() {
    clearTimeout(fetchTimer);
    clearTimeout(sayTimer);
    enterWhenReady = '';
    inList = false;
    input.removeAttribute('aria-activedescendant');
    setOpen(false);
    match([]);
  }

  /** Read the box again: match the blocks now, ask the route (debounced) unless the answer is known. */
  function update() {
    const t = track?.();
    query = parse(input.value);
    key = query && t ? `${t}\n${query.q}` : '';
    moved = false;
    inList = false;
    enterWhenReady = '';
    failure = null;
    clearTimeout(fetchTimer);
    clearTimeout(sayTimer);
    const g = graph?.();
    fromGraph = !!g?.blocks;
    blocks = query && fromGraph ? matchBlocks(g, query) : [];
    match(fromGraph ? blocks.map((b) => b.id) : (cache.get(key)?.blocks ?? []).map((b) => b.id));
    if (key && !cache.has(key)) fetchTimer = setTimeout(() => ask(t, query.q, key), DEBOUNCE_MS);
    render();
    if (key && cache.has(key)) settle();
  }

  async function ask(t, q, k) {
    clearTimeout(fetchTimer);
    let got;
    try {
      got = await api.get(`/api/search?track=${encodeURIComponent(t)}&q=${encodeURIComponent(q)}`);
      remember(k, got);
    } catch (err) {
      failure = { key: k, error: err.message };
    }
    if (k !== key || !open) return;               // an answer for a query no longer on show changes nothing
    if (got && !fromGraph) match(got.blocks.map((b) => b.id));
    render();
    settle();
    if (enterWhenReady === k) {
      enterWhenReady = '';
      if (active >= 0) pick(active);
    }
  }

  /** The row Enter opens when the learner has not moved: the first row of the group whose first row has the best
   *  rank (exact, prefix, anywhere); on a tie the earlier group (Blocks, then Problems, then Propositions). */
  function best() {
    let pick = -1, score = 9;
    for (const kind of ['block', 'problem', 'prop']) {
      const i = options.findIndex((o) => o.kind === kind);
      if (i < 0) continue;
      const it = options[i].item;
      const terms = kind === 'block' ? blockTerms(it) : kind === 'problem' ? problemTerms(it) : propTerms(it);
      const r = (rank(terms, query) ?? [3])[0];
      if (r < score) { pick = i; score = r; }
    }
    return pick;
  }

  function render() {
    const prior = active >= 0 ? options[active] : null;
    const got = answer();
    const shownBlocks = fromGraph ? blocks.slice(0, 8) : (got?.blocks ?? []);
    const groups = {
      blocks: shownBlocks.map((b) => ({ kind: 'block', item: b, id: `b:${b.id}` })),
      problems: (got?.problems ?? []).map((p) => ({ kind: 'problem', item: p, id: `p:${p.slug}` })),
      props: (got?.props ?? []).map((p) => ({ kind: 'prop', item: p, id: `q:${p.id}` })),
    };
    options = [...groups.blocks, ...groups.problems, ...groups.props];
    active = moved && prior ? options.findIndex((o) => o.id === prior.id) : -1;
    if (active < 0) { moved = false; inList = false; active = options.length ? best() : -1; }

    const nodes = [];
    let n = 0;
    for (const [name, title] of GROUPS) {
      if (!groups[name].length) continue;
      const head = `${listId}-g-${name}`;
      nodes.push(el('li.s-group', { role: 'group', 'aria-labelledby': head },
        el('div.s-head', { role: 'presentation', id: head }, title),
        groups[name].map((o) => row(o, n++))));
    }
    const note = noteText(got);
    if (note) nodes.push(el('li.s-note', { role: 'presentation', class: options.length ? 'trail' : null }, note));
    list.replaceChildren(...nodes);
    setOpen(true);
    paintActive();
  }

  function noteText(got) {
    if (!query) return HINT;
    if (got?.error) return `Problems and propositions could not be searched: ${got.error}`;
    if (options.length) return '';
    return got ? NOTHING : 'Looking for problems and propositions…';
  }

  function row(o, i) {
    const words = query?.words ?? [];
    const it = o.item;
    const attrs = {
      role: 'option', id: `${listId}-o${i}`, class: `k-${o.kind}`, dataset: { i },
      onclick: () => pick(i),
      onpointermove: () => { if (active !== i) { active = i; moved = true; paintActive({ scroll: false }); } },
    };
    if (o.kind === 'block') {
      return el('div.s-opt', attrs, stateDot(it.state ?? 'unseen'), el('span.mono.s-code', marked(it.code, words)),
        el('span.s-name', marked(it.short ? `${it.short} · ${it.name}` : it.name, words)));
    }
    if (o.kind === 'problem') {
      return el('div.s-opt', attrs,
        stateDot(it.status ?? 'unseen', STATUS[it.status] ?? STATUS.unseen),
        el('span.mono.s-num', it.num ? marked(String(it.num), words) : '—'),
        el('span.s-title', marked(it.title, words)),
        it.premium ? el('span.s-prem', 'premium') : null,
        el('span.diff', { dataset: { d: it.diff }, title: DIFF[it.diff] ?? '' },
          el('span', { 'aria-hidden': 'true' }, it.diff || '·'), el('span.sr-only', DIFF[it.diff] ?? 'Not fetched')),
        el('span.mono.s-home', { title: `Its block: ${it.block}` }, it.block));
    }
    return el('div.s-opt', attrs,
      el('span.mono.s-at', el('span.s-home', it.block), ' ', el('span.s-label', it.label)),
      el('span.s-kind', { class: `k-${it.kind}` }, it.kind),
      el('span.s-text', marked(it.text, words, { from: -1 })));
  }

  function paintActive({ scroll = true } = {}) {
    for (const node of list.querySelectorAll('[role="option"]')) {
      if (Number(node.dataset.i) === active) node.setAttribute('aria-selected', 'true');
      else node.removeAttribute('aria-selected');
    }
    const node = active >= 0 ? document.getElementById(`${listId}-o${active}`) : null;
    if (inList && node) input.setAttribute('aria-activedescendant', node.id);
    else input.removeAttribute('aria-activedescendant');
    if (!scroll) return;
    if (!moved) list.scrollTop = 0;
    node?.scrollIntoView({ block: 'nearest', inline: 'nearest' });
  }

  /** Tell a screen reader what came back, once typing pauses. */
  function settle() {
    clearTimeout(sayTimer);
    if (!query) return;
    const got = answer();
    const say = () => {
      if (!open) return;
      if (got?.error) { announce(noteText(got)); return; }
      if (!options.length) { announce(NOTHING); return; }
      const count = (n, one, many) => (n ? `${n} ${n === 1 ? one : many}` : null);
      const nb = options.filter((o) => o.kind === 'block').length;
      const np = options.filter((o) => o.kind === 'problem').length;
      const nq = options.length - nb - np;
      const parts = [count(nb, 'block', 'blocks'), count(np, 'problem', 'problems'),
        count(nq, 'proposition', 'propositions')];
      const o = options[active];
      const what = !o ? '' : o.kind === 'block' ? `block ${o.item.code}, ${o.item.name}`
        : o.kind === 'problem' ? `${o.item.num || ''} ${o.item.title}`.trim()
          : `proposition ${o.item.block} ${o.item.label}`;
      announce(`${parts.filter(Boolean).join(', ')}. Enter opens ${what}.`);
    };
    sayTimer = setTimeout(say, ANNOUNCE_MS);
  }

  function pick(i) {
    const o = options[i];
    if (!o) return;
    const t = track?.();
    const hit = o.kind === 'block' ? { kind: 'block', track: t, id: o.item.id, code: o.item.code, item: o.item }
      : o.kind === 'problem' ? { kind: 'problem', track: t, slug: o.item.slug, item: o.item }
        : { kind: 'prop', track: t, id: o.item.id, block: o.item.block, label: o.item.label, item: o.item };
    close();
    input.value = '';
    query = null;
    key = '';
    input.blur();
    onPick(hit);
  }

  function move(to) {
    if (!options.length) return;
    active = (to + options.length) % options.length;
    moved = true;
    inList = true;
    paintActive();
  }

  input.addEventListener('input', update);
  input.addEventListener('focus', update);
  input.addEventListener('blur', () => { if (open) close(); });
  list.addEventListener('pointerdown', (e) => e.preventDefault());   // the focus stays in the box
  input.addEventListener('keydown', (e) => {
    if (e.defaultPrevented || e.ctrlKey || e.metaKey) return;
    const k = e.key;
    if (k === 'ArrowDown' || k === 'ArrowUp') {
      e.preventDefault();
      const down = k === 'ArrowDown';
      if (!open) {
        update();
        if (e.altKey || !options.length) return;        // Alt + Down: open without moving
        move(down ? 0 : -1);
        return;
      }
      if (e.altKey) return;
      move(active + (down ? 1 : -1));
    } else if ((k === 'Home' || k === 'End') && open && inList && !e.shiftKey) {
      e.preventDefault();
      move(k === 'Home' ? 0 : -1);
    } else if ((k === 'ArrowLeft' || k === 'ArrowRight') && inList) {
      inList = false;                                  // back to the text; the caret moves as usual
      paintActive();
    } else if (k === 'Enter') {
      e.preventDefault();
      if (e.isComposing || e.keyCode === 229) return;  // the Enter that confirms an IME composition
      if (!open) { update(); return; }
      if (key && !cache.has(key) && !moved) {          // the answer is not in yet: open the best match when it is
        enterWhenReady = key;
        const t = track?.();
        ask(t, query.q, key);
        return;
      }
      if (active >= 0) pick(active);
    } else if (k === 'Escape') {
      e.preventDefault();
      e.stopPropagation();
      if (open) close();
      else if (input.value) { input.value = ''; query = null; key = ''; }
      else input.blur();
    }
  });

  return {
    close,
    focus() {
      input.focus();
      input.select();
    },
  };
}
