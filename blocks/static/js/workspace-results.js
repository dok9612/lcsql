// Builds the results of a run or a submit: the verdict line, what the judge saw (symptoms), and each case with its
// input, your output and the expected output. SQL outputs are tables with the differing rows and cells marked.

import { el as h } from './ui.js';
import { diffTables, diffSummary, isTable, cellText } from './workspace-diff.js';

const VERDICT = {
  accepted: { label: 'Accepted', mark: '✓' },
  wrong: { label: 'Wrong Answer', mark: '✗' },
  error: { label: 'Error', mark: '!' },
  tle: { label: 'Time Limit Exceeded', mark: '!' },
  mle: { label: 'Memory Limit Exceeded', mark: '!' },
  unknown: { label: 'No verdict', mark: '?' },
};

export function verdictLabel(verdict) {
  return (VERDICT[verdict] || VERDICT.unknown).label;
}

const WHERE = {
  local: 'Local run on the examples',
  leetcode: 'Run on LeetCode',
  submit: 'Submitted to LeetCode',
  manual: 'Logged by hand',
};

// The SQL dialect a result was judged in (result.lang); a local MySQL run is a translation to SQLite.
const DIALECT = { postgresql: 'PostgreSQL', mysql: 'MySQL' };

function whereLabel(kind, lang) {
  const where = WHERE[kind] || '';
  if (!DIALECT[lang] || !where || kind === 'manual') return where;
  return `${where} · ${DIALECT[lang]}${kind === 'local' && lang === 'mysql' ? ' (translated to SQLite)' : ''}`;
}

const ROW_LIMIT = 200;
let uid = 0;

// ── tables ───────────────────────────────────────────────────────────────────────────────────────────────────

const ROW_MARK = {
  missing: ['−', 'missing from your output'],
  extra: ['+', 'not expected'],
  differs: ['≠', 'values differ'],
  moved: ['↕', 'in a different position'],
};

function cell(value, differs, other) {
  const isNull = value === null || value === undefined;
  const text = cellText(value);
  const inner = isNull ? h('span', { class: 'ws-null' }, 'NULL') : text;
  if (!differs) return h('td', null, inner);
  return h('td', { class: 'ws-cell-diff', title: other === undefined ? null : `the other side has ${cellText(other)}` },
    h('mark', null, inner));
}

/**
 * A scrollable table. `marks` (optional): {headers:[bool], rows:[{status, cells:[bool], pair}], other: [[…]]}.
 */
export function tableView(table, label, marks) {
  const marked = !!marks && marks.rows.some((r) => r.status !== 'ok');
  const head = h('tr', null,
    marks ? h('th', { class: 'ws-rowmark', scope: 'col' }, h('span', { class: 'sr-only' }, 'Difference')) : null,
    table.headers.map((name, i) => h('th', { scope: 'col', class: marks && marks.headers[i] ? 'ws-cell-diff' : null },
      marks && marks.headers[i] ? h('mark', null, String(name)) : String(name))));

  const rows = table.values.slice(0, ROW_LIMIT).map((row, i) => {
    const m = marks ? marks.rows[i] : null;
    const status = m ? m.status : 'ok';
    const sign = ROW_MARK[status];
    const paired = m && m.pair !== null && marks.other ? marks.other[m.pair] : null;
    return h('tr', { class: status === 'ok' ? null : `ws-row-${status}` },
      marks ? h('td', { class: 'ws-rowmark' }, sign ? [h('span', { 'aria-hidden': 'true' }, sign[0]), h('span', { class: 'sr-only' }, sign[1])] : null) : null,
      row.map((value, c) => cell(value, status === 'differs' && m.cells[c], paired ? paired[c] : undefined)));
  });

  const body = table.values.length
    ? rows
    : h('tr', null, h('td', { class: 'ws-norows', colspan: String(table.headers.length + (marks ? 1 : 0)) }, 'no rows'));

  const wrap = h('div', { class: 'ws-tablewrap', tabindex: '0', role: 'region', 'aria-label': label },
    h('table', { class: 'ws-table' + (marked ? ' marked' : '') }, h('thead', null, head), h('tbody', null, body)));
  if (table.values.length > ROW_LIMIT) {
    return h('div', null, wrap, h('p', { class: 'ws-note' }, `Showing the first ${ROW_LIMIT} of ${table.values.length} rows.`));
  }
  return wrap;
}

