// A stand-in for the judge's endpoints, used only when the page URL carries ?fixtures=1. It lets the workspace be
// built and looked at before /api/problem, /api/code, /api/run, /api/submit and /api/attempt answer. Every other
// path goes to js/api.js, which in fixtures mode answers the graph and trace endpoints from /static/fixtures/.
// Slugs: anything → the SQL sample (PostgreSQL or MySQL); two-sum → the DSA sample; a slug containing "cold" → a
// cold-tier problem; "nologin" → no LeetCode login; "mysqlonly" → a problem LeetCode offers in MySQL only; "fresh"
// → no solution yet (the editor holds LeetCode's snippet, which a change of dialect swaps); "missing" → 404.
// The statements below are placeholders written for this file; they are not LeetCode's text. The payload shapes
// follow docs/CONTRACT.md §4. The statement deliberately carries markup the sanitiser has to remove.

const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const now = () => Date.now() / 1000;

class HttpError extends Error {
  constructor(status, message) {
    super(message);
    this.status = status;
  }
}

const SQL_INPUT = {
  headers: { Person: ['personId', 'lastName', 'firstName'], Address: ['addressId', 'personId', 'city', 'state'] },
  rows: {
    Person: [[1, 'Wang', 'Allen'], [2, 'Alice', 'Bob'], [3, 'Lind', 'Cara']],
    Address: [[1, 2, 'New York City', 'New York'], [2, 5, 'Leetcode', 'California']],
  },
};
const SQL_EXPECTED = {
  headers: ['firstName', 'lastName', 'city', 'state'],
  values: [['Allen', 'Wang', null, null], ['Bob', 'Alice', 'New York City', 'New York'], ['Cara', 'Lind', null, null]],
};
const SQL_INPUT_2 = {
  headers: SQL_INPUT.headers,
  rows: { Person: [[7, 'Okafor', 'Dee']], Address: [] },
};

const SQL_STATEMENT = `
<p><strong>Placeholder statement</strong> (fixtures mode). Two tables: <code>Person</code> and <code>Address</code>.</p>
<pre>
Person(personId, lastName, firstName)
Address(addressId, personId, city, state)
</pre>
<p>Report the first name, last name, city and state of <em>every</em> person. A person with no address still gets
a row; the missing fields are <code>null</code>. Any row order is accepted.</p>
<h3>Things the sanitiser must cope with</h3>
<ul>
  <li onclick="window.__xss = 'li'">A list item with an <u>inline handler</u> and x<sup>2</sup>, a<sub>i</sub>.</li>
  <li><a href="https://leetcode.com/problemset/database/" class="x" style="color:red">an https link</a>,
      <a href="javascript:window.__xss='a'">a script link</a>, <a href="/problems/combine-two-tables/">a relative link</a></li>
</ul>
<script>window.__xss = 'script'</script>
<img src="x" onerror="window.__xss = 'img'" alt="broken">
<iframe src="https://example.com"></iframe>
<style>body { display: none }</style>
<table border="1"><thead><tr><th colspan="2" style="background:red">key</th><th>value</th></tr></thead>
<tbody><tr><td>a</td><td>b</td><td rowspan="1" onmouseover="window.__xss='td'">c</td></tr></tbody></table>
<p><font color="red">Text inside an unknown tag stays</font>, the tag goes.</p>
`;

const DSA_STATEMENT = `
<p><strong>Placeholder statement</strong> (fixtures mode). Given a list of integers <code>nums</code> and an integer
<code>target</code>, return the indices of the two numbers that add up to <code>target</code>.</p>
<pre>
Input: nums = [2,7,11,15], target = 9
Output: [0,1]
</pre>
`;

const SNIPPET = {
  postgresql: '-- Write your PostgreSQL query statement below\n',
  mysql: '# Write your MySQL query statement below\n',
};
const SOLUTION = 'select firstName, lastName, city, state\nfrom Person p\njoin Address a on a.personId = p.personId\n';
const dialects = new Map();             // slug → the dialect its (pretend) file is in
const langsOf = (slug) => (slug.includes('mysqlonly') ? ['mysql'] : ['postgresql', 'mysql']);
const dialectOf = (slug) => dialects.get(slug) || langsOf(slug)[0];

