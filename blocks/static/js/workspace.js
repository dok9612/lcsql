/* workspace.js: the page for one problem (#/p/<slug>): statement, editor, run / submit, results, trace.
 *
 *   const { mount } = await import('./workspace.js');
 *   const handle = mount(containerEl, slug, { onAttempt(result), openTrace(traceId), openBlock(globalBlockId) });
 *   handle.unmount();
 *
 * mount() fills containerEl and returns at once; the problem loads in the background. unmount() saves unsaved code,
 * removes every listener and empties the container. With ?fixtures=1 in the page URL the judge's endpoints are
 * answered by js/workspace-fixtures.js instead of the server.
 *
 * Helpers: workspace-editor.js (CodeMirror from static/vendor/, textarea fallback), workspace-sanitize.js (the
 * statement's HTML), workspace-diff.js (table comparison), workspace-results.js, workspace-trace.js, workspace-dom.js.
 *
 * A SQL problem is written in one of the dialects LeetCode offers for it (`langs` from /api/problem, PostgreSQL
 * first): the header holds a PostgreSQL | MySQL switch, or says "MySQL only". A switch is stored at once through
 * PUT /api/code {code, lang}, which also swaps LeetCode's starting snippet for the other dialect's when the code
 * is still that snippet; the editor's highlighting follows. Every save, run and submit sends the dialect.
 */

import { api as realApi } from './api.js';
import { el, toast, stateDot, ago, announce } from './ui.js';
import { clear, fullTime, store, isMac } from './workspace-dom.js';
import { sanitizeInto, httpsUrl } from './workspace-sanitize.js';
import { createEditor } from './workspace-editor.js';
import { resultView, verdictLabel } from './workspace-results.js';
import { traceCard } from './workspace-trace.js';

const FIXTURES = /[?&]fixtures(=|&|$)/.test(location.search) || /[?&]fixtures(=|&|$)/.test(location.hash);
const CSS_URL = new URL('../workspace.css', import.meta.url).href;
const SPLIT_KEY = 'blocks.workspace.split';
const TIMER_KEY = 'blocks.workspace.timer';
const SAVE_DELAY = 900;

const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const ORIGIN = { run_local: 'local run', run_leetcode: 'LeetCode run', submit: 'submit', manual: 'logged by hand', legacy: 'imported' };
const TIER = { learn: 'learn', practice: 'practice', cold: 'cold test' };
const DIALECT = { postgresql: 'PostgreSQL', mysql: 'MySQL' };
const KEYS = isMac ? { run: "⌘'", submit: '⌘↵', aria: 'Meta' } : { run: "Ctrl+'", submit: 'Ctrl+Enter', aria: 'Control' };

let apiReady = null;
function getApi() {
  apiReady ??= FIXTURES
    ? import('./workspace-fixtures.js').then((m) => m.withFixtures(realApi))
    : Promise.resolve(realApi);
  return apiReady;
}

function ensureCss() {
  // The map page may already have added the link; either way, wait until the sheet is there (or failed).
  let link = document.querySelector('link[rel="stylesheet"][href$="workspace.css"]');
  if (link && link.sheet) return Promise.resolve();
  const fresh = !link;
  if (fresh) link = el('link', { rel: 'stylesheet', href: CSS_URL });
  const loaded = new Promise((resolve) => {
    link.addEventListener('load', resolve, { once: true });
    link.addEventListener('error', resolve, { once: true });
    setTimeout(resolve, 3000);
  });
  if (fresh) document.head.append(link);
  return loaded;
}

// The symptom vocabulary of a track ({tag: sentence}), from /api/graph, fetched once per track. A tag the track
// does not describe falls back to the sentence docs/CONTRACT.md §6 gives it.
const CONTRACT_SYMPTOMS = {
  sql: {
    missing_rows: 'fewer rows than expected (entities with no match, or zero-count groups, dropped)',
    extra_rows: 'more distinct rows than expected (a filter is too loose or missing)',
    duplicate_rows: 'a correct row repeated (fan-out, or a missing DISTINCT / GROUP BY)',
    inflated_aggregate: 'right rows, but a count or sum is larger than expected (a join multiplied rows before aggregating)',
    wrong_values: 'right rows and shape, a value differs for another reason',
    null_vs_value: 'NULL where a value (often 0) is expected, or the reverse',
    rounding: 'values differ only in decimals or precision (ROUND, integer division)',
    wrong_order: 'the right rows in the wrong order, on a problem that fixes the order',
    wrong_columns: 'column names, count or order differ from the expected header',
    empty_result: 'no rows where rows (or one NULL row) are expected',
    syntax_error: 'the query did not parse',
    runtime_error: 'it parsed but failed: unknown column or function, invalid use of an aggregate or window',
    time_limit: 'too slow',
  },
  dsa: {
    wrong_answer: 'a wrong result on some case',
    edge_empty: 'wrong or crashing on an empty, single-element or minimal input',
    time_limit: 'too slow: the complexity is too high',
    memory_limit: 'too much memory',
    runtime_error: 'an exception: index, key, recursion depth, type',
    syntax_error: 'it did not parse',
  },
};
const vocabularies = new Map();
function vocabulary(api, track) {
  if (!vocabularies.has(track)) {
    const fallback = CONTRACT_SYMPTOMS[track] || {};
    vocabularies.set(track, api.get(`/api/graph?track=${encodeURIComponent(track)}`)
      .then((graph) => ({ ...fallback, ...((graph && graph.track && graph.track.symptoms) || {}) }))
      .catch(() => {
        vocabularies.delete(track);       // ask the server again next time
        return fallback;
      }));
  }
  return vocabularies.get(track);
}

