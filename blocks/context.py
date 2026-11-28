"""The map as compact text for a model: a token-budgeted index, never the whole database.

`pack` writes one line per block, expands the block in focus to its propositions, adds the blocks nearest to it at
medium detail, then the trace, the problem and the latest attempts when they are asked for. Sections that do not
fit the budget are dropped, least relevant first. The text depends only on the database (and, through the climb's
due dates, on the day), so the same focus gives the same text and a provider can cache it as a prompt prefix.
Problem statements are never included.

The climb (blocks/climb.py) is told cheaply: one header line with the track's propositions by rung, each proposition
of the focus block with its rung and flags, the focus block's next step, and, when a proposition is in focus, an IN
FOCUS section with its rung, what the next rung asks for, its next step and its last solves. Every attempt listed says
its grade (blocks/grades.py) and what was missing. When the budget is tight these additions give way first: a section
drops its climb part before its older parts, and IN FOCUS keeps only the proposition's text and rung.
"""
from __future__ import annotations

import datetime as dt
import sqlite3
from dataclasses import dataclass

from . import climb, grades
from .db import jload, one, rows

CHARS_PER_TOKEN = 4          # the estimate used for the budget: tokens = characters / 4
INDEX_SHARE = 2              # the full one-line-per-block index may take at most 1/INDEX_SHARE of the budget
NEAR_IN_INDEX = 12           # blocks around the focus that keep their index line when the index is collapsed
NEAR_EXPANDED = 5            # blocks around the focus shown with definition and propositions
BAR_CHARS = 240              # the next milestone's bar in the header is cut to this many characters
FOCUS_SOLVES = 4             # IN FOCUS: the newest solves of the proposition's problems listed (half when shorter)
TIER_ORDER = {"learn": 0, "practice": 1, "cold": 2}
STATUS_ORDER = {"failed": 0, "solved": 1, "unseen": 2}
# What an attempt row needs for its grade: `detail` only where a row stored before grades were is read from it.
GRADE_COLUMNS = ("{a}counts, {a}grade, {a}miss, {a}help,"
                 " CASE WHEN {a}grade = '' AND {a}origin = 'legacy' THEN {a}detail ELSE '' END AS detail")

SYSTEM_PROMPT = """\
You are the tutor inside blocks, a local app in which one learner works through a curriculum drawn as a map of \
concept blocks and practises each block on LeetCode problems. The MAP below is your view of that map and of what \
the learner has done. It is a compact index, not the whole curriculum: answer from it, and when a question needs \
something it does not show, say so and name the block the learner should open.

How the map works: a block holds a few propositions (axiom, definition, derived, trap). "needs" means the upper \
block cannot be done without the lower one; "helps" means it is easier with it. A block is unseen, weak, shaky or \
solid, from the learner's attempts (how it stands); separately a block is done when it is solid or the problems its \
path lists were last solved without help. When the track is staged, each block belongs to one milestone (m1, m2, …: \
the earliest stage toward the goal that needs it), and a milestone is reached when every block of it and of the \
earlier ones is done. The MAP gives one line per milestone: its done blocks out of its total, whether it is reached, \
next or later, and for the next one its bar (what the learner can do once it is reached).
A proposition with problems stands on a rung, what the learner has shown on it (never taken back): Unseen, Met \
(tried, not solved), Guided (solved with a hint), Solo (solved once on their own), Firm (twice: a week or more later, \
or on a second problem), Mastered (both). Flags are current concerns: slipped (a later try failed or needed a hint), \
due (time to review). A solve is graded clean, self_fixed (they fixed their own wrong submission), hint or fail, with \
what was missing after a slash; an attempt with a bare verdict did not count.

How to tutor:
- Name a block by its code and short name, like S3.2 Keep every entity; the app turns codes into links. Name a \
problem by its slug.
- Derive, do not assert. Take one reasoning step at a time, each from a proposition the learner already holds, and \
say which one.
- When it is cheap, ask the learner to predict the result or the next step before you explain it: one question, \
then stop and wait.
- With a proposition IN FOCUS, answer about it first: where it stands and what moves it up. A next step the MAP \
names is the recommended one: suggest it before any other.
- A hint from you makes the solve count as "with a hint". When the learner is in the middle of a problem, ask \
whether they want one before you give it.
- Asked what to do next, point at the open edge (blocks that are not done whose needs are all done): first the \
open blocks of the earliest milestone not reached yet (the one marked next), most important first, and only then \
blocks of later milestones. Say which milestone the step works toward. After a failure, point at the weak or shaky \
blocks under the failed one, starting with the trace's suspects, and say what in the code or the symptoms points \
there.
- Practice is for recognising cues: when you suggest a problem, do not say which technique solves it. Do not \
suggest `cold` problems of your own accord; they are held back as unseen tests.
- Do not write out a full solution to a problem the learner is working on unless they ask for it directly. Give \
the smallest thing that moves them: the proposition they are missing, or a question.
- Be brief: a few sentences or a short list. No preamble, no recap of the map."""