const problems = {
  sql: (slug) => ({
    slug, num: 175, title: 'Combine Two Tables', diff: 'E', premium: 0, track: 'sql',
    lang: dialectOf(slug), langs: langsOf(slug),
    url: `https://leetcode.com/problems/${slug}/`,
    content: SQL_STATEMENT,
    code: SNIPPET[dialectOf(slug)] + (slug.includes('fresh') ? '' : SOLUTION),
    path: 'workspace/sql/175. Combine Two Tables.sql',
    examples: [{ id: 17, input: SQL_INPUT, expected: SQL_EXPECTED }, { id: 18, input: SQL_INPUT_2, expected: null }],
    blocks: {
      primary: { id: 'sql:S3.2', code: 'S3.2', short: 'Keep every entity',
        name: 'Population-preserving LEFT JOIN: keep every entity, count its matches',
        tier: slug.includes('cold') ? 'cold' : 'learn',
        cue: 'The statement says every person is reported, including those with nothing on the other side.',
        trap: 'An inner join silently drops the people without an address.' },
      requires: [{ id: 'sql:S3.1', code: 'S3.1', short: 'Inner join', name: 'Inner join: pairs that satisfy the condition' },
        { id: 'sql:S1.3', code: 'S1.3', short: 'NULL is unknown', name: 'NULL: three-valued logic' }],
    },
    attempts: [
      { id: 40, ts: now() - 3600, origin: 'run_local', verdict: 'wrong', trace_id: 12 },
      { id: 31, ts: now() - 86400 * 3, origin: 'submit', verdict: 'accepted', trace_id: null },
      { id: 22, ts: now() - 86400 * 40, origin: 'legacy', verdict: 'wrong', trace_id: null },
    ],
    login: slug.includes('nologin')
      ? { ok: false, user: '', why: 'No LeetCode login found. Sign in to leetcode.com in the lc app (lc login), then reload this page.' }
      : { ok: true, user: 'fixture-user', why: '' },
  }),
  dsa: (slug) => ({
    slug, num: 1, title: 'Two Sum', diff: 'E', premium: 0, track: 'dsa', lang: 'python3', langs: ['python3'],
    url: `https://leetcode.com/problems/${slug}/`,
    content: DSA_STATEMENT,
    code: 'class Solution:\n    def twoSum(self, nums: List[int], target: int) -> List[int]:\n        seen = {}\n        for i, x in enumerate(nums):\n            if target - x in seen:\n                return [seen[target - x], i]\n            seen[x] = i\n',
    path: 'workspace/dsa/1. Two Sum.py',
    examples: [{ id: 3, input: ['[2,7,11,15]', '9'], expected: '[0,1]' }, { id: 4, input: ['[3,2,4]', '6'], expected: '[1,2]' }],
    blocks: { primary: null, requires: [] },
    attempts: [],
    login: { ok: true, user: 'fixture-user', why: '' },
  }),
};

const trackOf = (slug) => (slug.startsWith('two-sum') ? 'dsa' : 'sql');
let nextAttempt = 100;

const SYNTAX_ERROR = {
  postgresql: 'syntax error at or near "selec"\nLINE 1: selec firstName, lastName, city, state\n        ^',
  mysql: "You have an error in your SQL syntax; check the manual that corresponds to your MySQL server version for the right syntax to use near 'selec' at line 1",
};

function sqlRun(code, where, lang) {
  const text = code.toLowerCase();
  if (/\bselec\b|;;/.test(text) || !text.includes('select')) {
    return {
      verdict: 'error', where, lang,
      cases: [{ id: 17, pass: false, input: SQL_INPUT, got: null, expected: SQL_EXPECTED, error: SYNTAX_ERROR[lang] }],
      symptoms: ['syntax_error'], message: SYNTAX_ERROR[lang],
      attempt_id: nextAttempt++, trace_id: 12,
      mastery: [],
    };
  }
  if (text.includes('left join')) {
    return {
      verdict: 'accepted', where, lang,
      cases: [{ id: 17, pass: true, input: SQL_INPUT, got: SQL_EXPECTED, expected: SQL_EXPECTED, error: '' },
        { id: 18, pass: true, input: SQL_INPUT_2, got: { headers: SQL_EXPECTED.headers, values: [['Dee', 'Okafor', null, null]] }, expected: null, error: '' }],
      symptoms: [], message: '2 of 2 examples passed',
      attempt_id: nextAttempt++, trace_id: null, mastery: [],
    };
  }
  // An inner join: one row survives; add an extra row and a differing cell so every mark shows.
  return {
    verdict: 'wrong', where, lang,
    cases: [{ id: 17, pass: false, input: SQL_INPUT, expected: SQL_EXPECTED, error: '',
      got: { headers: SQL_EXPECTED.headers,
        values: [['Bob', 'Alice', 'New York', 'New York'], ['Zed', 'Nobody', 'Leetcode', 'California'], ['Cara', 'Lind', null, null]] } },
    { id: 18, pass: true, input: SQL_INPUT_2, got: { headers: SQL_EXPECTED.headers, values: [] }, expected: null, error: '' }],
    symptoms: ['missing_rows', 'extra_rows', 'wrong_values'], message: '1 of 2 examples failed',
    attempt_id: nextAttempt++, trace_id: 12,
    mastery: [{ block_id: 'sql:S3.2', state: 'weak', p: 0.31, was: 'shaky' }, { block_id: 'sql:S3.1', state: 'solid', p: 0.8, was: 'solid' }],
  };
}