const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));

export function mount(container, slug, hooks = {}) {
  const ws = new Workspace(container, slug, hooks);
  ws.start();
  return { unmount: () => ws.destroy() };
}

class Workspace {
  constructor(container, slug, hooks) {
    this.container = container;
    this.slug = slug;
    this.hooks = hooks;
    this.alive = true;
    this.api = null;
    this.problem = null;
    this.lang = null;               // the solution's language: the SQL dialect of its file, or python3
    this.langs = [];                // the languages LeetCode offers for the problem
    this.switching = false;         // a change of dialect is being stored
    this.quiet = false;             // the page, not the learner, is replacing the editor's text
    this.dialectInputs = [];
    this.editor = null;
    this.pending = null;            // 'local' | 'leetcode' | 'submit' while a request is out
    this.dirty = false;             // the editor holds code the server has not stored
    this.saving = null;             // the PUT in flight, if any
    this.saveTimer = 0;
    this.attempts = [];
    this.revealed = false;
    this.card = null;
    this.last = null;               // {result, kind} on show, to draw it again
    this.revealButton = null;
    this.abort = new AbortController();
    this.split = { left: 44, editor: 46, ...store.get(SPLIT_KEY, {}) };
    this.timer = { ms: 0, since: 0, paused: false, tick: 0 };
  }

  // ── life cycle ───────────────────────────────────────────────────────────────────────────────────────────

  async start() {
    this.root = el('div.ws', { 'aria-busy': 'true' }, el('p.ws-loading', { role: 'status' }, 'Loading the problem…'));
    clear(this.container).append(this.root);
    try {
      const [api] = await Promise.all([getApi(), ensureCss()]);
      this.api = api;
      if (!this.alive) return;
      const problem = await api.get(`/api/problem/${encodeURIComponent(this.slug)}`);
      if (!this.alive) return;
      this.problem = problem;
      this.lang = problem.lang || (problem.track === 'sql' ? 'mysql' : 'python3');
      this.langs = Array.isArray(problem.langs) && problem.langs.length ? problem.langs : [this.lang];
      this.attempts = [...(problem.attempts || [])].sort((a, b) => b.ts - a.ts);
      vocabulary(api, problem.track);
      await this.render();
    } catch (error) {
      if (this.alive) this.renderFailure(error);
    }
  }

  renderFailure(error) {
    this.root.removeAttribute('aria-busy');
    clear(this.root).append(el('div.ws-failure', { role: 'alert' },
      el('h1', error.status === 404 ? 'No such problem' : 'The problem could not be loaded'),
      el('p', error.message),
      el('p', el('code', this.slug)),
      el('div',
        el('button.btn', { type: 'button', onclick: () => this.start() }, 'Try again'))));
  }

  destroy() {
    if (!this.alive) return;
    this.alive = false;
    this.abort.abort();
    clearTimeout(this.saveTimer);
    clearInterval(this.timer.tick);
    this.pauseTimer();
    this.persistTimer();
    if (this.card && this.card.stop) this.card.stop();
    if (this.editor) {
      const title = this.problem ? this.problem.title : this.slug;
      if (this.dirty) {
        const body = this.codeBody(this.editor.getValue());
        const put = () => this.api.put(`/api/code/${encodeURIComponent(this.slug)}`, body).catch((error) => {
          toast(`Your last edits to ${title} were not saved: ${error.message}`, { action: 'Try again', onAction: put, kind: 'error' });
        });
        put();
      }
      this.editor.destroy();
      this.editor = null;
    }
    clear(this.container);
  }

  // ── layout ───────────────────────────────────────────────────────────────────────────────────────────────

