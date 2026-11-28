/* graph-controls.js: the controls of the node graph. The display bar keeps the level in sight (Blocks,
 * Propositions) and a "View" button that opens a popover with the rest: colour by, arrange, "needs only" and the
 * layout (reset; release a pin). It only reads graph.state and calls the graph's setters; graph.js calls sync()
 * (hooks.onState) when anything moved.
 *
 *   createGraphControls(bar, actions, graph, {needsOnly}) -> {sync()}
 *     bar       an empty element: the level, then the View button and its popover
 *     actions   an empty element (or null): "Release pin", shown while the selected node is pinned
 *     needsOnly {get() -> bool, set(on)} for the "needs only" box in the popover; without it the box mirrors the
 *               page's #needs-only checkbox while there is one, and is left out when there is none
 *
 * The popover is the Popover API's (light dismiss, Escape closes it), opened by a real button that says what is
 * chosen and carries aria-expanded; when it closes with the focus inside, the focus goes back to the button.
 */
import { el } from './ui.js';
import { ARRANGEMENTS } from './arrange.js';

const LEVELS = [
  ['blocks', 'Blocks', 'One node per block'],
  ['props', 'Propositions', 'One dot per proposition, held together by block; the links are the reasoning chains'],
];
const COLOURS = [
  ['mastery', 'Mastery', 'How you are doing: gray unseen, red weak, amber shaky, green solid. Propositions show their own standing and their rungs'],
  ['generators', 'Generators', 'The generating ideas lit, everything derived from them gray'],
  ['chapter', 'Chapter', 'The chapter hues'],
  ['milestone', 'Milestone', 'The milestones in order, lighter to deeper: teal m1, blue m2, violet m3, plum m4'],
];
const EDGE = 8;
let made = 0;

export function createGraphControls(bar, actions, graph, { needsOnly = null } = {}) {
  const uid = `gc${++made}`;
  const groups = {};
  const group = (key, label, options, pick) => {
    const id = `${uid}-${key}`;
    const inputs = new Map();
    const row = el('div.gc-row', el('span.gc-label', { id }, label),
      el('div.gc-seg', { role: 'radiogroup', 'aria-labelledby': id }, options.map(([value, text, title]) => {
        const input = el('input.sr-only', { type: 'radio', name: id, value, onchange: () => pick(value) });
        inputs.set(value, input);
        return el('label', { title }, input, el('span', text));
      })));
    groups[key] = inputs;
    return row;
  };
  const releaseBtn = el('button.btn', { type: 'button', title: 'Let the selected node move again (or double-click it)',
    onclick: () => graph.release(graph.state.selectedPinned) }, 'Release pin');
  const resetBtn = el('button.btn.small', { type: 'button', title: 'Unpin every node and lay the graph out again',
    onclick: () => graph.resetLayout() }, 'Reset layout');

  // "needs only": the caller's, else the page's own checkbox mirrored
  const page = () => document.getElementById('needs-only');
  const needs = needsOnly ?? (page() ? {
    get: () => !!page()?.checked,
    set(on) { const box = page(); if (!box) return; box.checked = on; box.dispatchEvent(new Event('change', { bubbles: true })); },
  } : null);
  const needsBox = el('input', { type: 'checkbox', onchange: (e) => needs?.set(e.target.checked) });
  const needsRow = el('label.gc-check', { title: 'Hide the helps and relates links' }, needsBox, 'needs only');
  needsRow.hidden = !needs;

  const pop = el('div.gc-pop', { id: `${uid}-view`, role: 'group', 'aria-label': 'View options' },
    group('colour', 'Colour', COLOURS, (v) => graph.setColour(v)),
    group('arrange', 'Arrange', ARRANGEMENTS, (v) => graph.setArrange(v)),
    el('div.gc-row.gc-foot', needsRow, resetBtn));
  const topLayer = typeof pop.showPopover === 'function';
  if (topLayer) pop.setAttribute('popover', 'auto'); else pop.hidden = true;
  const viewText = el('span.gc-now');
  const viewBtn = el('button.btn.small.gc-view', {
    type: 'button', 'aria-expanded': 'false', 'aria-controls': pop.id, popovertarget: topLayer ? pop.id : null,
    onclick: topLayer ? null : () => { pop.hidden = !pop.hidden; opened(!pop.hidden); },
  }, el('span.gc-label', 'View:'), ' ', viewText, el('span.gc-caret', { 'aria-hidden': 'true' }, '▾'));

  /** Under the button, inside the window. */
  function place() {
    const r = viewBtn.getBoundingClientRect();
    const w = pop.offsetWidth;
    const left = Math.max(EDGE, Math.min(r.left, document.documentElement.clientWidth - w - EDGE));
    pop.style.translate = `${Math.round(left)}px ${Math.round(r.bottom + 6)}px`;
  }
  function opened(open) {
    viewBtn.setAttribute('aria-expanded', String(open));
    if (open) { sync(); place(); return; }
    const now = document.activeElement;
    if (!now || now === document.body || pop.contains(now)) viewBtn.focus();   // the focus goes back where it was
  }
  pop.addEventListener('toggle', (e) => opened(e.newState === 'open'));
  if (!topLayer) pop.addEventListener('keydown', (e) => { if (e.key === 'Escape') { pop.hidden = true; opened(false); } });
  addEventListener('resize', () => { if (viewBtn.getAttribute('aria-expanded') === 'true') place(); });

  bar.replaceChildren(group('level', 'Level', LEVELS, (v) => graph.setLevel(v)), viewBtn, pop);
  actions?.replaceChildren(releaseBtn);

  function sync() {
    const s = graph.state;
    const why = s.tracing ? ['off in a trace', 'A trace is drawn on the blocks.']
      : s.routing ? ['off', 'A roadmap’s path is drawn on the blocks: Hide path to see the propositions.']
        : s.hasProps ? null : ['none yet', 'This track has no propositions yet: its curriculum is not authored.'];
    const props = groups.level.get('props');
    groups.level.get(why ? 'blocks' : s.level).checked = true;
    props.disabled = !!why;
    props.nextSibling.textContent = why ? `Propositions: ${why[0]}` : 'Propositions';   // the reason, in one line
    props.parentNode.title = why ? why[1] : LEVELS[1][2];
    for (const key of ['colour', 'arrange']) {                // a track without milestones does not offer them
      groups[key].get('milestone').parentNode.hidden = !s.hasMilestones;
    }
    groups.colour.get(s.colour).checked = true;
    groups.arrange.get(s.arrange).checked = true;
    const name = (list, v) => list.find((o) => o[0] === v)?.[1] ?? v;
    viewText.textContent = `${name(COLOURS, s.colour)} · ${name(ARRANGEMENTS, s.arrange)}`;   // what is chosen, in sight
    if (needs) needsBox.checked = needs.get();
    releaseBtn.hidden = !s.selectedPinned;
    resetBtn.textContent = s.pinned ? `Reset layout · ${s.pinned} pinned` : 'Reset layout';
  }
  sync();
  return { sync };
}