function isSqlInput(v) {
  return !!v && typeof v === 'object' && !Array.isArray(v) && v.headers && typeof v.headers === 'object'
    && !Array.isArray(v.headers) && v.rows && typeof v.rows === 'object';
}

function block(text, cls) {
  return h('pre', { class: 'ws-pre' + (cls ? ' ' + cls : '') }, text);
}

/** Any value a case can carry: a result table, the SQL input tables, DSA arguments, a string, nothing. */
export function valueView(value, label) {
  if (value === null || value === undefined || value === '') return h('p', { class: 'ws-none' }, 'none');
  if (isTable(value)) return tableView(value, label);
  if (isSqlInput(value)) {
    return h('div', { class: 'ws-tables' }, Object.keys(value.headers).map((name) =>
      h('figure', { class: 'ws-figure' },
        h('figcaption', null, name),
        tableView({ headers: value.headers[name], values: value.rows[name] || [] }, `${label}: table ${name}`))));
  }
  if (Array.isArray(value)) return block(value.map((v) => (typeof v === 'string' ? v : JSON.stringify(v))).join('\n'));
  if (typeof value === 'string') return block(value);
  return block(JSON.stringify(value, null, 2));
}

function part(title, content, cls) {
  return h('div', { class: 'ws-part' + (cls ? ' ' + cls : '') }, h('h4', null, title), content);
}

// ── one case ─────────────────────────────────────────────────────────────────────────────────────────────────

function caseView(c, title, { showOrder, open }) {
  const failed = c.pass === false;
  const parts = [];
  let summary = '';

  if (c.error) parts.push(part('Error', block(c.error, 'ws-error-text'), 'wide'));
  parts.push(part('Input', valueView(c.input, `${title} input`), 'wide'));

  if (failed && isTable(c.got) && isTable(c.expected)) {
    const d = diffTables(c.got, c.expected);
    const onlyOrder = !d.columns && !d.counts.missing && !d.counts.extra && !d.counts.differs && d.counts.moved > 0;
    const hideOrder = onlyOrder && !showOrder;      // the judge did not say the order matters: do not suggest it does
    const rowsOf = (side) => (hideOrder ? side.map((r) => ({ ...r, status: 'ok' })) : side);
    summary = hideOrder || d.same ? '' : diffSummary(d);
    parts.push(part('Your output', tableView(c.got, `${title}: your output`,
      { headers: d.headers.got, rows: rowsOf(d.got), other: c.expected.values })));
    parts.push(part('Expected', tableView(c.expected, `${title}: expected output`,
      { headers: d.headers.expected, rows: rowsOf(d.expected), other: c.got.values })));
    parts.push(h('p', { class: 'ws-note wide' }, summary
      ? [h('strong', null, 'Difference: '), summary + '.']
      : 'This view finds no difference in the rows and cells; the judge compares more strictly (types, precision, order).'));
  } else {
    if (!(c.error && (c.got === null || c.got === undefined))) parts.push(part('Your output', valueView(c.got, `${title}: your output`)));
    parts.push(part('Expected', c.expected === null || c.expected === undefined || c.expected === ''
      ? h('p', { class: 'ws-none' }, 'No expected output is stored for this case.')
      : valueView(c.expected, `${title}: expected output`)));
  }
  if (c.stdout) parts.push(part('Stdout', block(c.stdout), 'wide'));

  const state = c.pass === true ? 'pass' : failed ? 'fail' : 'none';
  return h('details', { class: 'ws-case', dataset: { state }, open },
    h('summary', null,
      h('span', { class: 'ws-case-mark', 'aria-hidden': 'true' }, state === 'pass' ? '✓' : state === 'fail' ? '✗' : '·'),
      h('span', { class: 'ws-case-title' }, title),
      h('span', { class: 'ws-case-state' }, state === 'pass' ? 'passed' : state === 'fail' ? (c.error ? 'could not run' : 'failed') : ''),
      summary ? h('span', { class: 'ws-case-sum' }, summary) : null),
    h('div', { class: 'ws-case-body' }, parts));
}

// ── the whole result ─────────────────────────────────────────────────────────────────────────────────────────

function symptomList(symptoms, vocabulary) {
  if (!symptoms || !symptoms.length) return null;
  return h('div', { class: 'ws-symptoms' },
    h('h4', null, 'What the judge saw'),
    h('ul', null, symptoms.map((tag) =>
      h('li', { class: 'ws-symptom', title: tag }, vocabulary[tag] || tag.replaceAll('_', ' ')))));
}