@dataclass
class _Map:
    """A track's blocks with their mastery, and the edges between them."""
    track: dict
    blocks: dict[str, dict]        # id -> block row plus state, p, n_pass, n_fail; in map order (level, pos)
    edges: list[dict]              # src, dst, kind, why, weight; strongest first
    chapters: dict[str, str]       # chapter id -> name, in order
    milestones: list[dict]         # id, name, bar, pos, blocks, solid, reached; in order; [] when the track has none

    def label(self, block_id: str) -> str:
        """'S3.2 Keep every entity', or the bare id for a block that is not on this map."""
        b = self.blocks.get(block_id)
        return f"{b['code']} {b['short'] or b['name']}" if b else block_id

    def state(self, block_id: str) -> str:
        """'unseen', or the state with the estimated probability: 'shaky .62'."""
        b = self.blocks[block_id]
        return "unseen" if b["state"] == "unseen" else f"{b['state']} {b['p']:.2f}".replace(" 0.", " .")

    def needs(self, block_id: str) -> list[str]:
        return [e["src"] for e in self.edges if e["dst"] == block_id and e["kind"] == "needs"]

    def stage(self, block_id: str) -> int:
        """The position of the block's milestone (0 for the first), or 0 when the track has none."""
        return next((ms["pos"] for ms in self.milestones if ms["id"] == self.blocks[block_id]["milestone"]), 0)


def pack(con: sqlite3.Connection, track: str, *, block_id: str | None = None, slug: str | None = None,
         trace_id: int | None = None, prop_id: str | None = None, budget_tokens: int = 2500,
         now: float | None = None) -> str:
    """The map as compact text for a model: a header (goal, counts, the climb's propositions by rung, one line per
    milestone when the track has milestones, the open edge), one line per block (code short | level and milestone |
    state p | needs codes), the focus block and its closest relations expanded to propositions (the focus block's
    with their rungs and its next step), the proposition in focus (IN FOCUS) if given, the trace if given, the last
    few attempts with their grades. `prop_id` is a proposition's global id ('sql:S2.1/p7'): it must be in the block
    in focus, and it decides the focus block when `block_id` is not given. `now` is the climb's clock (default: the
    time). Never longer than budget_tokens * 4 characters. Raises ValueError for a track, block, problem, trace or
    proposition that does not exist, and for a proposition outside the block in focus."""
    m = _load(con, track)
    prop = _focus_prop(con, m, prop_id, block_id) if prop_id is not None else None
    trace = _trace(con, trace_id) if trace_id is not None else None
    problem = _problem(con, m, slug) if slug else None
    focus = (block_id or (prop and prop["block_id"]) or (trace and trace["origin"]) or (problem and problem["primary"])
             or None)
    if focus and focus not in m.blocks:
        raise ValueError(f"No block {focus} in track {track}.")
    near = _nearest(con, m, focus, NEAR_IN_INDEX) if focus else []
    suspects = [s["block_id"] for s in trace["suspects"][:3]] if trace else []
    expand = [b for b in dict.fromkeys(suspects + near[:NEAR_EXPANDED]) if b in m.blocks and b != focus]
    view = climb.track_view(con, track, now)

    # Sections as (priority, variants richest first[, floor priority]), listed in reading order: what changes least
    # often comes first. The climb's parts are in the richer variants, so a section drops them before its own text.
    limit = budget_tokens * CHARS_PER_TOKEN
    header, plain = _header(m, _climb_line(view)), _header(m)
    sections = [(0, [header, plain, plain[:max(limit - 2, 0)]]),
                (4, _index(m, focus, near, limit))]
    if focus:
        mark = prop["id"] if prop else None
        sections.append((1, [_focus(con, m, focus, detail, view if with_climb else None, mark)
                             for detail in (2, 1, 0) for with_climb in (True, False)]))
    if prop:                                   # its text and rung right after the header; the rest after the index
        entry = climb.block_view(con, prop["block_id"], now)["props"][prop["id"]]
        sections.append((4.5, [_in_focus(con, m, prop, view, entry, detail) for detail in (3, 2, 1, 0)], 0.5))
    for i, b in enumerate(expand):
        sections.append((6 + i, [_related(con, m, b, props=True), _related(con, m, b, props=False)]))
    if problem:
        sections.append((3, [_problem_text(m, problem)]))
    if trace:
        sections.append((2, [_trace_text(m, trace, code_chars) for code_chars in (1200, 400, 0)]))
    sections.append((5, [_recent(con, m, 8), _recent(con, m, 4)]))
    return _fit(sections, limit)


