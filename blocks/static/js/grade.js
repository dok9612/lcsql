/* grade.js: how a solve went, as words, a mark and a control. Shared by the workspace, the side panel and the
 * journey. The words mirror blocks/grades.py (GET /api/grades serves the same); keep the two alike.
 *
 *   GRADES, MISSES                  [{id, label, explain}] in order
 *   gradeLabel(id), missLabel(id)   the words, '' for an unknown id
 *   gradeMark(grade, {miss}) -> Element | null
 *       A small mark for a solve: a shape and a sign, never colour alone; null when there is no grade.
 *   gradeBar({grade, miss, graded, disabled, name, onChange}) -> {el, set({grade, miss, graded}), disable(on)}
 *       Two radio groups in one fieldset: the four grades and, for a grade that is not clean, what was missing.
 *       Picking calls onChange({grade, miss}); the caller stores it and calls set() with what was stored.
 *       graded = false marks the grade as the app's own reading of what happened.
 */
import { el } from './ui.js';

export const GRADES = [
  { id: 'clean', label: 'Clean', sign: '✓', explain: 'From scratch, right the first time, no help.' },
  { id: 'self_fixed', label: 'Self-fixed', sign: '↺', explain: 'From scratch and without help; a wrong submission first, which you found and fixed yourself.' },
  { id: 'hint', label: 'With a hint', sign: '?', explain: 'Right after reading a hint.' },
  { id: 'fail', label: 'Not solved', sign: '✕', explain: 'Not solved on your own: wrong at the end, given up, or written again from a solution.' },
];
export const MISSES = [
  { id: 'idea', label: 'The idea', explain: 'You did not see which idea the problem calls for.' },
  { id: 'code', label: 'The code', explain: 'You had the idea and could not turn it into correct code.' },
  { id: 'boundary', label: 'A boundary case', explain: 'The main case was right; an edge case, a NULL, a tie or an off-by-one was not.' },
  { id: 'misread', label: 'Misread it', explain: 'You solved a different problem from the one stated.' },
  { id: 'time', label: 'Too slow', explain: 'You got there, but not within the time the problem should take.' },
];
const byId = (list) => new Map(list.map((x) => [x.id, x]));
const G = byId(GRADES);
const M = byId(MISSES);

export const gradeLabel = (id) => G.get(id)?.label ?? '';
export const missLabel = (id) => M.get(id)?.label ?? '';

export function gradeMark(grade, { miss = '' } = {}) {
  const g = G.get(grade);
  if (!g) return null;
  const label = `${g.label}${M.has(miss) ? `: ${M.get(miss).label.toLowerCase()} was missing` : ''}`;
  return el('span.grade-mark', { dataset: { grade }, role: 'img', 'aria-label': label, title: `${label}. ${g.explain}` }, g.sign);
}

let serial = 0;

export function gradeBar({ grade = '', miss = '', graded = true, disabled = false, name = `grade-${++serial}`, onChange } = {}) {
  const state = { grade, miss, graded };
  const note = el('p.gb-note');
  const radio = (group, item, checked) => el('label.gb-opt', { dataset: { id: item.id }, title: item.explain },
    el('input', { type: 'radio', name: `${name}-${group}`, value: item.id, checked, disabled }),
    group === 'grade' ? el('span.grade-mark', { dataset: { grade: item.id }, 'aria-hidden': 'true' }, item.sign) : null,
    el('span', item.label));
  const grades = el('div.gb-row', { role: 'radiogroup', 'aria-label': 'How it went' },
    GRADES.map((g) => radio('grade', g, g.id === grade)));
  const misses = el('div.gb-row.gb-miss', { role: 'radiogroup', 'aria-label': 'What was missing' },
    el('span.gb-lab', { 'aria-hidden': 'true' }, 'What was missing?'),
    [...MISSES, { id: '', label: 'Not sure', explain: 'Leave it open.' }].map((m) => radio('miss', m, m.id === miss)));
  const root = el('fieldset.grade-bar', el('legend', 'How did it go?'), grades, misses, note);

  function paint() {
    for (const input of root.querySelectorAll('input')) {
      const mine = input.name.endsWith('-grade') ? state.grade : state.miss;
      input.checked = input.value === mine;
    }
    misses.hidden = !state.grade || state.grade === 'clean';
    root.dataset.grade = state.grade;
    root.classList.toggle('derived', !!state.grade && !state.graded);
    note.textContent = !state.grade ? 'Not graded yet: solve it, or say how it went.'
      : `${G.get(state.grade)?.explain ?? ''}${state.graded ? '' : ' (The app’s reading of what happened: change it if that is not how it went.)'}`;
  }
  root.addEventListener('change', (e) => {
    if (!e.target.matches('input[type="radio"]')) return;
    if (e.target.name.endsWith('-grade')) {
      state.grade = e.target.value;
      if (state.grade === 'clean') state.miss = '';
    } else {
      state.miss = e.target.value;
    }
    state.graded = true;
    paint();
    onChange?.({ grade: state.grade, miss: state.miss });
  });
  paint();
  return {
    el: root,
    set(next = {}) { Object.assign(state, { grade: next.grade ?? '', miss: next.miss ?? '', graded: next.graded ?? true }); paint(); },
    disable(on) { for (const input of root.querySelectorAll('input')) input.disabled = !!on; },
  };
}
