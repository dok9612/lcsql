/* chat.js: the "Ask AI" tab. One thread per track, kept in localStorage; each message is sent with the current
 * focus (track, selected block, proposition in focus, open trace, problem slug) and the answer is streamed from
 * POST /api/chat.
 */
import { api } from './api.js';
import { el, fill, announce } from './ui.js';
import { renderMarkdown } from './markdown.js';

const KEY = (track) => `blocks.chat.${track}`;
const MAX_KEPT = 120;
const CODE = /(?<![\w./-])(?:([a-z]{2,8}):)?([A-Z][A-Za-z]{0,3}\d+(?:\.[0-9A-Za-z]+)*)(?![\w-])/g;

function load(track) {
  try {
    const saved = JSON.parse(localStorage.getItem(KEY(track)) ?? 'null');
    if (saved?.thread && Array.isArray(saved.messages)) return saved;
  } catch { /* unreadable: start over */ }
  return { thread: `${track}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, messages: [] };
}

function save(track, store) {
  try {
    localStorage.setItem(KEY(track), JSON.stringify({ thread: store.thread, messages: store.messages.slice(-MAX_KEPT) }));
  } catch { /* storage full or blocked: the thread lives for this page only */ }
}

const PROVIDER = { 'claude-cli': 'Claude', 'codex-cli': 'ChatGPT', anthropic: 'Anthropic API', openai: 'OpenAI API' };

/**
 * createChat(root, ctx) -> {setTrack(track), sync(), setStatus(status), compose(text, {send}), focus()}
 *   ctx.focus()   -> {track, block: {id, code, state} | null, trace: {id, label} | null, slug: string | null,
 *                     prop: {id, label} | null}   prop: the proposition in focus ('sql:S2.1/p7', 'p7'), in the block;
 *                 it is sent while its block is (removing the block's chip removes it too)
 *   ctx.codes()   -> Map(block code -> global id) of the current track, for linking codes in answers
 *   ctx.recheck() -> asks /api/ai/status again
 *   ctx.pickModel(anchorEl)   optional: opens the AI model picker under anchorEl. When given, the head shows the
 *                 model in use (status {provider, model, effort}) as a button that calls it, and a failed answer or
 *                 an unavailable AI offers "Change model".
 */
export function createChat(root, ctx) {
  let track = null;
  let store = { thread: '', messages: [] };
  let status = null;
  let busy = null;                               // AbortController while an answer streams
  const detached = { block: null, prop: null, trace: null, slug: null };   // focus the learner removed, until it changes

  const log = el('div.chat-log', { role: 'log', 'aria-label': 'Conversation', tabindex: 0 });
  const count = el('span');
  const fresh = el('button.btn.small.ghost', { type: 'button', onclick: newThread }, 'New thread');
  const modelLabel = el('span.lbl', 'AI');
  const modelBtn = el('button.btn.small.ghost.chat-model', {
    type: 'button', hidden: !ctx.pickModel, 'aria-haspopup': 'dialog', 'aria-expanded': 'false',
    onclick: (e) => ctx.pickModel?.(e.currentTarget),
  }, modelLabel, el('span.caret', { 'aria-hidden': 'true' }, '▾'));
  const changeModel = () => (ctx.pickModel
    ? el('button.btn.small.chat-fix', { type: 'button', 'aria-haspopup': 'dialog', onclick: (e) => ctx.pickModel(e.currentTarget) }, 'Change model')
    : null);
  const notice = el('div.chat-off', { hidden: true, role: 'status' });
  const starters = el('div.starters');
  const chips = el('div.focus-chips', { 'aria-label': 'Sent with your message' });
  const input = el('textarea', { rows: 2, placeholder: 'Ask about the map, a block, a failure…', 'aria-label': 'Your question', enterkeyhint: 'send' });
  const sendBtn = el('button.btn.primary', { type: 'submit' }, 'Send');
  const form = el('form.chat-form', notice, starters, chips, el('div.composer', input, sendBtn));
  root.replaceChildren(el('div.chat', el('div.chat-head', count, el('span.sp'), modelBtn, fresh), log, form));

  form.addEventListener('submit', (e) => {
    e.preventDefault();
    if (busy) busy.abort();
    else send(input.value);
  });
  input.addEventListener('keydown', (e) => {
    if (e.key === 'Enter' && !e.shiftKey && !e.isComposing) {
      e.preventDefault();
      form.requestSubmit();
    }
  });

  /* ── focus ── */

  function attached() {
    const f = ctx.focus();
    if (detached.block && detached.block !== f.block?.id) detached.block = null;      // focus moved on: attach the new one
    if (detached.prop && detached.prop !== f.prop?.id) detached.prop = null;
    if (detached.trace && detached.trace !== f.trace?.id) detached.trace = null;
    if (detached.slug && detached.slug !== f.slug) detached.slug = null;
    const block = f.block && detached.block !== f.block.id ? f.block : null;
    const prop = f.prop && detached.prop !== f.prop.id && (block || !f.block) ? f.prop : null;   // it lives in the block
    return {
      track: f.track,
      block,
      prop,
      trace: f.trace && detached.trace !== f.trace.id ? f.trace : null,
      slug: f.slug && detached.slug !== f.slug ? f.slug : null,
      all: f,
    };
  }

  function renderFocus() {
    const f = attached();
    const chip = (kind, label, value, on) => (on
      ? el('span.chip', el('span', label), el('button', { type: 'button', 'aria-label': `Do not send ${label}`, title: 'Do not send this',
        onclick: () => { detached[kind] = value; renderFocus(); } }, '×'))
      : el('button.chip.off', { type: 'button', title: 'Attach again', onclick: () => { detached[kind] = null; renderFocus(); } }, `+ ${label}`));
    fill(chips, 'Sent with:', el('span.tag', `track ${f.track ?? '–'}`),
      f.all.block ? chip('block', `block ${f.all.block.code}`, f.all.block.id, !!f.block) : null,
      f.all.prop && (f.block || !f.all.block) ? chip('prop', f.all.prop.label, f.all.prop.id, !!f.prop) : null,
      f.all.trace ? chip('trace', f.all.trace.label, f.all.trace.id, !!f.trace) : null,
      f.all.slug ? chip('slug', `problem ${f.all.slug}`, f.all.slug, !!f.slug) : null);

    const colour = { weak: 'red', shaky: 'amber', solid: 'green', unseen: 'gray' }[f.block?.state];
    const prompts = ['What should I do next?'];
    if (f.prop) prompts.push(`Quiz me on ${f.prop.label}`);
    if (f.block) prompts.push(f.block.state === 'weak' || f.block.state === 'shaky' ? `Why is this block ${colour}?` : 'Explain this block');
    if (f.trace) prompts.push('Explain this trace');
    if (f.slug) prompts.push('Which block is this problem really about?');
    starters.replaceChildren(...prompts.map((text) => el('button.btn.small', { type: 'button', onclick: () => send(text) }, text)));
    for (const b of starters.children) b.disabled = !!busy || status?.available === false;
  }

  /* ── messages ── */

  function linkify(text) {
    const codes = ctx.codes();
    const out = [];
    let last = 0;
    for (const m of text.matchAll(CODE)) {
      const id = codes.get(m[2]);
      if (!id || (m[1] && m[1] !== id.split(':')[0])) continue;
      out.push(text.slice(last, m.index));
      out.push(el('a.blk', { href: `#/${id.split(':')[0]}/b/${encodeURIComponent(m[2])}`, title: `Select ${m[2]} on the map` }, m[2]));
      last = m.index + m[0].length;
    }
    out.push(text.slice(last));
    return out.filter((x) => x !== '');
  }

  function focusNote(f) {
    if (!f) return null;
    const bits = [(f.prop_id ?? f.block_id)?.split(':')[1], f.trace_id ? `trace ${f.trace_id}` : null, f.slug].filter(Boolean);
    return bits.length ? el('span.f', `· ${bits.join(' · ')}`) : null;
  }

  function bodyOf(m) {
    if (m.role === 'user') return el('div.body', m.content);
    const body = el('div.body');
    if (m.content) body.append(renderMarkdown(m.content, { linkify }));
    if (m.error) body.append(el('p', m.error), ...[changeModel()].filter(Boolean));
    if (m.stopped) body.append(el('p.faint', 'Stopped.'));
    if (!m.content && !m.error && !m.stopped) body.append(el('span.faint', 'Thinking'));
    return body;
  }

  function messageNode(m) {
    return el('div.msg', { class: [m.role, m.error ? 'error' : null, m.streaming ? 'streaming' : null] },
      el('div.who', m.role === 'user' ? 'You' : 'AI', m.role === 'user' ? focusNote(m.focus) : null,
        m.role !== 'user' && m.model ? el('span.f', `· ${m.model}`) : null), bodyOf(m));
  }

  const nearBottom = () => log.scrollHeight - log.scrollTop - log.clientHeight < 80;
  const toBottom = () => { log.scrollTop = log.scrollHeight; };

  function renderLog() {
    count.textContent = store.messages.length ? `${store.messages.length} message${store.messages.length === 1 ? '' : 's'} in this thread` : 'New thread';
    fresh.disabled = !store.messages.length || !!busy;
    if (!store.messages.length) {
      log.replaceChildren(el('div.chat-empty',
        el('h3', 'Ask about your map'),
        el('p', 'Each question goes out with a compact view of the map and whatever is in focus below: the selected block, the proposition in focus, an open trace, the problem you are on. Block codes in answers are links.')));
      return;
    }
    log.replaceChildren(...store.messages.map(messageNode));
    toBottom();
  }

  function renderStatus() {
    const off = status?.available === false;
    notice.hidden = !off;
    if (off) {
      notice.replaceChildren(el('b', 'The AI is not available.'),
        status.why || 'No provider answered.', ' The map, traces and problems work without it. ',
        el('button.btn.small', { type: 'button', onclick: () => ctx.recheck?.() }, 'Check again'), changeModel());
    }
    const who = PROVIDER[status?.provider] ?? status?.provider;
    const what = status ? [who, status.model, status.effort].filter(Boolean).join(' · ') : '';
    modelLabel.textContent = what || 'AI';
    modelBtn.title = `${off ? 'Not available' : 'Answers come from'}: ${what || 'no model yet'}. Click to choose the model.`;
    modelBtn.setAttribute('aria-label', `AI model: ${what || 'none'}. Choose the model`);
    sendBtn.textContent = busy ? 'Stop' : 'Send';
    sendBtn.disabled = off && !busy;
    sendBtn.classList.toggle('primary', !busy);
    renderFocus();
  }

  function newThread() {
    if (busy) return;
    store = { thread: `${track}-${Date.now().toString(36)}${Math.random().toString(36).slice(2, 6)}`, messages: [] };
    save(track, store);
    renderLog();
    input.focus();
  }

  async function send(text) {
    text = String(text ?? '').trim();
    if (!text || busy || !track) return;
    if (status?.available === false) return;
    const f = attached();
    const body = {
      thread: store.thread, message: text, track: f.track,
      block_id: f.block?.id ?? null, slug: f.slug ?? null, trace_id: f.trace?.id ?? null, prop_id: f.prop?.id ?? null,
    };
    const mine = {
      role: 'user', content: text,
      focus: { track: body.track, block_id: body.block_id, slug: body.slug, trace_id: body.trace_id, prop_id: body.prop_id },
    };
    const answer = { role: 'assistant', content: '', streaming: true };
    const sentFrom = track;
    const sentStore = store;
    sentStore.messages.push(mine, answer);
    if (input.value.trim() === text) input.value = '';
    busy = new AbortController();
    renderLog();
    renderStatus();
    log.setAttribute('aria-busy', 'true');

    let node = log.lastElementChild;
    let queued = false;
    const repaint = () => {
      queued = false;
      if (store !== sentStore || !node?.isConnected) return;
      const stick = nearBottom();
      const next = messageNode(answer);
      node.replaceWith(next);
      node = next;
      if (stick) toBottom();
    };
    try {
      for await (const { event, data } of api.stream('/api/chat', body, { signal: busy.signal })) {
        if (event === 'delta') {
          answer.content += data.text ?? '';
          if (!queued) { queued = true; requestAnimationFrame(repaint); }
        } else if (event === 'done') {
          answer.id = data.id;
          if (data.model) answer.model = data.model;
        } else if (event === 'error') {
          throw new Error(data.error || 'The AI stopped with an error.');
        }
      }
    } catch (err) {
      if (busy.signal.aborted) answer.stopped = true;
      else {
        answer.error = err.message || 'The answer could not be read.';
        ctx.recheck?.();
      }
    }
    delete answer.streaming;
    busy = null;
    save(sentFrom, sentStore);
    log.removeAttribute('aria-busy');
    if (store === sentStore) {
      const stick = nearBottom();
      const at = log.scrollTop;
      renderLog();
      if (!stick) log.scrollTop = at;
      announce(answer.error ? `The AI failed: ${answer.error}` : 'The answer is complete.');
    }
    renderStatus();
  }

  return {
    setTrack(next) {
      if (next === track) return;
      if (busy) busy.abort();
      track = next;
      store = load(track);
      for (const m of store.messages) delete m.streaming;
      renderLog();
      renderStatus();
    },
    sync: renderFocus,
    setStatus(next) { status = next; renderStatus(); },
    compose(text, { send: now = false } = {}) {
      detached.block = detached.prop = detached.trace = detached.slug = null;
      renderFocus();
      if (now) send(text);
      else { input.value = text; input.focus(); input.setSelectionRange(text.length, text.length); }
    },
    focus() { input.focus(); },
  };
}
