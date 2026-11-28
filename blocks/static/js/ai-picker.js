/* ai-picker.js: the AI model picker, a popover anchored under the control that opened it (the top bar's AI status,
 * the Ask AI tab's model button). It shows the providers of GET /api/ai (one that cannot be used is disabled, with
 * the reason), the chosen provider's models as radio rows (name, note, and what an alias currently resolves to), a
 * field for any other model id, the reasoning effort, whose usage a request spends, a Test button (POST /api/ai/test:
 * the model that answered and the time, or the error) and "Use default" (PUT {reset: true}).
 * Every choice is saved at once with PUT /api/ai; a refused one is shown and the controls go back to what is stored.
 *
 *   createAIPicker({onChange}) -> {open(anchorEl), close(), toggle(anchorEl)}
 *     onChange(payload)   called after each saved change, with the GET /api/ai payload the server answered
 *   Keyboard: focus moves into the popover on open (to the chosen model); the radios are real inputs (arrow keys
 *   choose); Escape closes it and focus goes back to the anchor. Shown in the top layer with the Popover API (light
 *   dismiss), else as a fixed box.
 */
import { api } from './api.js';
import { el, fill, announce } from './ui.js';

const EDGE = 8;
const GAP = 6;
const MODEL_ID = /^[A-Za-z0-9._:/[\]][A-Za-z0-9._:/[\]-]{0,99}$/;      // as blocks/ai.py MODEL_ID
const SOURCE = { choice: 'Your choice', env: 'From BLOCKS_AI', default: 'The default' };
let made = 0;

