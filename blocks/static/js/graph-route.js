/* graph-route.js: a roadmap's path drawn on the node graph ("Show on map" in the Roadmap view). Every node off the
 * path steps back; each node on it carries its step number in its badge (a done step's number is quieter); a thin
 * line runs through consecutive steps, one stroke per stage in its milestone's colour, each stroke starting where
 * the stage before ended; the "you are here" node is ringed and its badge filled. app.css ("node graph") styles the
 * classes: .graph.routed, .gnode.on-route, .gnode.route-done, .gnode.route-here, .route-line.
 *
 *   drawRoute({root, gRoute, els, nodeOf}, route) -> [{el, nodes}]
 *       route: {steps: [{id, step, stage, done}], stages: [{ms: milestone index, -1 without}], here: id | null} | null
 *       Call it after drawTrace (which clears every badge). The lines returned are redrawn by graph.js whenever
 *       their nodes move, as the trace's paths are.
 */
import { svg, milestoneColour } from './ui.js';

export function drawRoute({ root, gRoute, els, nodeOf }, route) {
  for (const { g } of els.values()) {
    g.classList.remove('on-route', 'route-done', 'route-here');
    g.removeAttribute('aria-description');
  }
  gRoute.replaceChildren();
  root.classList.toggle('routed', !!route);
  if (!route) return [];
  const badge = (e, text) => {
    const w = text.length * 6.4 + 10;
    e.badge.lastChild.textContent = text;
    e.badge.firstChild.setAttribute('width', w);
    e.badge.firstChild.setAttribute('x', -w / 2);
  };
  for (const s of route.steps) {
    const e = els.get(s.id);
    if (!e) continue;
    e.g.classList.add('on-route');
    e.g.classList.toggle('route-done', !!s.done);
    e.g.setAttribute('aria-description', s.id === route.here ? `Step ${s.step} of the path: you are here` : `Step ${s.step} of the path${s.done ? ', done' : ''}`);
    badge(e, String(s.step));
  }
  if (route.here) els.get(route.here)?.g.classList.add('route-here');

  const lines = [];
  let last = null;                                         // the stage before ended here: the next stroke starts here
  route.stages.forEach((stage, i) => {
    const nodes = route.steps.filter((s) => s.stage === i).map((s) => nodeOf(s.id)).filter(Boolean);
    const chain = last ? [last, ...nodes] : nodes;
    if (chain.length > 1) {
      const el = svg('path.route-line', { style: { '--ms-c': stage.ms >= 0 ? milestoneColour(stage.ms) : null } });
      gRoute.append(el);
      lines.push({ el, nodes: chain });
    }
    if (nodes.length) last = nodes.at(-1);
  });
  return lines;
}