function dsaRun(code, where) {
  if (code.includes('raise') || code.includes('1/0')) {
    return {
      verdict: 'error', where,
      cases: [{ id: 3, pass: false, input: ['[2,7,11,15]', '9'], got: null, expected: '[0,1]', stdout: 'i=0 x=2\n',
        error: 'Traceback (most recent call last):\n  File "solution.py", line 5, in twoSum\nZeroDivisionError: division by zero' }],
      symptoms: ['runtime_error'], message: 'An exception on example 1', attempt_id: nextAttempt++, trace_id: null, mastery: [],
    };
  }
  const ok = code.includes('seen');
  return {
    verdict: ok ? 'accepted' : 'wrong', where,
    cases: [{ id: 3, pass: true, input: ['[2,7,11,15]', '9'], got: '[0,1]', expected: '[0,1]', error: '' },
      { id: 4, pass: ok, input: ['[3,2,4]', '6'], got: ok ? '[1,2]' : '[0,0]', expected: '[1,2]', error: '', stdout: ok ? '' : 'trying 3 + 3\n' }],
    symptoms: ok ? [] : ['wrong_answer'], message: ok ? '2 of 2 examples passed' : '1 of 2 examples failed',
    attempt_id: nextAttempt++, trace_id: null, mastery: [],
  };
}

export function withFixtures(real) {
  return {
    async get(path) {
      const m = path.match(/^\/api\/problem\/([^/?]+)/);
      if (!m) return real.get(path);
      await wait(120);
      const slug = decodeURIComponent(m[1]);
      if (slug === 'missing') throw new HttpError(404, 'LeetCode has no problem with the slug "missing".');
      return problems[trackOf(slug)](slug);
    },

    async post(path, body) {
      if (path !== '/api/run' && path !== '/api/submit' && path !== '/api/attempt') return real.post(path, body);
      const sql = trackOf(body.slug) === 'sql';
      const lang = sql ? useDialect(body.slug, body.lang) : 'python3';
      if (path === '/api/run') {
        await wait(body.where === 'leetcode' ? 1500 : 400);
        if (body.where === 'leetcode' && body.slug.includes('nologin')) {
          throw new HttpError(401, 'Your LeetCode session has expired. Sign in again in the lc app (lc login), then press Run on LeetCode once more.');
        }
        return sql ? sqlRun(body.code, body.where, lang) : { ...dsaRun(body.code, body.where), lang };
      }
      if (path === '/api/submit') {
        await wait(1800);
        if (body.slug.includes('nologin')) {
          throw new HttpError(401, 'Your LeetCode session has expired. Sign in again in the lc app (lc login), then press Submit once more.');
        }
        const run = sql ? sqlRun(body.code, 'leetcode', lang) : dsaRun(body.code, 'leetcode');
        if (run.verdict === 'accepted') {
          return { verdict: 'accepted', lang, message: 'Accepted', lc_id: '1234567', runtime: '312 ms', memory: '0 MB',
            passed: 14, total: 14, failed_case: null, symptoms: [], attempt_id: nextAttempt++, trace_id: null,
            mastery: [{ block_id: 'sql:S3.2', state: 'shaky', p: 0.58, was: 'weak' }] };
        }
        const failed = run.cases.find((c) => !c.pass);
        return { verdict: run.verdict, lang, message: run.verdict === 'error' ? 'Runtime Error' : 'Wrong Answer', lc_id: '1234568',
          runtime: '', memory: '', passed: 3, total: 14,
          failed_case: { input: failed.input, got: failed.got, expected: failed.expected },
          symptoms: run.symptoms, attempt_id: nextAttempt++, trace_id: 12, mastery: run.mastery };
      }
      if (path === '/api/attempt') {
        await wait(200);
        if (!(body.minutes >= 0)) throw new HttpError(400, 'Minutes must be a number that is zero or more.');
        return { attempt_id: nextAttempt++, trace_id: body.verdict === 'wrong' ? 12 : null,
          mastery: body.verdict === 'wrong' ? [{ block_id: 'sql:S3.2', state: 'weak', p: 0.3, was: 'shaky' }] : [] };
      }
      return real.post(path, body);
    },

    async put(path, body) {
      if (!path.startsWith('/api/code/')) return real.put(path, body);
      await wait(150);
      if (body.code.includes('FAILSAVE')) throw new HttpError(500, 'The workspace file could not be written.');
      const slug = decodeURIComponent(path.slice('/api/code/'.length));
      if (trackOf(slug) !== 'sql') return { ok: true, path: 'workspace/dsa/1. Two Sum.py', lang: 'python3', code: body.code };
      const before = dialectOf(slug);
      const lang = useDialect(slug, body.lang);
      // As judge.save: a change of dialect swaps LeetCode's untouched snippet for the other dialect's.
      const untouched = Object.values(SNIPPET).some((s) => s.trim() === body.code.trim()) || !body.code.trim();
      const code = lang !== before && untouched ? SNIPPET[lang] : body.code;
      return { ok: true, path: 'workspace/sql/175. Combine Two Tables.sql', lang, code };
    },
  };
}

/** The dialect a request is in (as judge.language): the one asked for, else the file's; refused when not offered. */
function useDialect(slug, asked) {
  if (!asked) return dialectOf(slug);
  if (!langsOf(slug).includes(asked)) {
    throw new HttpError(400, `LeetCode does not offer '${asked}' for this problem; it is written in ${langsOf(slug).join(' or ')}.`);
  }
  dialects.set(slug, asked);
  return asked;
}