export function createAIPicker({ onChange } = {}) {
  const id = `ai-picker-${++made}`;
  const box = el('div.aip', { id, role: 'dialog', 'aria-labelledby': `${id}-title`, tabindex: -1 });
  const topLayer = typeof box.showPopover === 'function';
  if (topLayer) box.setAttribute('popover', 'auto'); else box.hidden = true;
  document.body.append(box);

  let anchor = null;
  let data = null;                  // the last GET /api/ai payload
  let error = '';                   // why the last load or save failed
  let test = null;                  // {busy: true} while testing, then the POST /api/ai/test answer
  let draft = '';                   // the custom model id being typed
  let saving = false;
  let queued = null;                // the newest choice made while a save was in flight
  let closedAt = -Infinity;

  const isOpen = () => (topLayer ? box.matches(':popover-open') : !box.hidden);

  /* ── open and close ── */

  async function open(at) {
    if (at && anchor && at !== anchor) anchor.setAttribute('aria-expanded', 'false');
    anchor = at ?? anchor;
    const first = !data;
    if (!isOpen()) {
      if (topLayer) box.showPopover(); else box.hidden = false;
    }
    anchor?.setAttribute('aria-expanded', 'true');
    render();
    place();
    focusFirst();
    await load();
    if (first && isOpen()) focusFirst();
  }

  function close() {
    if (!isOpen()) return;
    if (topLayer) box.hidePopover();
    else {
      box.hidden = true;
      closed();
    }
  }

  function toggle(at) {
    if (isOpen()) return close();
    if (performance.now() - closedAt < 300 && (at ?? anchor) === anchor) return undefined;   // this click dismissed it
    return open(at);
  }

  function closed() {
    closedAt = performance.now();
    anchor?.setAttribute('aria-expanded', 'false');
    const now = document.activeElement;
    if (!now || now === document.body || box.contains(now)) anchor?.focus();
  }

  if (topLayer) {
    box.addEventListener('beforetoggle', (e) => { if (e.newState === 'closed') closedAt = performance.now(); });
    box.addEventListener('toggle', (e) => { if (e.newState === 'closed') closed(); });
  } else {
    box.addEventListener('keydown', (e) => {
      if (e.key !== 'Escape') return;
      e.preventDefault();
      e.stopPropagation();
      close();
    });
  }
  window.addEventListener('resize', () => { if (isOpen()) place(); });

  /** Under the anchor, left-aligned with it when it fits, else right-aligned; above it when there is more room. */
  function place() {
    if (!anchor || !isOpen()) return;
    const r = anchor.getBoundingClientRect();
    const vw = document.documentElement.clientWidth;
    const vh = document.documentElement.clientHeight;
    const w = box.offsetWidth;
    let left = r.left + w > vw - EDGE ? r.right - w : r.left;
    left = Math.max(EDGE, Math.min(left, vw - w - EDGE));
    const below = vh - r.bottom - GAP - EDGE;
    const above = r.top - GAP - EDGE;
    box.style.maxHeight = '';
    const h = box.offsetHeight;
    const up = h > below && above > below;
    const room = Math.max(160, up ? above : below);
    box.style.maxHeight = `${room}px`;
    const top = up ? r.top - GAP - Math.min(h, room) : r.bottom + GAP;
    box.style.translate = `${Math.round(left)}px ${Math.round(Math.max(EDGE, top))}px`;
  }

  /* ── talking to the server ── */

  async function load() {
    try {
      data = await api.get('/api/ai');
      error = '';
    } catch (err) {
      error = `The AI settings could not be loaded: ${err.message}`;
    }
    render();
    place();
  }

  async function save(body) {
    if (saving) {
      queued = body;
      return;
    }
    saving = true;
    error = '';
    box.setAttribute('aria-busy', 'true');
    try {
      data = await api.put('/api/ai', body);
      test = null;
      if (body.model !== undefined && body.model === draft.trim()) draft = '';
      onChange?.(data);
    } catch (err) {
      error = err.message;
    }
    saving = false;
    if (queued) {
      const next = queued;
      queued = null;
      save(next);
      return;
    }
    box.removeAttribute('aria-busy');
    render();                                    // a refusal shows as an alert
    place();
    if (!error) announce(`Saved. The AI is now ${summary()}.`);
  }

  async function runTest() {
    if (test?.busy || !data?.status.available) return;
    test = { busy: true };
    render();
    try {
      test = await api.post('/api/ai/test');
    } catch (err) {
      test = { ok: false, model: '', ms: 0, error: err.message };
    }
    announce(test.ok ? `The test worked: ${test.model} answered in ${seconds(test.ms)}.` : `The test failed: ${test.error}`);
    if (test.ok) await load();                   // an alias may now show what it resolved to
    else render();
  }

  /* ── what it shows ── */

  const shown = () => data?.providers.find((p) => p.name === data.selected.provider) ?? null;
  const seconds = (ms) => `${(ms / 1000).toFixed(ms < 10000 ? 1 : 0)} s`;

  function summary() {
    const p = shown();
    const s = data.selected;
    return [p?.label ?? s.provider, s.model, s.effort ? `${s.effort} effort` : null].filter(Boolean).join(' · ');
  }

  function render() {
    const focused = box.contains(document.activeElement) ? document.activeElement.dataset.key : null;
    fill(box, ...content());
    if (!focused) return;
    const again = box.querySelector(`[data-key="${CSS.escape(focused)}"]`);
    if (again && !again.disabled) again.focus();
    else focusFirst();
  }

  function focusFirst() {
    const target = box.querySelector(`input[name="${id}-model"]:checked`)
      ?? box.querySelector('input:not(:disabled), select:not(:disabled), button:not(:disabled)') ?? box;
    target.focus();
  }

  function content() {
    const head = el('div.aip-head',
      el('h2', { id: `${id}-title` }, 'AI model'),
      data ? el('span.aip-src', SOURCE[data.selected.source] ?? '') : null,
      el('button.aip-x', { type: 'button', 'aria-label': 'Close', title: 'Close (Esc)', dataset: { key: 'close' }, onclick: close }, '×'));
    const err = error ? el('p.aip-err', { role: 'alert' }, error) : null;
    if (!data) return [head, err ?? el('p.aip-wait', 'Loading the models…')];
    const p = shown();
    return [head, providers(), p ? provider(p) : el('p.aip-note', data.status.why || 'No provider is selected.'), err, foot()];
  }

  function providers() {
    const sel = data.selected;
    return el('fieldset.aip-providers', el('legend', 'Provider'),
      data.providers.map((p) => el('label.aip-prov', { class: [p.available ? null : 'off', p.name === sel.provider ? 'on' : null] },
        el('input', {
          type: 'radio', name: `${id}-provider`, value: p.name, checked: p.name === sel.provider, disabled: !p.available,
          'aria-describedby': p.available ? null : `${id}-why-${p.name}`, dataset: { key: `p:${p.name}` },
          onchange: () => save({ provider: p.name, model: '', effort: '' }),
        }),
        el('span.aip-plabel', p.label),
        p.available ? null : el('span.aip-why', { id: `${id}-why-${p.name}` }, p.why))));
  }

  function provider(p) {
    const sel = data.selected;
    const current = p.models.find((m) => m.id === sel.model) ?? null;
    return [
      el('p.aip-account', el('span.aip-k', 'Uses'), ' ', p.account || p.label),
      p.note ? el('p.aip-note', p.note) : null,
      el('fieldset.aip-models', el('legend', 'Model'), p.models.map((m) => modelRow(p, m))),
      customField(p),
      effortField(p, current),
    ];
  }

  /** The chosen effort when the next model takes it too, else the model's own default. */
  const keepEffort = (efforts) => (efforts.includes(data.selected.effort) ? data.selected.effort : '');

  function modelRow(p, m) {
    const on = m.id === data.selected.model;
    return el('label.aip-model', { class: on ? 'on' : null },
      el('input', {
        type: 'radio', name: `${id}-model`, value: m.id, checked: on, dataset: { key: `m:${m.id}` },
        onchange: () => save({ provider: p.name, model: m.id, effort: keepEffort(m.efforts) }),
      }),
      el('span.aip-mname', m.name, m.name !== m.id ? el('span.aip-mid.mono', m.id) : null, m.custom ? el('span.tag', 'custom') : null),
      m.note ? el('span.aip-mnote', m.note) : null,
      m.resolved ? el('span.aip-resolved', `currently ${m.resolved}`) : null);
  }

  function customField(p) {
    const input = el('input.aip-input', {
      id: `${id}-custom`, type: 'text', value: draft, maxlength: 100, autocomplete: 'off', spellcheck: 'false',
      placeholder: `Any model id ${p.label} accepts`, dataset: { key: 'custom' },
      oninput: (e) => { draft = e.target.value; },
    });
    return el('form.aip-custom', {
      onsubmit: (e) => {
        e.preventDefault();
        const ident = draft.trim();
        if (!ident) return;
        if (!MODEL_ID.test(ident)) {
          error = 'A model id is 1 to 100 characters: letters, digits and . _ : / [ ] - (not a leading -).';
          render();
          return;
        }
        save({ provider: p.name, model: ident, effort: keepEffort(p.efforts) });
      },
    },
    el('label', { for: `${id}-custom` }, 'Another model id'),
    el('div.aip-row', input, el('button.btn.small', { type: 'submit', dataset: { key: 'use' } }, 'Use')));
  }

  function effortField(p, current) {
    const efforts = current?.efforts ?? p.efforts;
    if (!efforts.length) return el('p.aip-note', `${p.label} has no reasoning effort setting here.`);
    const fallback = current?.default_effort;
    const sel = data.selected;
    return el('div.aip-effort',
      el('label', { for: `${id}-effort` }, 'Reasoning effort'),
      el('select', {
        id: `${id}-effort`, dataset: { key: 'effort' },
        onchange: (e) => save({ provider: p.name, model: sel.model, effort: e.target.value }),
      },
      el('option', { value: '', selected: !sel.effort }, fallback ? `Model default (${fallback})` : 'Model default'),
      efforts.map((x) => el('option', { value: x, selected: x === sel.effort }, x))));
  }

  function foot() {
    let said = '';
    if (test?.busy) said = 'Sending one line…';
    else if (test) said = test.ok ? `✓ ${test.model} answered in ${seconds(test.ms)}` : `✕ ${test.error}`;
    const canTest = data.status.available && !test?.busy;
    return el('div.aip-foot',
      el('button.btn.small', {
        type: 'button', dataset: { key: 'test' }, 'aria-disabled': canTest ? null : 'true',
        title: data.status.available ? 'Send one short line through this model' : data.status.why, onclick: runTest,
      }, test?.busy ? 'Testing…' : 'Test'),
      el('span.aip-test', { class: test && !test.busy ? (test.ok ? 'ok' : 'bad') : null }, said),
      el('button.btn.small.ghost', {
        type: 'button', dataset: { key: 'reset' }, disabled: data.selected.source !== 'choice',
        title: 'Forget your choice: BLOCKS_AI, or else the built-in default, applies', onclick: () => save({ reset: true }),
      }, 'Use default'));
  }

  return { open, close, toggle };
}