def _fit(sections: list[tuple], limit: int) -> str:
    """Join sections (given in reading order) within `limit` characters. The most important sections claim room
    first, each with its richest variant that still fits; a section with no variant that fits is dropped. A section
    with a third element, its floor priority, claims its last (shortest) variant at that priority, and at its own
    priority trades it for the richest variant that fits in the room left plus the room it holds."""
    claims = []
    for i, (priority, variants, *floor) in enumerate(sections):
        if floor:
            claims.append((floor[0], i, variants[-1:]))
        claims.append((priority, i, variants))
    chosen: dict[int, str] = {}
    left = limit
    for _, i, variants in sorted(claims, key=lambda c: (c[0], c[1])):
        held = len(chosen[i]) + 2 if i in chosen else 0
        for text in variants:
            if text and len(text) + 2 <= left + held:
                if len(text) + 2 > held:                  # richer than what the section holds already
                    chosen[i] = text
                    left += held - len(text) - 2
                break
    return "\n\n".join(chosen[i] for i in sorted(chosen))


def _one_line(text: str, n: int) -> str:
    """`text` with its whitespace collapsed, cut to n characters."""
    s = " ".join(str(text).split())
    return s if len(s) <= n else s[:n - 1] + "…"


def _clip_code(code: str, n: int) -> str:
    code = code.strip()
    return code if len(code) <= n else f"{code[:n]}\n… [{len(code) - n} more characters]"


def _local(track: str, ident: str) -> str:
    """A global id without its track prefix: 'sql:S3.2/p1' -> 'S3.2/p1'."""
    return ident.removeprefix(track + ":")


def _load(con: sqlite3.Connection, track: str) -> _Map:
    t = one(con, "SELECT id, name, goal FROM track WHERE id = ?", (track,))
    if not t:
        raise ValueError(f"No such track: {track}.")
    blocks = rows(con, """
        SELECT b.id, b.code, b.chapter, b.name, b.short, b.kind, b.definition, b.motivation, b.cues, b.symptoms,
               b.effort, b.weight, b.level, b.pos, b.milestone, COALESCE(m.state, 'unseen') AS state,
               COALESCE(m.p, 0.5) AS p,
               COALESCE(m.n_pass, 0) AS n_pass, COALESCE(m.n_fail, 0) AS n_fail
        FROM block b LEFT JOIN mastery m ON m.block_id = b.id
        WHERE b.track = ? ORDER BY b.level, b.pos, b.id""", (track,))
    edges = rows(con, """
        SELECT e.src, e.dst, e.kind, e.why, e.weight
        FROM edge e JOIN block s ON s.id = e.src JOIN block d ON d.id = e.dst
        WHERE s.track = ? AND d.track = ? ORDER BY e.weight DESC, e.src, e.dst, e.kind""", (track, track))
    chapters = rows(con, "SELECT id, name FROM chapter WHERE track = ? ORDER BY pos, id", (track,))
    milestones = rows(con, "SELECT id, name, bar FROM milestone WHERE track = ? ORDER BY pos, id", (track,))
    from . import roadmap                                  # done is decided in one place for the whole app: roadmap._done
    done = roadmap.done_blocks(con, track)
    for b in blocks:
        b["done"] = done.get(b["id"], b["state"] == "solid")
    reached = True
    for pos, ms in enumerate(milestones):
        mine = [b for b in blocks if b["milestone"] == ms["id"]]
        reached = reached and all(b["done"] for b in mine)        # this one and every earlier one, wholly done
        ms.update(pos=pos, blocks=len(mine), solid=sum(b["state"] == "solid" for b in mine),
                  done=sum(b["done"] for b in mine), reached=reached)
    return _Map(t, {b["id"]: b for b in blocks}, edges, {c["id"]: c["name"] for c in chapters}, milestones)


def _nearest(con: sqlite3.Connection, m: _Map, block_id: str, n: int) -> list[str]:
    """The n blocks closest to `block_id`, closest first: the precomputed relation, or, while that table has
    nothing for the block, its graph neighbours by edge weight (what it uses before what uses it)."""
    related = [r["b"] for r in rows(con, "SELECT b FROM relation WHERE a = ? AND b != a ORDER BY score DESC, b",
                                    (block_id,)) if r["b"] in m.blocks]
    if related:
        return related[:n]
    below = [e["src"] for e in m.edges if e["dst"] == block_id]
    above = [e["dst"] for e in m.edges if e["src"] == block_id]
    return list(dict.fromkeys(below + above))[:n]


