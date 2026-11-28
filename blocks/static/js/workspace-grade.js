// workspace-grade.js: how a sitting on a problem is graded in the workspace (blocks/grades.py; docs/CONTRACT.md).
//
//   hintLadder({primary, turnsOn, help, onOpen, openProp}) -> {el, setHelp(help)} | null
//       "Hints", a disclosure in the block row holding three steps, each closed until asked for: 1 the cue (what in
//       the statement should bring the idea to mind), 2 the trap (what the problem punishes), 3 the propositions the
//       problem turns on (/api/problem `turns_on`), each linking to its block with that proposition in focus. Every
//       step says that opening it makes the solve count as "With a hint"; opening one calls onOpen(step) (the
//       workspace then records help = 'hint' for the sitting). setHelp('') | 'hint' | 'solution' redraws what it says.
//       null when the problem has no cue, trap or proposition.
//   nextCard(next, {why}) -> Element      the one next step after a solve: /api/problem or an answer's `next`
//   counted(attempt) -> bool               does the attempt count (a run counts only when it fails)?
//   gradeTarget(attempts) -> {attempt, passedRun}
//       What the grade control speaks for: the latest counted attempt (newest first in `attempts`), unless a run that
//       does not count passed after it, or nothing counts yet: then `attempt` is null and picking a grade logs this
//       sitting as a manual attempt (`passedRun` is that passing run, or null).
//   gradeWords(attempt) -> Element[]      the attempt's grade mark, its words and what was missing, for a list row
//
// The grade words come from grade.js (which mirrors blocks/grades.py); nothing here repeats them.

import { el } from './ui.js';
import { gradeMark, gradeLabel, missLabel } from './grade.js';

const RUNS = new Set(['run_local', 'run_leetcode']);
const DIFF = { E: 'Easy', M: 'Medium', H: 'Hard' };
const KIND = { axiom: 'axiom', definition: 'definition', derived: 'derived', trap: 'trap' };

export function counted(a) {
  if (typeof a.counts === 'boolean') return a.counts;
  return !(RUNS.has(a.origin) && a.verdict === 'accepted');        // an answer from before attempts carried it
}

export function gradeTarget(attempts) {
  const latest = attempts.find((a) => counted(a)) || null;
  const passedRun = attempts.find((a) => !counted(a) && a.verdict === 'accepted') || null;
  if (latest && !(passedRun && passedRun.ts > latest.ts)) return { attempt: latest, passedRun: null };
  return { attempt: null, passedRun };
}

export function gradeWords(a) {
  if (!a.grade) return [el('span.ws-att-grade.faint', 'not graded')];
  return [gradeMark(a.grade, { miss: a.miss }),
    el('span.ws-att-grade', gradeLabel(a.grade),
      a.miss ? el('span.ws-att-miss', ` · missing: ${missLabel(a.miss).toLowerCase()}`) : null,
      a.graded ? null : el('span.ws-att-derived', ' · the app’s reading'))];
}

export function nextCard(next) {
  const title = `${next.num ? `${next.num}. ` : ''}${next.title || next.slug}`;
  return el('div.ws-next',
    el('p.ws-next-head',
      el('span.ws-next-label', 'Next problem'),
      el('a.ws-next-link', { href: `#/p/${encodeURIComponent(next.slug)}` }, title),
      next.diff ? el('span.tag.ws-diff', { dataset: { diff: next.diff } }, DIFF[next.diff] || next.diff) : null),
    next.why ? el('p.ws-next-why', next.why) : null);
}

const COST = 'Opening it makes this solve count as “With a hint”.';

export function hintLadder({ primary, turnsOn, help = '', onOpen, openProp }) {
  const cue = primary && primary.cue ? primary.cue : '';
  const trap = primary && primary.trap ? primary.trap : '';
  const props = Array.isArray(turnsOn) ? turnsOn : [];
  if (!cue && !trap && !props.length) return null;

  const cost = [];                                  // the "counts as a hint" line of each step, redrawn by setHelp
  const step = (n, title, body) => {
    const note = el('span.ws-step-cost');
    cost.push(note);
    const item = el('details.ws-step', { dataset: { step: String(n) } },
      el('summary', el('span.ws-step-n', `${n}`), el('span.ws-step-title', title), note),
      el('div.ws-step-body', body));
    item.addEventListener('toggle', () => { if (item.open) onOpen?.(n); });
    return item;
  };
  const propList = () => el('ul.ws-props', props.map((p) => el('li',
    el('a.ws-prop-link.mono', {
      href: p.href, title: `Open ${p.code} with ${p.label} in focus`,
      onclick: (e) => {
        if (!openProp || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
        e.preventDefault();
        openProp(p);
      },
    }, `${p.code} ${p.label}`),
    el('span.tag.ws-prop-kind', KIND[p.kind] || p.kind),
    el('span.ws-prop-text', p.text))));

  const steps = [
    cue ? step(1, 'The cue: what in the statement should bring the idea to mind', el('p', cue)) : null,
    trap ? step(2, 'The trap: what this problem punishes', el('p', trap)) : null,
    props.length ? step(3, `The propositions it turns on (${props.length})`, propList()) : null,
  ].filter(Boolean);
  const intro = el('p.ws-hints-intro');
  const used = el('span.tag.ws-hints-used', 'used');
  const root = el('details.ws-hints',
    el('summary', 'Hints', used),
    el('div.ws-hints-body',
      intro,
      el('div.ws-ladder', { role: 'group', 'aria-label': 'Hints, one step at a time' }, steps)));

  function setHelp(next) {
    const on = next === 'hint' || next === 'solution';
    used.hidden = !on;
    intro.textContent = on
      ? 'You have opened a hint, so this solve counts as “With a hint” until an accepted attempt ends the sitting.'
      : 'Each step stays closed until you ask for it. Opening any of them makes this solve count as “With a hint”.';
    for (const note of cost) {
      note.textContent = on ? '' : COST;
      note.hidden = on;
    }
  }
  setHelp(help);
  return { el: root, setHelp };
}
