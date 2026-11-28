// A stand-in for the judge's endpoints, used only when the page URL carries ?fixtures=1. It lets the workspace be
// built and looked at before /api/problem, /api/code, /api/run, /api/submit and /api/attempt answer. Every other
// path goes to js/api.js, which in fixtures mode answers the graph and trace endpoints from /static/fixtures/.
// Slugs: anything → the SQL sample (PostgreSQL or MySQL); two-sum → the DSA sample; a slug containing "cold" → a
// cold-tier problem; "nologin" → no LeetCode login; "mysqlonly" → a problem LeetCode offers in MySQL only
// (written in PostgreSQL by default, which runs here only: Run on LeetCode and Submit refuse it); "fresh" → no
// solution yet (the editor holds the starting snippet, which a change of dialect swaps); "missing" → 404; "solved" →
// the latest attempt that counts was accepted (a next problem is named); "noattempts" → nothing recorded yet.
// Grades: attempts carry grade / miss / graded / counts / help, POST /api/attempt/{id}/grade changes one, help is
// kept per slug as the workspace file's header would keep it.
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
const langsOf = (slug) => (slug.includes('mysqlonly') ? ['mysql'] : ['postgresql', 'mysql']);    // LeetCode's
const LOCAL_LANGS = ['postgresql', 'mysql'];                                                      // here: always both
const dialectOf = (slug) => dialects.get(slug) || LOCAL_LANGS[0];
const helps = new Map();                // slug → the help its (pretend) file records for the sitting
const grades = new Map();               // attempt id → {grade, miss, graded} changed here
const NEXT = { slug: 'two-sum-fixture', num: 1, title: 'Two Sum', diff: 'E', block: 'S3.2',
  why: 'It is the next learn problem of S3.2 · Keep every entity, this problem’s block, and you have not solved it yet.' };
const TURNS_ON = [
  { id: 'sql:S3.2/p1', block_id: 'sql:S3.2', code: 'S3.2', short: 'Keep every entity', label: 'p1', kind: 'axiom',
    text: 'A LEFT JOIN keeps every row of its left table, matched or not.', href: '#/sql/b/S3.2/p1' },
  { id: 'sql:S3.2/p3', block_id: 'sql:S3.2', code: 'S3.2', short: 'Keep every entity', label: 'p3', kind: 'trap',
    text: 'A condition on the right table in WHERE turns the LEFT JOIN back into an inner join.', href: '#/sql/b/S3.2/p3' },
  { id: 'sql:S1.3/p2', block_id: 'sql:S1.3', code: 'S1.3', short: 'NULL is unknown', label: 'p2', kind: 'derived',
    text: 'A missing match shows as NULL in every column of the other side.', href: '#/sql/b/S1.3/p2' },
];
const graded = (a) => ({ ...a, ...(grades.get(a.id) || {}) });
const RECORDED = (slug, verdict, counts, grade) => ({ grade, miss: '', graded: false, counts,
  help: counts && verdict === 'accepted' ? (helps.delete(slug), '') : helps.get(slug) || '',
  next: counts && verdict === 'accepted' ? NEXT : null });

