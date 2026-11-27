/* graph-trace.js: a trace drawn on the node graph: everything else steps back, the failed block gets a ring that
 * pulses, each suspect a ring whose weight follows its score and a badge with the score, and the path from the
 * failed block to each suspect is a bright line over the links (app.css animates it unless motion is reduced).
 *
 *   drawTrace({root, gTrace, els, nodeOf}, trace) -> [{el, nodes}]     trace: {data: the /api/trace payload, ai} | null
 *       the paths returned are redrawn by graph.js whenever their nodes move
 *   emphasize({els}, trace, paths, suspectId)                          fade every suspect and path but this one
 */
import { svg } from './ui.js';

export function drawTrace({ root, gTrace, els, nodeOf }, trace) {
  for (const { g, badge } of els.values()) {
    g.classList.remove('on-path', 'suspect', 'trace-origin', 'ai-pick', 'fade');
    g.style.removeProperty('--score');
    badge.lastChild.textContent = '';
  }
  gTrace.replaceChildren();
  root.classList.toggle('tracing', !!trace);
  if (!trace) return [];
  const paths = [];
  const t = trace.data;
  const top = Math.max(...t.suspects.map((s) => s.score), 1e-6);
  const badge = (e, text) => {
    const w = text.length * 6.4 + 10;
    e.badge.lastChild.textContent = text;
    e.badge.firstChild.setAttribute('width', w);
    e.badge.firstChild.setAttribute('x', -w / 2);
  };
  els.get(t.origin)?.g.classList.add('trace-origin', 'on-path');
  for (const s of [...t.suspects].reverse()) {               // best suspect drawn last, on top
    const norm = Math.max(0.08, s.score / top).toFixed(3);
    for (const id of s.path ?? []) els.get(id)?.g.classList.add('on-path');
    const e = els.get(s.block_id);
    if (e) {
      e.g.classList.add('suspect', 'on-path');
      e.g.style.setProperty('--score', norm);
      badge(e, s.score.toFixed(2));
    }
    const nodes = (s.path ?? []).map(nodeOf).filter(Boolean);
    if (nodes.length > 1) {
      const el = svg('path.trace-path', { dataset: { suspect: s.block_id }, style: { '--score': norm } });
      gTrace.append(el);
      paths.push({ el, nodes });
    }
  }
  const pick = trace.ai && els.get(trace.ai);
  if (pick) {
    pick.g.classList.add('ai-pick', 'on-path');
    badge(pick, pick.badge.lastChild.textContent ? `${pick.badge.lastChild.textContent} AI` : 'AI');
  }
  return paths;
}

export function emphasize({ els }, trace, paths, suspectId) {
  for (const p of paths) p.el.classList.toggle('fade', !!suspectId && p.el.dataset.suspect !== suspectId);
  for (const s of trace?.data.suspects ?? []) {
    els.get(s.block_id)?.g.classList.toggle('fade', !!suspectId && s.block_id !== suspectId && s.block_id !== trace.data.origin);
  }
}
