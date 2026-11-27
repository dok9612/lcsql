/* graph-controls.js: the controls of the node graph: the display bar (level, colour by, arrange) and the layout
 * buttons beside the zoom (release a pin, reset the layout). It only reads graph.state and calls the graph's setters;
 * graph.js calls sync() (hooks.onState) when anything moved.
 *
 *   createGraphControls(bar, actions, graph) -> {sync()}        `bar` and `actions` are empty elements
 */
import { el } from './ui.js';
import { ARRANGEMENTS } from './arrange.js';

const LEVELS = [
  ['blocks', 'Blocks', 'One node per block'],
  ['props', 'Propositions', 'One dot per proposition, held together by block; the links are the reasoning chains'],
];
const COLOURS = [
  ['mastery', 'Mastery', 'How you are doing: gray unseen, red weak, amber shaky, green solid'],
  ['generators', 'Generators', 'The generating ideas lit, everything derived from them gray'],
  ['chapter', 'Chapter', 'The chapter hues'],
  ['milestone', 'Milestone', 'The milestones in order, lighter to deeper: teal m1, blue m2, violet m3, plum m4'],
];

export function createGraphControls(bar, actions, graph) {
  const groups = {};
  const group = (key, label, options, pick) => {
    const id = `gc-${key}`;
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
  const resetBtn = el('button.btn', { type: 'button', title: 'Unpin every node and lay the graph out again',
    onclick: () => graph.resetLayout() }, 'Reset layout');

  bar.replaceChildren(
    group('level', 'Level', LEVELS, (v) => graph.setLevel(v)),
    group('colour', 'Colour', COLOURS, (v) => graph.setColour(v)),
    group('arrange', 'Arrange', ARRANGEMENTS, (v) => graph.setArrange(v)));
  actions.replaceChildren(resetBtn, releaseBtn);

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
    releaseBtn.hidden = !s.selectedPinned;
    resetBtn.textContent = s.pinned ? `Reset layout · ${s.pinned} pinned` : 'Reset layout';
  }
  sync();
  return { sync };
}