  async render() {
    const p = this.problem;
    const signal = this.abort.signal;
    this.root.removeAttribute('aria-busy');
    this.root.dataset.track = p.track;

    // left: statement / attempts
    this.statement = el('div.ws-statement', { role: 'tabpanel', id: 'ws-panel-statement', 'aria-labelledby': 'ws-tab-statement', tabindex: '0' });
    sanitizeInto(this.statement, p.content || '');
    if (!this.statement.childNodes.length) {
      this.statement.append(el('p.empty', p.premium
        ? 'This is a premium problem and its statement is not stored. Open it on LeetCode.'
        : 'No statement is stored for this problem. Open it on LeetCode.'));
    }
    this.attemptsPanel = el('div.ws-attempts', { role: 'tabpanel', id: 'ws-panel-attempts', 'aria-labelledby': 'ws-tab-attempts', tabindex: '0', hidden: true });
    this.attemptsCount = el('span.mono');
    const tabs = [
      el('button', { type: 'button', role: 'tab', id: 'ws-tab-statement', 'aria-controls': 'ws-panel-statement', 'aria-selected': 'true' }, 'Statement'),
      el('button', { type: 'button', role: 'tab', id: 'ws-tab-attempts', 'aria-controls': 'ws-panel-attempts', 'aria-selected': 'false', tabindex: '-1' }, 'Attempts', this.attemptsCount),
    ];
    const panels = [this.statement, this.attemptsPanel];
    const select = (i, focus) => {
      tabs.forEach((tab, k) => {
        tab.setAttribute('aria-selected', String(k === i));
        tab.tabIndex = k === i ? 0 : -1;
        panels[k].hidden = k !== i;
      });
      if (focus) tabs[i].focus();
    };
    tabs.forEach((tab, i) => {
      tab.addEventListener('click', () => select(i));
      tab.addEventListener('keydown', (e) => {
        if (e.key === 'ArrowRight' || e.key === 'ArrowLeft') {
          e.preventDefault();
          select((i + (e.key === 'ArrowRight' ? 1 : tabs.length - 1)) % tabs.length, true);
        }
      });
    });
    const left = el('section.ws-left', { 'aria-label': 'Problem' },
      el('div.tabs', { role: 'tablist', 'aria-label': 'Problem' }, tabs),
      this.statement, this.attemptsPanel);

    // right: editor, actions, results
    this.editorHost = el('div.ws-editor');
    this.results = el('div.ws-results', { role: 'region', 'aria-label': 'Results', tabindex: '0' },
      el('p.empty', `Run your code to see how it does on the examples. ${KEYS.run} runs it here, ${KEYS.submit} submits it to LeetCode.`));
    const right = el('section.ws-right', { 'aria-label': 'Solution' },
      this.editorHost,
      el('p.sr-only', { id: 'ws-editor-hint' }, 'Tab indents. Press Escape, then Tab, to leave the editor.'),
      this.rowResizer = this.makeResizer('editor'),
      this.buildActions(),
      this.results);

    this.body = el('div.ws-body', left, this.colResizer = this.makeResizer('left'), right);
    clear(this.root).append(this.buildHeader(), this.body);
    this.applySplit();
    this.renderAttempts();

    // editor
    const editor = await createEditor(this.editorHost, {
      lang: this.editorLang(),
      doc: p.code || '',
      label: this.editorLabel(),
      onChange: () => this.onEdit(),
    });
    if (!this.alive) {
      editor.destroy();
      return;
    }
    this.editor = editor;
    if (editor.kind === 'textarea') this.setSaveState('note', 'Plain editor: the code editor could not be loaded.');

    // global listeners, all removed by abort()
    document.addEventListener('keydown', (e) => this.onKey(e), { capture: true, signal });
    document.addEventListener('visibilitychange', () => this.onVisibility(), { signal });
    window.addEventListener('beforeunload', (e) => this.onBeforeUnload(e), { signal });
    window.addEventListener('pagehide', () => this.persistTimer(), { signal });
    this.startTimer();
  }

  buildHeader() {
    const p = this.problem;
    const url = httpsUrl(p.url);
    this.loginLine = el('p.ws-login');
    this.setLogin(p.login);
    this.timerButton = el('button.btn.ghost.small.ws-timer', {
      type: 'button', 'aria-pressed': 'false', title: 'Time on this problem; it stops while the tab is hidden. Press to pause or resume.',
      onclick: () => this.toggleTimer(),
    });
    return el('header.ws-head',
      el('div.ws-title',
        el('h1', p.num ? el('span.mono.ws-num', `${p.num}.`) : null, ' ', p.title || p.slug),
        el('span.tag.ws-diff', { dataset: { diff: p.diff } }, DIFF[p.diff] || p.diff || ''),
        p.premium ? el('span.tag', 'Premium') : null,
        url ? el('a.ws-lc', { href: url, target: '_blank', rel: 'noopener noreferrer' },
          'LeetCode', el('span', { 'aria-hidden': 'true' }, ' ↗'), el('span.sr-only', ' (opens in a new tab)')) : null,
        el('span.ws-head-end', this.buildDialect(), this.timerButton)),
      this.buildDialectNote(),
      this.buildBlocks(),
      this.loginLine);
  }

  // ── the SQL dialect ──────────────────────────────────────────────────────────────────────────────────────

  isSql() {
    return this.problem.track === 'sql';
  }

  offeredDialects() {
    return this.isSql() ? this.langs.filter((lang) => DIALECT[lang]) : [];
  }

  editorLang() {
    if (!this.isSql()) return 'python3';
    return DIALECT[this.lang] ? this.lang : 'mysql';
  }

  editorLabel() {
    return `Your ${this.isSql() ? DIALECT[this.lang] || 'SQL' : 'Python'} solution`;
  }