/** The blocks whose state changed, `code: was → now` each; null when none did. Also used by the grade control. */
export function masteryLines(mastery, openBlock) {
  const moved = (mastery || []).filter((m) => m.was && m.was !== m.state);
  if (!moved.length) return null;
  return h('ul', { class: 'ws-mastery', 'aria-label': 'Blocks whose state changed' }, moved.map((m) => {
    const code = String(m.block_id).split(':').pop();
    return h('li', null,
      h('button', { type: 'button', class: 'ws-link mono', onclick: () => openBlock(m.block_id), title: 'Open this block' }, code),
      ': ',
      h('span', { class: 'ws-state', dataset: { state: m.was } }, m.was),
      h('span', { 'aria-hidden': 'true' }, ' → '),
      h('span', { class: 'sr-only' }, ' to '),
      h('span', { class: 'ws-state', dataset: { state: m.state } }, m.state));
  }));
}

function submitStats(result) {
  const items = [];
  if (Number.isFinite(result.passed) && Number.isFinite(result.total) && result.total > 0) {
    items.push(['Cases passed', `${result.passed} / ${result.total}`]);
  }
  if (result.runtime) items.push(['Runtime', result.runtime]);
  if (result.memory) items.push(['Memory', result.memory]);
  if (!items.length && !result.lc_id) return null;
  return h('dl', { class: 'ws-stats' },
    items.map(([k, v]) => h('div', null, h('dt', null, k), h('dd', { class: 'mono' }, v))),
    result.lc_id && /^\d+$/.test(String(result.lc_id))
      ? h('div', null, h('dt', null, 'Submission'),
        h('dd', null, h('a', { href: `https://leetcode.com/submissions/detail/${result.lc_id}/`, target: '_blank', rel: 'noopener noreferrer' },
          `#${result.lc_id}`, h('span', { 'aria-hidden': 'true' }, ' ↗'), h('span', { class: 'sr-only' }, ' (opens leetcode.com in a new tab)'))))
      : null);
}

/**
 * resultView(result, {kind: 'local'|'leetcode'|'submit', vocabulary, openBlock}) → {node, announce}
 * `announce` is the sentence for the live region.
 */
export function resultView(result, { kind, vocabulary, openBlock }) {
  uid += 1;
  const v = VERDICT[result.verdict] || VERDICT.unknown;
  const cases = Array.isArray(result.cases) ? result.cases : [];
  let message = result.message && result.message !== v.label ? result.message : '';
  // A database error's LINE / caret lines only line up in a case's monospace block: the verdict keeps line one.
  if (message.includes('\n') && cases.some((c) => c.error === result.message)) message = message.split('\n')[0];
  const node = h('div', { class: 'ws-result' });

  node.append(h('div', { class: 'ws-verdict', dataset: { verdict: VERDICT[result.verdict] ? result.verdict : 'unknown' } },
    h('span', { class: 'ws-verdict-mark', 'aria-hidden': 'true' }, v.mark),
    h('strong', null, v.label),
    message ? h('span', { class: 'ws-verdict-msg' }, message) : null,
    h('span', { class: 'ws-verdict-where' }, whereLabel(kind, result.lang))));

  if (kind === 'local' && result.verdict === 'accepted') {
    node.append(h('p', { class: 'ws-note' }, 'The examples pass. Only Submit proves the solution; this run does not count toward the block.'));
  }
  if (kind === 'submit') {
    const stats = submitStats(result);
    if (stats) node.append(stats);
  }

  const symptoms = symptomList(result.symptoms, vocabulary || {});
  if (symptoms) node.append(symptoms);
  const mastery = masteryLines(result.mastery, openBlock);
  if (mastery) node.append(mastery);

  const showOrder = (result.symptoms || []).includes('wrong_order');
  if (cases.length) {
    const firstFail = cases.findIndex((c) => c.pass === false);
    node.append(h('div', { class: 'ws-cases' }, cases.map((c, i) =>
      caseView(c, `Example ${i + 1}`, { showOrder, open: firstFail === -1 ? i === 0 : c.pass === false }))));
  }
  if (result.failed_case) {
    node.append(h('div', { class: 'ws-cases' },
      caseView({ ...result.failed_case, pass: false }, 'The case LeetCode showed', { showOrder, open: true })));
  } else if (kind === 'submit' && result.verdict !== 'accepted') {
    node.append(h('p', { class: 'ws-note' }, 'LeetCode did not show the failing case.'));
  }

  return { node, announce: [v.label, message].filter(Boolean).join('. ') };
}