const problems = {
  sql: (slug) => ({
    slug, num: 175, title: 'Combine Two Tables', diff: 'E', premium: 0, track: 'sql',
    lang: dialectOf(slug), langs: langsOf(slug), local_langs: LOCAL_LANGS,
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
    attempts: slug.includes('noattempts') ? [] : [
      ...(slug.includes('solved') ? [{ id: 41, ts: now() - 600, origin: 'submit', verdict: 'accepted', trace_id: null,
        counts: true, grade: 'self_fixed', miss: '', graded: false, help: '' }] : []),
      { id: 40, ts: now() - 3600, origin: 'run_local', verdict: 'wrong', trace_id: 12, counts: true, grade: 'fail',
        miss: '', graded: false, help: '' },
      { id: 31, ts: now() - 86400 * 3, origin: 'submit', verdict: 'accepted', trace_id: null, counts: true, grade: 'hint',
        miss: 'idea', graded: true, help: 'hint' },
      { id: 22, ts: now() - 86400 * 40, origin: 'legacy', verdict: 'wrong', trace_id: null, counts: true, grade: 'fail',
        miss: 'boundary', graded: true, help: '' },
    ].map(graded),
    login: slug.includes('nologin')
      ? { ok: false, user: '', why: 'No LeetCode login found. Sign in to leetcode.com in the lc app (lc login), then reload this page.' }
      : { ok: true, user: 'fixture-user', why: '' },
    help: helps.get(slug) || '', turns_on: TURNS_ON, next: slug.includes('solved') ? NEXT : null,
  }),
  dsa: (slug) => ({
    slug, num: 1, title: 'Two Sum', diff: 'E', premium: 0, track: 'dsa', lang: 'python3', langs: ['python3'],
    local_langs: ['python3'],
    url: `https://leetcode.com/problems/${slug}/`,
    content: DSA_STATEMENT,
    code: 'class Solution:\n    def twoSum(self, nums: List[int], target: int) -> List[int]:\n        seen = {}\n        for i, x in enumerate(nums):\n            if target - x in seen:\n                return [seen[target - x], i]\n            seen[x] = i\n',
    path: 'workspace/dsa/1. Two Sum.py',
    examples: [{ id: 3, input: ['[2,7,11,15]', '9'], expected: '[0,1]' }, { id: 4, input: ['[3,2,4]', '6'], expected: '[1,2]' }],
    blocks: { primary: null, requires: [] },
    attempts: [],
    login: { ok: true, user: 'fixture-user', why: '' },
    help: helps.get(slug) || '', turns_on: [], next: null,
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
      const regrade = path.match(/^\/api\/attempt\/(\d+)\/grade$/);
      if (regrade) {                    // as POST /api/attempt/{id}/grade (api/grades.py)
        await wait(250);
        if (!['clean', 'self_fixed', 'hint', 'fail'].includes(body.grade)) throw new HttpError(400, `Unknown grade '${body.grade}'.`);
        const id = Number(regrade[1]);
        grades.set(id, { grade: body.grade, miss: body.grade === 'clean' ? '' : body.miss || '', graded: true });
        return { attempt: { id, ...grades.get(id) },
          mastery: [{ block_id: 'sql:S3.2', state: body.grade === 'fail' ? 'weak' : 'shaky', p: 0.5, was: body.grade === 'fail' ? 'shaky' : 'weak' }] };
      }
      if (path !== '/api/run' && path !== '/api/submit' && path !== '/api/attempt') return real.post(path, body);
      const sql = trackOf(body.slug) === 'sql';
      const onLeetCode = path === '/api/submit' || (path === '/api/run' && body.where === 'leetcode');
      const lang = sql ? useDialect(body.slug, body.lang, onLeetCode) : 'python3';
      if (body.help) helps.set(body.slug, body.help);
      if (path === '/api/run') {
        await wait(body.where === 'leetcode' ? 1500 : 400);
        if (body.where === 'leetcode' && body.slug.includes('nologin')) {
          throw new HttpError(401, 'Your LeetCode session has expired. Sign in again in the lc app (lc login), then press Run on LeetCode once more.');
        }
        const run = sql ? sqlRun(body.code, body.where, lang) : { ...dsaRun(body.code, body.where), lang };
        const counts = run.verdict !== 'accepted';
        return { ...run, ...RECORDED(body.slug, run.verdict, counts, counts ? 'fail' : '') };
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
            mastery: [{ block_id: 'sql:S3.2', state: 'shaky', p: 0.58, was: 'weak' }],
            ...RECORDED(body.slug, 'accepted', true, helps.get(body.slug) ? 'hint' : 'clean') };
        }
        const failed = run.cases.find((c) => !c.pass);
        return { verdict: run.verdict, lang, message: run.verdict === 'error' ? 'Runtime Error' : 'Wrong Answer', lc_id: '1234568',
          runtime: '', memory: '', passed: 3, total: 14,
          failed_case: { input: failed.input, got: failed.got, expected: failed.expected },
          symptoms: run.symptoms, attempt_id: nextAttempt++, trace_id: 12, mastery: run.mastery,
          ...RECORDED(body.slug, run.verdict, true, 'fail') };
      }
      if (path === '/api/attempt') {
        await wait(200);
        if (!(body.minutes >= 0)) throw new HttpError(400, 'Minutes must be a number that is zero or more.');
        const verdict = body.verdict || (body.grade === 'fail' ? 'wrong' : 'accepted');
        return { attempt_id: nextAttempt++, trace_id: verdict === 'wrong' ? 12 : null,
          mastery: verdict === 'wrong' ? [{ block_id: 'sql:S3.2', state: 'weak', p: 0.3, was: 'shaky' }] : [],
          ...RECORDED(body.slug, verdict, true, body.grade || ''), miss: body.miss || '', graded: !!body.grade };
      }
      return real.post(path, body);
    },

    async put(path, body) {
      if (!path.startsWith('/api/code/')) return real.put(path, body);
      await wait(150);
      if (body.code.includes('FAILSAVE')) throw new HttpError(500, 'The workspace file could not be written.');
      const slug = decodeURIComponent(path.slice('/api/code/'.length));
      if (typeof body.help === 'string') {
        if (body.help) helps.set(slug, body.help);
        else helps.delete(slug);
      }
      const help = helps.get(slug) || '';
      if (trackOf(slug) !== 'sql') return { ok: true, path: 'workspace/dsa/1. Two Sum.py', lang: 'python3', code: body.code, help };
      const before = dialectOf(slug);
      const lang = useDialect(slug, body.lang);
      // As judge.save: a change of dialect swaps LeetCode's untouched snippet for the other dialect's.
      const untouched = Object.values(SNIPPET).some((s) => s.trim() === body.code.trim()) || !body.code.trim();
      const code = lang !== before && untouched ? SNIPPET[lang] : body.code;
      return { ok: true, path: 'workspace/sql/175. Combine Two Tables.sql', lang, code, help };
    },
  };
}

/** The dialect a request is in (as judge.language): the one asked for, else the file's; refused when it cannot be
 * written here, or, on LeetCode, when LeetCode does not accept it. */
function useDialect(slug, asked, onLeetCode = false) {
  if (asked && !LOCAL_LANGS.includes(asked)) {
    throw new HttpError(400,
      `This problem cannot be written in '${asked}' here; it is written in ${LOCAL_LANGS.join(' or ')}.`);
  }
  const lang = asked || dialectOf(slug);
  if (onLeetCode && !langsOf(slug).includes(lang)) {
    throw new HttpError(400, 'LeetCode has no PostgreSQL judge for this problem, so PostgreSQL code runs here only; '
      + 'switch to MySQL to run it on LeetCode or submit it.');
  }
  if (asked) dialects.set(slug, asked);
  return lang;
}