  /** The body of PUT /api/code: SQL code travels with its dialect. */
  codeBody(code) {
    return this.isSql() ? { code, lang: this.lang } : { code };
  }

  buildDialect() {
    const offered = this.offeredDialects();
    if (!this.isSql()) return null;
    if (offered.length < 2) {
      return el('span.tag.ws-dialect-only', `${DIALECT[this.lang] || this.lang} only`);
    }
    this.dialectInputs = offered.map((lang) => el('input', {
      type: 'radio', name: 'ws-dialect', value: lang, checked: lang === this.lang,
    }));
    const group = el('div.ws-dialect', { role: 'radiogroup', 'aria-label': 'SQL dialect' },
      offered.map((lang, i) => el('label', this.dialectInputs[i], el('span', DIALECT[lang]))));
    group.addEventListener('change', (e) => {
      if (e.target instanceof HTMLInputElement && e.target.name === 'ws-dialect' && e.target.checked) {
        this.switchLang(e.target.value);
      }
    });
    return group;
  }

  buildDialectNote() {
    const offered = this.offeredDialects();
    if (offered.length !== 1 || offered[0] !== 'mysql') return null;
    return el('p.ws-dialect-note',
      'LeetCode offers this problem in MySQL only, so it is written in MySQL here. Run checks it on a MySQL-to-SQLite ',
      'translation; Run on LeetCode and Submit use LeetCode\'s own MySQL.');
  }

  showDialect() {
    for (const input of this.dialectInputs) input.checked = input.value === this.lang;
  }

  enableDialect() {
    for (const input of this.dialectInputs) input.disabled = !!this.pending || this.switching;
  }

  /** Writes the code in another dialect: stores the choice (and the code) now, then highlights the new dialect. */
  async switchLang(next) {
    if (!this.editor || next === this.lang || !DIALECT[next] || this.pending || this.switching) {
      this.showDialect();
      return;
    }
    const previous = this.lang;
    let finished = null;
    this.switched = new Promise((resolve) => { finished = resolve; });     // save() waits for it
    this.switching = true;
    this.enableDialect();
    clearTimeout(this.saveTimer);
    let sent = '';
    let answer = null;
    try {
      if (this.saving) await this.saving;
      sent = this.editor.getValue();
      this.setSaveState('saving');
      answer = await this.api.put(`/api/code/${encodeURIComponent(this.slug)}`, { code: sent, lang: next });
    } catch (error) {
      if (!this.alive) return;
      this.lang = previous;
      this.showDialect();
      this.setSaveState(this.dirty ? 'unsaved' : 'saved');
      if (this.dirty) this.saveTimer = setTimeout(() => this.save(), SAVE_DELAY);
      toast(`The dialect was not changed: ${error.message}`, { kind: 'error' });
      return;
    } finally {
      this.switching = false;
      finished();
      if (this.alive) this.enableDialect();
    }
    if (!this.alive) return;
    this.lang = DIALECT[answer && answer.lang] ? answer.lang : next;
    this.problem.lang = this.lang;
    const swapped = !!answer && typeof answer.code === 'string' && answer.code !== sent;
    if (this.editor.getValue() === sent) {           // nothing typed while the change was stored
      if (swapped) {
        this.quiet = true;
        try {
          this.editor.setValue(answer.code);
        } finally {
          this.quiet = false;
        }
      }
      this.dirty = false;
      this.setSaveState('saved', answer && answer.path ? answer.path : '');
    }
    this.editor.setLang(this.editorLang(), this.editorLabel());
    this.showDialect();
    const name = DIALECT[this.lang];
    toast(swapped ? `Now in ${name}: the editor holds LeetCode's ${name} starting code.`
      : `Now in ${name}. Your code was kept as it is; make sure it is valid ${name}.`);
  }

  setLogin(login) {
    const ok = !!(login && login.ok);
    this.loginLine.dataset.ok = String(ok);
    clear(this.loginLine).append(...(ok
      ? ['Submitting as ', el('strong', login.user || 'your LeetCode account')]
      : [el('strong', 'LeetCode login needed. '), (login && login.why) || 'Running on LeetCode and submitting need your login.',
        ' Local runs still work.']));
  }

