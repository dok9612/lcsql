/* trace.js: the card that goes with a lit trace: the failed attempt, the suspects best first, and the three
 * things a learner can do about them (confirm one, ask the AI to pinpoint, ask about it in the chat).
 */
import { el, stateDot, ago } from './ui.js';

const VERDICT = { wrong: 'Wrong answer', error: 'Error', tle: 'Time limit', mle: 'Memory limit', unknown: 'Failed', accepted: 'Accepted' };
const WHERE = { run_local: 'local run', run_leetcode: 'LeetCode run', submit: 'submit', manual: 'logged by hand', legacy: 'imported' };

export const verdictLabel = (v) => VERDICT[v] ?? 'Failed';

/**
 * renderTraceCard(root, trace, h)
 *   h: {track, busy: 'explain' | 'confirm' | null, error, symptoms: {tag: description},
 *       onClose(), onConfirm(blockId), onExplain(), onAsk(), onHover(blockId | null), onPick(blockId)}
 */
export function renderTraceCard(root, trace, h) {
  const a = trace.attempt ?? {};
  const top = Math.max(...trace.suspects.map((s) => s.score), 1e-6);
  const code = (id) => id.split(':').slice(1).join(':');
  const href = (id) => `#/${id.split(':')[0]}/b/${encodeURIComponent(code(id))}`;
  const done = !!trace.confirmed;

  const rows = trace.suspects.map((s, i) => {
    const isAi = trace.ai?.block_id === s.block_id;
    const isConfirmed = trace.confirmed === s.block_id;
    const row = el('li.suspect-row', { class: [isAi ? 'ai' : null, isConfirmed ? 'confirmed' : null] },
      el('div.who', stateDot(s.state ?? 'unseen'),
        el('a.mono', { href: href(s.block_id), onclick: (e) => { e.preventDefault(); h.onPick(s.block_id); } }, s.code),
        el('a', { href: href(s.block_id), title: s.name, onclick: (e) => { e.preventDefault(); h.onPick(s.block_id); } }, s.short || s.name),
        s.block_id === trace.origin ? el('span.tag', 'the failed block') : null,
        isAi ? el('span.tag', 'AI pick') : null),
      el('div.score', { title: `score ${s.score} = relation ${s.relation} × weakness ${s.weakness}${s.symptom ? ', symptom matches' : ''}` },
        s.score.toFixed(2), el('span.meter', el('i', { style: { width: `${Math.round((100 * s.score) / top)}%` } }))),
      el('p.why', s.why),
      (s.path?.length ?? 0) > 1 ? el('div.path', s.path.map(code).join(' → ')) : null,
      el('div.row-actions',
        isConfirmed ? el('span.tag', '✓ confirmed as the cause')
          : el('button.btn.small', { type: 'button', disabled: done || !!h.busy, onclick: () => h.onConfirm(s.block_id) },
            h.busy === `confirm:${s.block_id}` ? 'Saving…' : 'This was it'),
        i === 0 && !done ? el('span.faint', 'most likely') : null));
    row.addEventListener('pointerenter', () => h.onHover(s.block_id));
    row.addEventListener('pointerleave', () => h.onHover(null));
    row.addEventListener('focusin', () => h.onHover(s.block_id));
    row.addEventListener('focusout', () => h.onHover(null));
    return row;
  });

  const ai = trace.ai ? el('div.ai-box',
    el('h3', `AI${trace.ai.model ? ` · ${trace.ai.model}` : ''}${trace.ai.block_id ? ` · points at ${code(trace.ai.block_id)}` : ''}`),
    el('p', trace.ai.summary),
    trace.ai.next_step ? el('p.next', `Next: ${trace.ai.next_step}`) : null,
    trace.ai.prop_id ? el('p.faint.mono', trace.ai.prop_id) : null) : null;

  root.replaceChildren(
    el('header',
      el('h2', `${verdictLabel(a.verdict)} on ${a.num ? `${a.num}. ` : ''}${a.title ?? a.slug ?? 'a problem'}`),
      el('button.btn.small.ghost.icon', { type: 'button', 'aria-label': 'Close the trace', title: 'Close (Esc)', onclick: h.onClose }, '×'),
      el('div.sub',
        el('span', `${WHERE[a.origin] ?? a.origin ?? ''}${a.ts ? ` · ${ago(a.ts)}` : ''}`),
        (a.symptoms ?? []).map((s) => el('span.tag.mono', { title: h.symptoms?.[s] ?? '' }, s)),
        a.slug ? el('a', { href: `#/p/${encodeURIComponent(a.slug)}` }, 'Open the problem') : null)),
    el('div.tc-body',
      el('div.tc-actions',
        el('button.btn.small', { type: 'button', disabled: !!h.busy || h.aiOff, title: h.aiOff ? 'The AI is not available' : 'Reads your failed code and the top suspects’ propositions',
          onclick: h.onExplain }, h.busy === 'explain' ? 'Asking…' : trace.ai ? 'Ask AI again' : 'Ask AI to pinpoint'),
        el('button.btn.small', { type: 'button', onclick: h.onAsk }, 'Ask about this')),
      h.error ? el('p.tc-error', { role: 'alert' }, h.error) : null,
      ai,
      el('p.faint', done ? 'Confirmed. The failure now counts against that block.'
        : 'Where this failure most plausibly comes from, best first. Hover a suspect to see its path.'),
      el('ol.suspects', rows)));
}
