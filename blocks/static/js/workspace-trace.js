// "Where this may come from": the compact trace card under a failed result. It loads /api/trace/{id} itself and
// shows the top suspects; the full trace lives on the map (Show on map).

import { el, stateDot, STATE } from './ui.js';

const TOP = 3;

function aiBox(ai, suspects) {
  const hit = suspects.find((s) => s.block_id === ai.block_id);
  const code = ai.block_id ? String(ai.block_id).split(':').pop() : '';
  const prop = ai.prop_id ? String(ai.prop_id).split('/').pop() : '';
  return el('div.ws-ai',
    el('h4', 'AI reading', code ? [' · ', el('span.mono', code + (prop ? ' ' + prop : '')), hit ? ` ${hit.short}` : ''] : null),
    ai.summary ? el('p', ai.summary) : null,
    ai.next_step ? el('p.ws-ai-next', el('strong', 'Next: '), ai.next_step) : null,
    ai.model ? el('p.ws-note', `from ${ai.model}`) : null);
}

/**
 * traceCard(api, traceId, {openTrace, openBlock}) → Element (fills itself in when the trace arrives)
 */
export function traceCard(api, traceId, { openTrace, openBlock }) {
  const headingId = `ws-trace-h-${traceId}-${Math.random().toString(36).slice(2, 7)}`;
  const body = el('div.ws-trace-body', el('p.ws-note', 'Looking for where this may come from…'));
  const card = el('section.ws-trace', { 'aria-labelledby': headingId },
    el('h3', { id: headingId }, 'Where this may come from'),
    body);
  let alive = true;

  function show(trace) {
    const suspects = (trace.suspects || []).slice(0, TOP);
    if (!suspects.length) {
      body.replaceChildren(el('p.ws-note', 'The trace names no suspect block for this failure.'));
      return;
    }
    const aiSlot = el('div.ws-ai-slot', { 'aria-live': 'polite' }, trace.ai ? aiBox(trace.ai, suspects) : null);
    const askButton = el('button.btn.small', { type: 'button' }, 'Ask AI to pinpoint');
    const askNote = el('span.ws-note', { role: 'status' });
    askButton.hidden = !!trace.ai;

    askButton.addEventListener('click', async () => {
      askButton.disabled = true;
      askButton.textContent = 'Asking…';
      askNote.textContent = '';
      try {
        const explained = await api.post(`/api/trace/${traceId}/explain`, {});
        if (!alive) return;
        if (explained && explained.ai) {
          show(explained.suspects ? explained : { ...trace, ai: explained.ai });
          return;
        }
        askNote.textContent = 'The AI gave no reading for this trace.';
      } catch (error) {
        if (alive) askNote.textContent = error.message;
      }
      askButton.disabled = false;
      askButton.textContent = 'Ask AI to pinpoint';
    });

    body.replaceChildren(
      el('ol.ws-suspects', suspects.map((s) => {
        const score = Math.max(0, Math.min(1, Number(s.score) || 0));
        const state = STATE[s.state] ? s.state : 'unseen';
        return el('li.ws-suspect', { class: trace.ai && trace.ai.block_id === s.block_id ? 'ai' : null },
          el('div.ws-suspect-who',
            stateDot(state),
            el('button.ws-link.mono', { type: 'button', title: `Open ${s.code}: ${s.name || s.short || ''}`, onclick: () => openBlock(s.block_id) }, s.code),
            el('span.ws-suspect-name', s.short || s.name || '')),
          el('div.ws-suspect-score', { title: 'How strongly the trace points here (0 to 1)' },
            el('span.meter', { role: 'img', 'aria-label': `Score ${score.toFixed(2)}` },
              el('i.p', { style: { width: `${Math.round(score * 100)}%`, '--st': `var(${STATE[state].cssVar})` } })),
            el('span.mono', { 'aria-hidden': 'true' }, score.toFixed(2))),
          s.why ? el('p.ws-suspect-why', s.why) : null);
      })),
      aiSlot,
      el('div.ws-trace-actions',
        el('button.btn.small', { type: 'button', onclick: () => openTrace(traceId) }, 'Show on map'),
        askButton,
        askNote));
  }

  async function load() {
    body.replaceChildren(el('p.ws-note', 'Looking for where this may come from…'));
    try {
      const trace = await api.get(`/api/trace/${traceId}`);
      if (alive) show(trace);
    } catch (error) {
      if (!alive) return;
      body.replaceChildren(
        el('p.ws-note', `The trace could not be loaded: ${error.message}`),
        el('div.ws-trace-actions',
          el('button.btn.small', { type: 'button', onclick: load }, 'Try again'),
          el('button.btn.small', { type: 'button', onclick: () => openTrace(traceId) }, 'Show on map')));
    }
  }

  load();
  card.stop = () => {
    alive = false;
  };
  return card;
}