  buildBlocks() {
    const p = this.problem;
    const blocks = p.blocks || {};
    const primary = blocks.primary || null;
    const requires = blocks.requires || [];
    const row = el('div.ws-blocks');
    if (!primary && !requires.length) {
      row.append(el('span.ws-note', 'Not placed in the curriculum yet: no block is attached to this problem.'));
      return row;
    }
    const chip = (b, isPrimary) => el('button.chip.ws-block', {
      type: 'button', class: isPrimary ? 'primary' : null, title: b.name || b.short || b.code,
      onclick: () => this.openBlock(b.id),
    }, el('b.mono', b.code), el('span', b.short || b.name || ''));

    const list = el('div.ws-block-list', { id: 'ws-block-list' });
    if (primary) {
      list.append(el('span.ws-block-label', 'Block'), chip(primary, true));
      if (primary.tier) list.append(el('span.tag', TIER[primary.tier] || primary.tier));
    }
    if (requires.length) list.append(el('span.ws-block-label', 'also uses'), ...requires.map((b) => chip(b, false)));
    if (primary && (primary.cue || primary.trap)) {
      list.append(el('details.ws-cue',
        el('summary', 'Cue and trap'),
        el('div.ws-cue-body',
          primary.cue ? el('p', el('strong', 'Cue: '), primary.cue) : null,
          primary.trap ? el('p', el('strong', 'Trap: '), primary.trap) : null)));
    }

    const cold = primary && primary.tier === 'cold';
    if (cold && !this.revealed) {
      list.hidden = true;
      const button = el('button.btn.small', {
        type: 'button', 'aria-expanded': 'false', 'aria-controls': 'ws-block-list',
        onclick: () => {
          this.revealed = true;
          list.hidden = false;
          note.remove();
          button.remove();
          list.querySelector('button')?.focus();
          if (this.last) this.showResult(this.last.result, this.last.kind);     // the trace it was holding back
        },
      }, 'Reveal the blocks');
      const note = el('span.ws-note', el('span.tag', 'cold test'), ' The blocks are hidden so that nothing names the technique.');
      row.append(note, button);
      this.revealButton = button;
    }
    row.append(list);
    return row;
  }

  buildActions() {
    const button = (kind, label, keys, cls) => el(`button.btn${cls || ''}`, {
      type: 'button', dataset: { kind }, 'aria-keyshortcuts': keys ? keys.aria : null, onclick: () => this.act(kind),
    }, el('span.ws-btn-label', label), keys ? el('kbd', keys.text) : null);
    this.buttons = {
      local: button('local', 'Run', { text: KEYS.run, aria: `${KEYS.aria}+'` }),
      leetcode: button('leetcode', 'Run on LeetCode'),
      submit: button('submit', 'Submit', { text: KEYS.submit, aria: `${KEYS.aria}+Enter` }, '.primary'),
    };
    this.progress = el('span.ws-progress', { role: 'status' });
    this.saveState = el('span.ws-save', { role: 'status' });

    // "Log it myself": an attempt made somewhere else
    this.logMinutes = el('input', { type: 'number', id: 'ws-log-minutes', name: 'minutes', min: '0', max: '1440', step: '1', required: true, inputmode: 'numeric' });
    this.logNote = el('input', { type: 'text', id: 'ws-log-note', name: 'note', maxlength: '300', autocomplete: 'off' });
    this.logError = el('p.ws-form-error', { id: 'ws-log-error', role: 'alert', hidden: true });
    this.logSubmit = el('button.btn.small.primary', { type: 'submit' }, 'Log attempt');
    this.logForm = el('form.ws-log', { id: 'ws-log', hidden: true, novalidate: true, onsubmit: (e) => this.logAttempt(e) },
      el('fieldset',
        el('legend', 'Solved or tried it somewhere else?'),
        el('label.ws-radio', el('input', { type: 'radio', name: 'verdict', value: 'accepted', required: true }), ' Accepted'),
        el('label.ws-radio', el('input', { type: 'radio', name: 'verdict', value: 'wrong' }), ' Wrong')),
      el('label', { for: 'ws-log-minutes' }, 'Minutes'), this.logMinutes,
      el('label', { for: 'ws-log-note' }, 'Note ', el('span.faint', '(optional)')), this.logNote,
      this.logSubmit,
      this.logError);
    this.logToggle = el('button.btn.ghost.small', {
      type: 'button', 'aria-expanded': 'false', 'aria-controls': 'ws-log',
      onclick: () => this.toggleLog(),
    }, 'Log it myself');

    return el('div.ws-actionbar',
      el('div.ws-actions', { role: 'toolbar', 'aria-label': 'Run and submit' },
        this.buttons.local, this.buttons.leetcode, this.buttons.submit,
        this.progress,
        el('span.ws-actions-end', this.saveState, this.logToggle)),
      this.logForm);
  }

  // ── the two resizable splits ─────────────────────────────────────────────────────────────────────────────

  applySplit() {
    this.split.left = clamp(Number(this.split.left) || 44, 20, 75);
    this.split.editor = clamp(Number(this.split.editor) || 46, 15, 85);
    this.body.style.setProperty('--ws-left', `${this.split.left}%`);
    this.body.style.setProperty('--ws-editor', `${this.split.editor}%`);
    this.colResizer.setAttribute('aria-valuenow', String(Math.round(this.split.left)));
    this.rowResizer.setAttribute('aria-valuenow', String(Math.round(this.split.editor)));
  }

