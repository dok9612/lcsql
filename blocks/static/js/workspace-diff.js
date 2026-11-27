// Compares the table a query returned with the table that was expected, for display: which rows are missing, which
// are extra, and in rows that nearly match, which cells differ. Pure functions, no DOM. The judge decides pass or
// fail; this only shows where to look.

export function isTable(v) {
  return !!v && typeof v === 'object' && Array.isArray(v.headers) && Array.isArray(v.values);
}

export function cellText(v) {
  if (v === null || v === undefined) return 'NULL';
  if (typeof v === 'object') return JSON.stringify(v);
  return String(v);
}

function isNumeric(v) {
  return typeof v === 'number' ? Number.isFinite(v)
    : typeof v === 'string' && v.trim() !== '' && Number.isFinite(Number(v));
}

/** Equal for display: both NULL, the same text, or the same number when at least one side is a real number. */
export function sameCell(a, b) {
  const an = a === null || a === undefined, bn = b === null || b === undefined;
  if (an || bn) return an && bn;
  if (cellText(a) === cellText(b)) return true;
  if ((typeof a === 'number' || typeof b === 'number') && isNumeric(a) && isNumeric(b)) return Number(a) === Number(b);
  if (typeof a === 'boolean' || typeof b === 'boolean') return Number(a) === Number(b);
  return false;
}

function cellKey(v) {
  if (v === null || v === undefined) return '\u0000';
  if (typeof v === 'number') return 'n' + v;
  if (typeof v === 'boolean') return 'n' + Number(v);
  if (typeof v === 'string' && isNumeric(v) && String(Number(v)) === v.trim()) return 'n' + Number(v);
  return 's' + cellText(v);
}

const rowKey = (row) => row.map(cellKey).join('\u0001');

const PAIRING_LIMIT = 40000;      // leftover got × leftover expected rows we are willing to compare for near-matches

/**
 * diffTables(got, expected) where each is {headers:[…], values:[[…]]} →
 * { headers: {same, got:[bool], expected:[bool]},        true marks a header that differs
 *   got:      [{status: 'ok'|'extra'|'differs'|'moved', cells:[bool], pair: index|null}],
 *   expected: [{status: 'ok'|'missing'|'differs'|'moved', cells:[bool], pair: index|null}],
 *   counts: {missing, extra, differs, moved}, columns: bool (column count or names differ), same: bool }
 */
export function diffTables(got, expected) {
  const gh = got.headers, eh = expected.headers;
  const width = Math.max(gh.length, eh.length);
  const headers = {
    got: gh.map((name, i) => i >= eh.length || String(name) !== String(eh[i])),
    expected: eh.map((name, i) => i >= gh.length || String(name) !== String(gh[i])),
  };
  headers.same = gh.length === eh.length && !headers.got.some(Boolean);
  const caseOnly = gh.length === eh.length
    && gh.every((name, i) => String(name).toLowerCase() === String(eh[i]).toLowerCase());

  const G = got.values.map(() => ({ status: 'extra', cells: [], pair: null }));
  const E = expected.values.map(() => ({ status: 'missing', cells: [], pair: null }));
  const counts = { missing: 0, extra: 0, differs: 0, moved: 0 };

  if (gh.length !== eh.length) {
    // Rows of different widths cannot be lined up; the header is the whole story.
    for (const r of G) r.status = 'ok';
    for (const r of E) r.status = 'ok';
    return { headers, got: G, expected: E, counts, columns: true, caseOnly: false, same: false, width };
  }

  // 1. Rows that are exactly equal, as a multiset.
  const waiting = new Map();
  expected.values.forEach((row, j) => {
    const k = rowKey(row);
    if (!waiting.has(k)) waiting.set(k, []);
    waiting.get(k).push(j);
  });
  got.values.forEach((row, i) => {
    const queue = waiting.get(rowKey(row));
    if (queue && queue.length) {
      const j = queue.shift();
      G[i] = { status: 'ok', cells: [], pair: j };
      E[j] = { status: 'ok', cells: [], pair: i };
    }
  });

  // 2. Of what is left, pair the rows that are the same row with a wrong value: they agree in the first column
  //    (usually the entity's key) or in most of their cells. Anything looser would pair unrelated rows.
  const restG = G.map((r, i) => (r.pair === null ? i : -1)).filter((i) => i >= 0);
  const restE = E.map((r, j) => (r.pair === null ? j : -1)).filter((j) => j >= 0);
  if (restG.length && restE.length && restG.length * restE.length <= PAIRING_LIMIT && gh.length > 1) {
    const candidates = [];
    for (const i of restG) {
      for (const j of restE) {
        const a = got.values[i], b = expected.values[j];
        let equal = 0;
        for (let c = 0; c < gh.length; c++) if (sameCell(a[c], b[c])) equal++;
        const key = sameCell(a[0], b[0]);
        if (key || equal * 2 > gh.length) candidates.push([equal + (key ? 0.5 : 0), i, j]);
      }
    }
    candidates.sort((x, y) => y[0] - x[0] || x[1] - y[1] || x[2] - y[2]);
    for (const [, i, j] of candidates) {
      if (G[i].pair !== null || E[j].pair !== null) continue;
      const cells = got.values[i].map((v, c) => !sameCell(v, expected.values[j][c]));
      G[i] = { status: 'differs', cells, pair: j };
      E[j] = { status: 'differs', cells, pair: i };
    }
  }

  for (const r of G) {
    if (r.status === 'extra') counts.extra++;
    else if (r.status === 'differs') counts.differs++;
  }
  for (const r of E) if (r.status === 'missing') counts.missing++;

  // 3. The same rows in another order: mark the ones that are not where they are expected.
  if (!counts.extra && !counts.missing && !counts.differs) {
    G.forEach((r, i) => {
      if (r.pair !== i && !(rowKey(got.values[i]) === rowKey(expected.values[i] || []))) {
        r.status = 'moved';
        counts.moved++;
      }
    });
    E.forEach((r, j) => {
      if (r.pair !== j && !(rowKey(expected.values[j]) === rowKey(got.values[j] || []))) r.status = 'moved';
    });
  }

  const same = headers.same && !counts.extra && !counts.missing && !counts.differs && !counts.moved;
  return { headers, got: G, expected: E, counts, columns: !headers.same, caseOnly: caseOnly && !headers.same, same, width };
}

/** "2 rows missing, 1 extra row, 1 row with different values" */
export function diffSummary(d) {
  const parts = [];
  const n = (count, one, many) => `${count} ${count === 1 ? one : many}`;
  if (d.columns) parts.push(d.caseOnly ? 'column names differ in upper/lower case' : 'the columns differ');
  if (d.counts.missing) parts.push(n(d.counts.missing, 'row missing', 'rows missing'));
  if (d.counts.extra) parts.push(n(d.counts.extra, 'extra row', 'extra rows'));
  if (d.counts.differs) parts.push(n(d.counts.differs, 'row with different values', 'rows with different values'));
  if (d.counts.moved) parts.push(n(d.counts.moved, 'row out of order', 'rows out of order'));
  return parts.join(', ');
}