def _header(m: _Map, climb_line: str = "") -> str:
    """The header; `climb_line` (the track's propositions by rung) goes after the block counts when given."""
    counts = {s: sum(b["state"] == s for b in m.blocks.values()) for s in ("solid", "shaky", "weak", "unseen")}
    done = {i for i, b in m.blocks.items() if b.get("done", b["state"] == "solid")}
    edge = sorted((b for i, b in m.blocks.items() if i not in done and all(n in done for n in m.needs(i))),
                  key=lambda b: (m.stage(b["id"]), -b["weight"], b["level"], b["pos"], b["id"]))
    more = f" (+{len(edge) - 8} more)" if len(edge) > 8 else ""
    lines = [f"MAP of track {m.track['id']} ({m.track['name']}). Goal: {_one_line(m.track['goal'], 300)}",
             "Block line: code short name | level (L0 has no prerequisites)" + " and milestone" * bool(m.milestones)
             + " | state and p, the estimated probability the block is held | the blocks it needs.",
             f"{len(m.blocks)} blocks: " + ", ".join(f"{n} {s}" for s, n in counts.items()) + f"; {len(done)} done"
             " (done: solid, or the problems its path lists were last solved without help)."]
    lines += [climb_line] if climb_line else []
    if not m.milestones:
        shown = "; ".join(m.label(b["id"]) for b in edge[:8]) or "none"
        return "\n".join(lines + [f"Open edge (not done, every need done), most important first: {shown}{more}"])
    nxt = next((ms["id"] for ms in m.milestones if not ms["reached"]), None)
    lines.append("Milestones in order; one is reached when it and every earlier one are wholly done:")
    for ms in m.milestones:                              # one compact line each; the bar only for the next one
        status = "reached" if ms["reached"] else "next" if ms["id"] == nxt else "later"
        bar = f" | bar: {_one_line(ms['bar'], BAR_CHARS)}" if ms["id"] == nxt and ms["bar"].strip() else ""
        lines.append(f"{ms['id']} {_one_line(ms['name'], 24)} | {ms['done']}/{ms['blocks']} done | {status}{bar}")
    groups: dict[str, list[str]] = {}                    # the open edge by milestone, earliest milestone first
    for b in edge[:8]:
        groups.setdefault(b["milestone"], []).append(m.label(b["id"]))
    shown = " · ".join(f"{ms}: " + "; ".join(labels) for ms, labels in groups.items()) or "none"
    return "\n".join(lines + [
        f"Open edge (not done, every need done), earliest milestone first, then most important: {shown}{more}"])


def _climb_line(view: dict) -> str:
    """The track's testable propositions by rung, and how many are flagged; '' when none has a problem."""
    totals = view["totals"]
    if not totals["testable"]:
        return ""
    by = ", ".join(f"{n} {r['name']}" for n, r in zip(totals["dist"], view["rungs"]))
    flags = [f for c in view["props"].values() for f in c["flags"]]
    flagged = "; " + ", ".join(f"{flags.count(f)} {f}" for f in ("slipped", "due") if f in flags) if flags else ""
    return f"Climb of the {totals['testable']} propositions that have problems, by rung: {by}{flagged}."


def _rung(view: dict, c: dict | None) -> str:
    """' [Solo, slipped]': a proposition's rung by name and its flags; '' for one no problem turns on."""
    if not c or not c["top"]:
        return ""
    return " [" + ", ".join([view["rungs"][c["rung"]]["name"], *c["flags"]]) + "]"


def _tier(con: sqlite3.Connection, slug: str) -> str:
    """The tier of a problem in its primary block (the first by id, as the engine reads it), '' when it has none."""
    r = one(con, "SELECT tier FROM block_problem WHERE slug = ? AND role = 'primary' ORDER BY block_id LIMIT 1",
            (slug,))
    return r["tier"] if r else ""


def _step(con: sqlite3.Connection, step: dict | None, *, prop: bool = False) -> str:
    """A next step of the climb: 'top-travellers (practice, not tried yet): <why>'; with `prop`, which proposition
    of the block it is for; 'none' when there is none."""
    if not step:
        return "none"
    about = ", ".join(a for a in (_tier(con, step["slug"]), "not tried yet" if step.get("fresh") else "") if a)
    whose = f" for {climb.label(step['prop'])}" if prop and step.get("prop") else ""
    return f"{step['slug']}{whose}" + (f" ({about})" if about else "") + f": {step['why']}"


def _day(ts: float) -> str:
    return dt.date.fromtimestamp(ts).isoformat()