  makeResizer(which) {
    const horizontalBar = which === 'editor';       // a horizontal bar that moves up and down
    const [lo, hi, initial] = horizontalBar ? [15, 85, 46] : [20, 75, 44];
    const bar = el(`div.resizer.ws-resizer${horizontalBar ? '.ws-resizer-row' : ''}`, {
      role: 'separator', tabindex: '0',
      'aria-orientation': horizontalBar ? 'horizontal' : 'vertical',
      'aria-valuemin': String(lo), 'aria-valuemax': String(hi),
      'aria-label': horizontalBar ? 'Resize the editor and the results (arrow keys)' : 'Resize the statement and the editor (arrow keys)',
      title: 'Drag to resize; double-click to reset',
    });
    const set = (value, persist) => {
      this.split[which] = clamp(value, lo, hi);
      this.applySplit();
      if (persist) store.set(SPLIT_KEY, { left: this.split.left, editor: this.split.editor });
    };
    bar.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      bar.setPointerCapture(e.pointerId);
      bar.classList.add('dragging');
      const box = (horizontalBar ? bar.parentElement : this.body).getBoundingClientRect();
      const move = (ev) => {
        const ratio = horizontalBar ? (ev.clientY - box.top) / box.height : (ev.clientX - box.left) / box.width;
        set(ratio * 100, false);
      };
      const up = () => {
        bar.classList.remove('dragging');
        bar.removeEventListener('pointermove', move);
        store.set(SPLIT_KEY, { left: this.split.left, editor: this.split.editor });
      };
      bar.addEventListener('pointermove', move);
      bar.addEventListener('pointerup', up, { once: true });
      bar.addEventListener('pointercancel', up, { once: true });
    });
    bar.addEventListener('dblclick', () => set(initial, true));
    bar.addEventListener('keydown', (e) => {
      const step = e.shiftKey ? 10 : 2;
      const [less, more] = horizontalBar ? ['ArrowUp', 'ArrowDown'] : ['ArrowLeft', 'ArrowRight'];
      if (e.key === less) set(this.split[which] - step, true);
      else if (e.key === more) set(this.split[which] + step, true);
      else if (e.key === 'Home') set(lo, true);
      else if (e.key === 'End') set(hi, true);
      else if (e.key === 'Enter') set(initial, true);
      else return;
      e.preventDefault();
    });
    return bar;
  }

  // ── code: autosave and the unsaved-changes guard ─────────────────────────────────────────────────────────

  onEdit() {
    if (this.quiet) return;
    this.dirty = true;
    this.setSaveState('unsaved');
    clearTimeout(this.saveTimer);
    this.saveTimer = setTimeout(() => this.save(), SAVE_DELAY);
  }

  setSaveState(state, detail) {
    const node = this.saveState;
    if (!node) return;
    node.dataset.state = state;
    if (state === 'unsaved') node.textContent = 'Unsaved changes';
    else if (state === 'saving') node.textContent = 'Saving…';
    else if (state === 'saved') {
      node.textContent = 'Saved';
      node.title = detail || '';
    } else if (state === 'note') node.textContent = detail;
    else if (state === 'error') {
      clear(node).append(`Not saved: ${detail} `,
        el('button.ws-link', { type: 'button', onclick: () => this.save() }, 'Try again'));
    }
  }

  /** Stores the editor's code now. Resolves true when the server has the current code. */
  async save() {
    clearTimeout(this.saveTimer);
    if (!this.editor) return true;
    if (this.switching) await this.switched;           // a change of dialect is storing the code, in its new dialect
    if (this.saving) {
      await this.saving;
      if (!this.dirty) return true;
    }
    if (!this.dirty || !this.editor) return true;
    const code = this.editor.getValue();
    this.dirty = false;
    this.setSaveState('saving');
    const request = this.api.put(`/api/code/${encodeURIComponent(this.slug)}`, this.codeBody(code));
    this.saving = request.then(() => true, () => false);
    try {
      const answer = await request;
      if (this.alive && !this.dirty) this.setSaveState('saved', answer && answer.path ? answer.path : '');
      return !this.dirty;
    } catch (error) {
      this.dirty = true;
      if (this.alive) this.setSaveState('error', error.message);
      return false;
    } finally {
      this.saving = null;
    }
  }

  onBeforeUnload(e) {
    if (!this.dirty && !this.saving) return;
    this.save();
    e.preventDefault();
    e.returnValue = '';
  }

  onVisibility() {
    if (document.hidden) {
      this.pauseTimer();
      this.persistTimer();
      if (this.dirty) this.save();
    } else if (!this.timer.paused) {
      this.resumeTimer();
    }
  }

  // ── timer ────────────────────────────────────────────────────────────────────────────────────────────────

  startTimer() {
    const saved = store.get(TIMER_KEY, null);
    const today = new Date().toDateString();
    this.timer.ms = saved && saved.slug === this.slug && saved.day === today ? Number(saved.ms) || 0 : 0;
    if (!document.hidden) this.resumeTimer();
    this.timer.tick = setInterval(() => this.showTimer(), 10000);
    this.showTimer();
  }

  elapsedMs() {
    return this.timer.ms + (this.timer.since ? Date.now() - this.timer.since : 0);
  }

  minutes() {
    return Math.round(this.elapsedMs() / 60000);
  }

  resumeTimer() {
    if (!this.timer.since) this.timer.since = Date.now();
  }

  pauseTimer() {
    if (this.timer.since) {
      this.timer.ms += Date.now() - this.timer.since;
      this.timer.since = 0;
    }
  }

  toggleTimer() {
    this.timer.paused = !this.timer.paused;
    if (this.timer.paused) this.pauseTimer();
    else this.resumeTimer();
    this.showTimer();
  }

  resetTimer() {
    this.timer.ms = 0;
    this.timer.since = this.timer.since ? Date.now() : 0;
    this.persistTimer();
    this.showTimer();
  }

  persistTimer() {
    store.set(TIMER_KEY, { slug: this.slug, day: new Date().toDateString(), ms: this.elapsedMs() });
  }

  showTimer() {
    if (!this.timerButton) return;
    this.timerButton.setAttribute('aria-pressed', String(this.timer.paused));
    this.timerButton.textContent = `${this.minutes()} min${this.timer.paused ? ' · paused' : ''}`;
  }

  // ── run, submit ──────────────────────────────────────────────────────────────────────────────────────────

  onKey(e) {
    if (e.isComposing || e.repeat || !(e.metaKey || e.ctrlKey) || e.altKey || e.shiftKey) return;
    const run = e.key === "'" || e.code === 'Quote';
    const submit = e.key === 'Enter';
    if (!run && !submit) return;
    const target = e.target;
    const here = target === document.body || target === document.documentElement || this.root.contains(target);
    if (!here || (target.closest && target.closest('form'))) return;      // not ours: the chat panel, the log form
    e.preventDefault();
    e.stopPropagation();
    this.act(run ? 'local' : 'submit');
  }

  setPending(kind) {
    this.pending = kind;
    clearInterval(this.pendingTick);
    for (const [name, button] of Object.entries(this.buttons)) {
      button.disabled = !!kind;
      button.classList.toggle('busy', name === kind);
      if (name === kind) button.setAttribute('aria-busy', 'true');
      else button.removeAttribute('aria-busy');
    }
    this.enableDialect();              // the dialect stays put while code is out being judged
    if (!kind) {
      this.progress.textContent = '';
      return;
    }
    const text = { local: 'Running on the examples…', leetcode: 'Running on LeetCode…', submit: 'Submitting to LeetCode…' }[kind];
    const started = Date.now();
    this.progress.textContent = text;
    if (kind !== 'local') {
      this.pendingTick = setInterval(() => {
        this.progress.textContent = `${text} ${Math.round((Date.now() - started) / 1000)} s`;
      }, 1000);
    }
  }

  async act(kind) {
    if (this.pending || this.switching || !this.editor) return;
    const code = this.editor.getValue();
    if (!code.trim()) {
      this.showMessage('There is no code to run yet.', 'Write a solution in the editor first.');
      return;
    }
    this.save();                       // not awaited: the code travels in the request itself
    this.setPending(kind);
    const body = { slug: this.slug, ...this.codeBody(code) };     // SQL: in the dialect the switch shows
    let result;
    try {
      result = kind === 'submit'
        ? await this.api.post('/api/submit', body)
        : await this.api.post('/api/run', { ...body, where: kind });
    } catch (error) {
      if (this.alive) {
        this.setPending(null);
        this.showError(error, kind);
      }
      return;
    }
    // The attempt is recorded even if the learner has left this page: the map must hear about it.
    try {
      if (this.hooks.onAttempt) this.hooks.onAttempt(result);
    } catch (error) {
      console.error(error);
    }
    if (!this.alive) return;
    this.setPending(null);
    if (result.attempt_id) {
      this.addAttempt({ id: result.attempt_id, ts: Date.now() / 1000, verdict: result.verdict,
        origin: kind === 'submit' ? 'submit' : kind === 'leetcode' ? 'run_leetcode' : 'run_local',
        trace_id: result.trace_id ?? null });
    }
    if (kind === 'submit' && result.verdict === 'accepted') this.resetTimer();
    await this.showResult(result, kind);
  }

  async showResult(result, kind) {
    this.last = { result, kind };
    const words = await vocabulary(this.api, this.problem.track);
    if (!this.alive) return;
    // On a cold test nothing may name the technique until the learner asks: the lines that name blocks wait.
    const primary = this.problem.blocks && this.problem.blocks.primary;
    const veiled = !!primary && primary.tier === 'cold' && !this.revealed;
    const traced = result.trace_id !== null && result.trace_id !== undefined;
    const shown = veiled ? { ...result, mastery: [] } : result;
    const { node, announce: sentence } = resultView(shown, { kind, vocabulary: words, openBlock: (id) => this.openBlock(id) });
    if (this.card && this.card.stop) this.card.stop();
    this.card = null;
    if (traced && veiled) {
      node.append(el('div.ws-message',
        el('strong', 'A trace was recorded. '),
        'It names the blocks this failure may come from, so on a cold test it stays hidden until you ask. ',
        el('button.ws-link', { type: 'button', onclick: () => this.revealButton && this.revealButton.click() }, 'Reveal the blocks')));
    } else if (traced) {
      this.card = traceCard(this.api, result.trace_id, {
        openTrace: (id) => this.openTrace(id),
        openBlock: (id) => this.openBlock(id),
      });
      node.append(this.card);
    }
    clear(this.results).append(node);
    this.results.scrollTop = 0;
    announce(sentence);
  }

  showMessage(title, text) {
    clear(this.results).append(el('div.ws-message', el('strong', title), ' ', text));
  }

  showError(error, kind) {
    const what = { local: 'The run did not finish', leetcode: 'The run on LeetCode did not finish', submit: 'The submit did not go through' }[kind];
    const login = error.status === 401;
    if (login) this.setLogin({ ok: false, user: '', why: error.message });
    clear(this.results).append(el('div.ws-error', { role: 'alert' },
      el('strong', login ? 'LeetCode needs your login' : what),
      el('p', error.message),
      login ? el('p.ws-note', 'Local runs work without a login.') : null));
  }

  // ── attempts ─────────────────────────────────────────────────────────────────────────────────────────────

  addAttempt(attempt) {
    this.attempts.unshift(attempt);
    this.renderAttempts();
  }

  renderAttempts() {
    const p = this.problem;
    this.attemptsCount.textContent = this.attempts.length ? String(this.attempts.length) : '';
    if (!this.attempts.length) {
      clear(this.attemptsPanel).append(el('p.empty', 'No attempts on this problem yet.'));
      return;
    }
    clear(this.attemptsPanel).append(el('ol.ws-attempt-list', this.attempts.map((a) => {
      const good = a.verdict === 'accepted';
      const traced = a.trace_id !== null && a.trace_id !== undefined;
      return el('li',
        stateDot(good ? 'accepted' : 'failed', verdictLabel(a.verdict)),
        el('span.ws-attempt-verdict', verdictLabel(a.verdict)),
        el('span.ws-attempt-origin', ORIGIN[a.origin] || a.origin || ''),
        el('time.ws-attempt-time', { datetime: new Date(a.ts * 1000).toISOString(), title: fullTime(a.ts) }, ago(a.ts)),
        traced ? el('a.ws-attempt-trace', {
          href: `#/${p.track}/t/${a.trace_id}`,
          onclick: (e) => {
            if (!this.hooks.openTrace || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
            e.preventDefault();
            this.hooks.openTrace(a.trace_id);
          },
        }, 'trace', el('span.sr-only', ` of this ${verdictLabel(a.verdict)} attempt`)) : null);
    })));
  }

  toggleLog(open = this.logForm.hidden) {
    this.logForm.hidden = !open;
    this.logToggle.setAttribute('aria-expanded', String(open));
    if (open) {
      this.logMinutes.value = String(Math.max(1, this.minutes()));
      this.logError.hidden = true;
      this.logForm.querySelector('input[name="verdict"]').focus();
    }
  }

  async logAttempt(e) {
    e.preventDefault();
    const data = new FormData(this.logForm);
    const verdict = data.get('verdict');
    const minutes = Number(data.get('minutes'));
    const fail = (message, field) => {
      this.logError.textContent = message;
      this.logError.hidden = false;
      if (field) field.focus();
    };
    if (verdict !== 'accepted' && verdict !== 'wrong') return fail('Choose Accepted or Wrong.', this.logForm.querySelector('input[name="verdict"]'));
    if (data.get('minutes') === '' || !Number.isFinite(minutes) || minutes < 0) return fail('Enter the minutes you spent, 0 or more.', this.logMinutes);
    this.logError.hidden = true;
    this.logSubmit.disabled = true;
    let result;
    try {
      result = await this.api.post('/api/attempt', { slug: this.slug, verdict, minutes, note: String(data.get('note') || '').trim() });
    } catch (error) {
      if (this.alive) {
        this.logSubmit.disabled = false;
        fail(error.message);
      }
      return;
    }
    try {
      if (this.hooks.onAttempt) this.hooks.onAttempt({ verdict, origin: 'manual', ...result });
    } catch (error) {
      console.error(error);
    }
    if (!this.alive) return;
    this.logSubmit.disabled = false;
    this.logForm.reset();
    this.toggleLog(false);
    this.logToggle.focus();
    this.resetTimer();
    this.addAttempt({ id: result.attempt_id, ts: Date.now() / 1000, verdict, origin: 'manual', trace_id: result.trace_id ?? null });
    await this.showResult({ verdict, message: `${minutes} min`, symptoms: [], mastery: result.mastery, trace_id: result.trace_id ?? null }, 'manual');
  }

  // ── leaving for the map ──────────────────────────────────────────────────────────────────────────────────

  openBlock(id) {
    if (this.hooks.openBlock) this.hooks.openBlock(id);
    else {
      const [track, code] = String(id).split(':');
      location.hash = `#/${track}/b/${code}`;
    }
  }

  openTrace(id) {
    if (this.hooks.openTrace) this.hooks.openTrace(id);
    else location.hash = `#/${this.problem.track}/t/${id}`;
  }
}