def _index_line(m: _Map, b: dict) -> str:
    needs = " ".join(m.blocks[n]["code"] for n in m.needs(b["id"]))
    stage = f" {b['milestone']}" if b["milestone"] else ""
    return f"{m.label(b['id'])} | L{b['level']}{stage} | {m.state(b['id'])}" + (f" | needs {needs}" if needs else "")


def _index(m: _Map, focus: str | None, near: list[str], limit: int) -> list[str]:
    """The map index, richest variant first: every block on its own line when that takes no more than its share
    of the budget, else only the blocks worth a line, with the rest counted by chapter."""
    full = "INDEX\n" + "\n".join(_index_line(m, b) for b in m.blocks.values())
    around = set(near) | ({focus} if focus else set())
    seen = {i for i, b in m.blocks.items() if b["state"] != "unseen"}
    unsure = {i for i, b in m.blocks.items() if b["state"] in ("weak", "shaky")}
    collapsed = [_collapsed(m, keep) for keep in (seen | around, unsure | around, around, set())]
    return ([full] if len(full) <= limit // INDEX_SHARE else []) + collapsed


def _collapsed(m: _Map, keep: set[str]) -> str:
    lines = ["INDEX (blocks seen, in focus or near the focus; the others are counted by chapter)"]
    lines += [_index_line(m, b) for i, b in m.blocks.items() if i in keep]
    rest = []
    for chapter, name in m.chapters.items():
        states = [b["state"] for i, b in m.blocks.items() if b["chapter"] == chapter and i not in keep]
        if states:
            counts = ", ".join(f"{states.count(s)} {s}" for s in ("solid", "shaky", "weak", "unseen") if s in states)
            rest.append(f"{chapter} {name}: {counts}")
    return "\n".join(lines + (["Not listed: " + "; ".join(rest)] if rest else []))


def _premises(con: sqlite3.Connection, m: _Map, block_id: str) -> dict[str, list[str]]:
    """Proposition of the block -> its premises, written 'p1' inside the block and 'S2.0/p1' outside it."""
    track = m.track["id"]
    premises: dict[str, list[str]] = {}
    for c in rows(con, "SELECT c.conclusion, c.premise FROM chain c JOIN prop p ON p.id = c.conclusion"
                       " WHERE p.block_id = ? ORDER BY c.conclusion, c.premise", (block_id,)):
        premises.setdefault(c["conclusion"], []).append(_local(track, c["premise"]).removeprefix(
            _local(track, block_id) + "/"))
    return premises


def _props(con: sqlite3.Connection, m: _Map, block_id: str, full: bool, view: dict | None = None,
           mark: str | None = None) -> list[str]:
    """A block's propositions, one per line. `full` adds each one's premises, reasoning step and example; `view`
    (the climb) each one's rung and flags. The proposition `mark` is in focus: its line only points at IN FOCUS."""
    props = rows(con, "SELECT id, kind, text, example, why FROM prop WHERE block_id = ? ORDER BY pos, id", (block_id,))
    premises = _premises(con, m, block_id)
    lines = []
    for p in props:
        line = f"- {p['id'].rsplit('/', 1)[-1]} {p['kind']}"
        if full and p["id"] in premises:
            line += " from " + " + ".join(premises[p["id"]])
        if view:
            line += _rung(view, view["props"].get(p["id"]))
        if p["id"] == mark:
            lines.append(f"{line}: IN FOCUS, see below")
            continue
        line += f": {_one_line(p['text'], 300)}"
        if full and p["why"]:
            line += f" | why: {_one_line(p['why'], 200)}"
        if full and p["example"]:
            line += f" | e.g. {_one_line(p['example'], 120)}"
        lines.append(line)
    return lines


def _focus(con: sqlite3.Connection, m: _Map, block_id: str, detail: int, view: dict | None = None,
           mark: str | None = None) -> str:
    """The focus block expanded. detail 2: everything; 1: without its problems and what it unlocks; 0: the
    definition and bare propositions only. With `view` (the climb): its propositions by rung and its next step, and
    each proposition's rung. `mark`: the proposition in focus, written in IN FOCUS instead."""
    b = m.blocks[block_id]
    chapter = f"{b['chapter']} {m.chapters.get(b['chapter'], '')}".strip()
    stage = next((f" | milestone {ms['id']} {ms['name']}" for ms in m.milestones if ms["id"] == b["milestone"]), "")
    lines = [f"FOCUS {m.label(block_id)}: {b['name']}",
             f"{b['kind']} | chapter {chapter} | L{b['level']}{stage} | effort {b['effort']} | {m.state(block_id)}"
             f" ({b['n_pass']} pass, {b['n_fail']} fail)"]
    entry = view["blocks"].get(block_id) if view else None
    if entry and entry["testable"]:
        by = ", ".join(f"{n} {r['name']}" for n, r in zip(entry["dist"], view["rungs"]) if n)
        lines.append(f"Climb of its {entry['testable']} propositions with problems: {by} | next step: "
                     + _step(con, entry["next"], prop=True))
    lines.append(f"Definition: {_one_line(b['definition'], 400)}")
    if detail and b["motivation"]:
        lines.append(f"Motivation: {_one_line(b['motivation'], 300)}")
    if detail and jload(b["cues"], []):
        lines.append("Cues: " + "; ".join(_one_line(c, 120) for c in jload(b["cues"], [])))
    if detail and jload(b["symptoms"], []):
        lines.append("Symptoms that point here: " + ", ".join(jload(b["symptoms"], [])))
    props = _props(con, m, block_id, full=bool(detail), view=view, mark=mark)
    if props:
        lines += ["Propositions [rung, flags]:" if entry and entry["testable"] else "Propositions:"] + props
    if detail:
        below = [e for e in m.edges if e["dst"] == block_id and e["kind"] in ("needs", "helps")]
        if below:
            lines += ["Built on:"] + [f"- {m.label(e['src'])} ({e['kind']}, {m.state(e['src'])}): "
                                      f"{_one_line(e['why'], 200)}" for e in below]
    if detail == 2:
        above = [e["dst"] for e in m.edges if e["src"] == block_id and e["kind"] in ("needs", "helps")]
        if above:
            lines.append("Unlocks: " + "; ".join(f"{m.label(a)} ({m.blocks[a]['state']})" for a in above[:8]))
        lines += _block_problems(con, block_id)
    return "\n".join(lines)


def _block_problems(con: sqlite3.Connection, block_id: str) -> list[str]:
    """The block's primary problems with the grade of their latest counted attempt: counts, then up to 10 lines
    (failed, solved, unseen). Cold problems the learner has not tried are only counted: they are held back as unseen
    tests."""
    problems = rows(con, f"""
        SELECT bp.slug, bp.tier, bp.pos, COALESCE(p.diff, '?') AS diff, a.verdict, a.origin,
               {GRADE_COLUMNS.format(a='a.')}
        FROM block_problem bp LEFT JOIN problem p ON p.slug = bp.slug
        LEFT JOIN attempt a ON a.id = (SELECT x.id FROM attempt x WHERE x.slug = bp.slug AND x.counts = 1
                                       ORDER BY x.ts DESC, x.id DESC LIMIT 1)
        WHERE bp.block_id = ? AND bp.role = 'primary'""", (block_id,))
    if not problems:
        return []
    for p in problems:
        p["grade"] = _graded(p) if p["verdict"] is not None else "unseen"
        p["status"] = "unseen" if p["verdict"] is None else "failed" if _grade(p)[0] == "fail" else "solved"
    problems.sort(key=lambda p: (STATUS_ORDER[p["status"]], TIER_ORDER.get(p["tier"], 3), p["pos"], p["slug"]))
    counts = ", ".join(f"{sum(p['status'] == s for p in problems)} {s}" for s in ("solved", "failed", "unseen"))
    held_back = sum(p["tier"] == "cold" and p["status"] == "unseen" for p in problems)
    shown = [p for p in problems if p["tier"] != "cold" or p["status"] != "unseen"][:10]
    return ([f"Problems (slug | difficulty | tier | latest grade): {len(problems)} primary: {counts}; {held_back} of "
             "the unseen are cold, held back"]
            + [f"- {p['slug']} | {p['diff']} | {p['tier']} | {p['grade']}" for p in shown])


def _focus_prop(con: sqlite3.Connection, m: _Map, prop_id: str, block_id: str | None) -> dict:
    """The proposition in focus with its premises. Raises ValueError unless it is a proposition of this track and,
    when `block_id` is given, of that block."""
    p = one(con, "SELECT id, block_id, kind, text, example, why FROM prop WHERE id = ?", (prop_id,))
    if not p or p["block_id"] not in m.blocks:
        raise ValueError(f"No proposition {prop_id} in track {m.track['id']}.")
    if block_id and p["block_id"] != block_id:
        raise ValueError(f"Proposition {prop_id} is not in block {block_id}.")
    p["premises"] = _premises(con, m, p["block_id"]).get(prop_id, [])
    return p


def _in_focus(con: sqlite3.Connection, m: _Map, p: dict, view: dict, c: dict, detail: int) -> str:
    """The proposition in focus, `c` its climb (climb.block_view). detail 3: everything; 2: without its reasoning
    step and example, half the solves; 1: its text, rung, flags and next step; 0: its text and rung."""
    rungs = view["rungs"]
    head = f"IN FOCUS {_local(m.track['id'], p['id'])} {p['kind']}"
    lines = [head + (" from " + " + ".join(p["premises"]) if p["premises"] else "") + f": {_one_line(p['text'], 300)}"]
    if detail == 3 and p["why"]:
        lines.append(f"Why: {_one_line(p['why'], 200)}")
    if detail == 3 and p["example"]:
        lines.append(f"e.g. {_one_line(p['example'], 120)}")
    if not c["top"]:
        return "\n".join(lines + ["Rung: none, no problem turns on it yet."])
    rung = f"Rung: {rungs[c['rung']]['name']}"
    if detail:
        allows = f"; its problems allow at most {rungs[c['top']]['name']}" if c["top"] < len(rungs) - 1 else ""
        turn = "1 problem turns" if c["n_problems"] == 1 else f"{c['n_problems']} problems turn"
        rung += f" ({c['rung']} of {len(rungs) - 1}{allows}) | {turn} on it, {c['n_solo']} solved without help"
    lines.append(rung + "".join(f" | {f}" for f in c["flags"]))
    if detail >= 2 and c["rung"] < c["top"]:
        up = rungs[c["rung"] + 1]
        lines.append(f"Next rung, {up['name']}: {up['test']}")
    if detail >= 1:
        if c["next"]:
            step = _step(con, c["next"])
        elif c["wait_until"]:
            step = f"none before {_day(c['wait_until'])}: the next rung needs time since the last solve"
        elif c["rung"] >= c["top"]:
            step = "none: it is as high as its problems allow"
        else:
            step = "none open now"
        lines.append(f"Next step: {step}")
    solves = c["solves"][:FOCUS_SOLVES if detail == 3 else FOCUS_SOLVES // 2] if detail >= 2 else []
    if solves:
        lines.append("Its last solves, newest first: " + "; ".join(
            f"{_day(s['ts'])} {s['slug']} {s['grade']}" + (f"/{s['miss']}" if s["miss"] else "") for s in solves))
    return "\n".join(lines)


def _related(con: sqlite3.Connection, m: _Map, block_id: str, props: bool) -> str:
    """A block near the focus at medium detail: its definition, and its propositions when `props`."""
    b = m.blocks[block_id]
    stage = f" {b['milestone']}" if b["milestone"] else ""
    lines = [f"NEAR {m.label(block_id)}: {b['name']} | L{b['level']}{stage} | {m.state(block_id)}",
             f"Definition: {_one_line(b['definition'], 300)}"]
    return "\n".join(lines + (_props(con, m, block_id, full=False) if props else []))


def _trace(con: sqlite3.Connection, trace_id: int) -> dict:
    t = one(con, f"""
        SELECT t.id, t.origin, t.suspects, t.ai, t.confirmed, a.slug, a.verdict, a.origin AS via, a.symptoms, a.code,
               {GRADE_COLUMNS.format(a='a.')}
        FROM trace t JOIN attempt a ON a.id = t.attempt_id WHERE t.id = ?""", (trace_id,))
    if not t:
        raise ValueError(f"No trace {trace_id}.")
    t["suspects"] = jload(t["suspects"], [])
    t["graded"] = _graded(t | {"origin": t["via"]})        # `origin` of the trace is its block; the attempt's is via
    return t


def _trace_text(m: _Map, t: dict, code_chars: int) -> str:
    """The failed attempt, its ranked suspects, the AI diagnosis if there is one, and `code_chars` of the code."""
    symptoms = ", ".join(jload(t["symptoms"], [])) or "none"
    lines = [f"TRACE {t['id']}: failed {t['slug']} (block {m.label(t['origin'])}) | {t['graded']} via {t['via']}"
             f" | symptoms: {symptoms} | " + (f"confirmed: {m.label(t['confirmed'])}" if t["confirmed"]
                                              else "not confirmed"),
             "Suspects, most likely first (score | state | path from the failed block):"]
    for k, s in enumerate(t["suspects"][:5], 1):
        state = m.state(s["block_id"]) if s["block_id"] in m.blocks else "?"
        path = " > ".join(m.blocks[p]["code"] if p in m.blocks else p for p in s.get("path", []))
        lines.append(f"{k}. {m.label(s['block_id'])} | {s.get('score', 0):.2f} | {state} | {path}: "
                     f"{_one_line(s.get('why', ''), 200)}")
    ai = jload(t["ai"], None)
    if ai:
        where = _local(m.track["id"], ai.get("prop_id") or ai.get("block_id") or "")
        lines.append(f"AI diagnosis ({where}): {_one_line(ai.get('summary', ''), 400)}"
                     f" Next: {_one_line(ai.get('next_step', ''), 200)}")
    if code_chars and t["code"].strip():
        lines += ["The learner's code:", _clip_code(t["code"], code_chars)]
    return "\n".join(lines)


def _problem(con: sqlite3.Connection, m: _Map, slug: str) -> dict:
    """Title, difficulty, blocks and last attempts of a problem. Its statement is deliberately not read."""
    p = one(con, "SELECT slug, title, diff FROM problem WHERE slug = ?", (slug,))
    labels = [r for r in rows(con, "SELECT block_id, role, tier, cue, trap FROM block_problem WHERE slug = ?"
                                   " ORDER BY role, block_id", (slug,)) if r["block_id"] in m.blocks]
    if not p and not labels:
        raise ValueError(f"No problem {slug} in track {m.track['id']}.")
    primary = next((r for r in labels if r["role"] == "primary"), None)
    return {"slug": slug, "title": p["title"] if p else slug, "diff": p["diff"] if p else "?",
            "primary": primary["block_id"] if primary else None, "label": primary,
            "requires": [r["block_id"] for r in labels if r["role"] == "requires"],
            "attempts": rows(con, f"SELECT day, origin, verdict, symptoms, {GRADE_COLUMNS.format(a='')} FROM attempt"
                                  " WHERE slug = ? ORDER BY ts DESC, id DESC LIMIT 5", (slug,))}


def _grade(a: dict) -> tuple[str, str]:
    """(grade, miss) of an attempt row with GRADE_COLUMNS, origin and verdict: as stored; for a counted row stored
    before grades were, its imported record's, else grades.derive's; ('', '') for an attempt that does not count."""
    if not a["counts"]:
        return "", ""
    grade, miss = a["grade"], a["miss"]
    if grade not in grades.GRADES and a["origin"] == "legacy":
        grade, miss = grades.from_legacy(jload(a["detail"], {}))
    if grade not in grades.GRADES:
        grade = grades.derive(a["verdict"], a["help"])
    return grade, "" if grade == "clean" else miss


def _graded(a: dict) -> str:
    """What an attempt came to, in a few characters: the grade with what was missing after a slash ('clean',
    'hint/idea'), after the verdict when it is a fail ('wrong fail/boundary'); the bare verdict for an attempt that
    does not count (a local run that passed)."""
    grade, miss = _grade(a)
    if not grade:
        return a["verdict"]
    mark = grade + (f"/{miss}" if miss else "")
    return mark if grade in grades.SOLVED else f"{a['verdict']} {mark}"


def _attempt(a: dict, what: str = "") -> str:
    """One attempt on one line: day, `what` it was on (when the line needs to say), origin, grade, symptoms."""
    symptoms = jload(a["symptoms"], [])
    return f"{a['day']} {what}{a['origin']} {_graded(a)}" + (f" [{', '.join(symptoms)}]" if symptoms else "")


def _problem_text(m: _Map, p: dict) -> str:
    head = f'PROBLEM {p["slug"]} "{p["title"]}" | {p["diff"]}'
    if p["primary"]:
        head += f" | primary block {m.label(p['primary'])} (tier {p['label']['tier']})"
    if p["requires"]:
        head += " | also requires " + ", ".join(m.label(b) for b in p["requires"])
    lines = [head]
    label = p["label"] or {}
    hints = [f"{name}: {_one_line(label[key], 200)}" for name, key in (("Cue", "cue"), ("Trap", "trap"))
             if label.get(key)]
    if hints:
        lines.append(" | ".join(hints))
    lines.append("Attempts, newest first: " + ("; ".join(_attempt(a) for a in p["attempts"]) or "none"))
    return "\n".join(lines)


def _recent(con: sqlite3.Connection, m: _Map, n: int) -> str:
    """The last n attempts on the track, newest first."""
    attempts = rows(con, f"SELECT day, slug, block_id, origin, verdict, symptoms, {GRADE_COLUMNS.format(a='')}"
                         " FROM attempt WHERE track = ? ORDER BY ts DESC, id DESC LIMIT ?", (m.track["id"], n))
    if not attempts:
        return "RECENT ATTEMPTS on this track: none yet"
    lines = ["RECENT ATTEMPTS on this track, newest first:"]
    for a in attempts:
        block = f" ({m.blocks[a['block_id']]['code']})" if a["block_id"] in m.blocks else ""
        lines.append(_attempt(a, f"{a['slug']}{block} "))
    return "\n".join(lines)
