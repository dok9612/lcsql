"""The map as compact text for a model: a token-budgeted index, never the whole database.

`pack` writes one line per block, expands the block in focus to its propositions, adds the blocks nearest to it at
medium detail, then the trace, the problem and the latest attempts when they are asked for. Sections that do not
fit the budget are dropped, least relevant first. The text depends only on the database, so the same focus gives the
same text and a provider can cache it as a prompt prefix. Problem statements are never included.
"""
from __future__ import annotations

import sqlite3
from dataclasses import dataclass

from .db import jload, one, rows

CHARS_PER_TOKEN = 4          # the estimate used for the budget: tokens = characters / 4
INDEX_SHARE = 2              # the full one-line-per-block index may take at most 1/INDEX_SHARE of the budget
NEAR_IN_INDEX = 12           # blocks around the focus that keep their index line when the index is collapsed
NEAR_EXPANDED = 5            # blocks around the focus shown with definition and propositions
BAR_CHARS = 240              # the next milestone's bar in the header is cut to this many characters
TIER_ORDER = {"learn": 0, "practice": 1, "cold": 2}
STATUS_ORDER = {"failed": 0, "accepted": 1, "unseen": 2}

SYSTEM_PROMPT = """\
You are the tutor inside blocks, a local app in which one learner works through a curriculum drawn as a map of \
concept blocks and practises each block on LeetCode problems. The MAP below is your view of that map and of what \
the learner has done. It is a compact index, not the whole curriculum: answer from it, and when a question needs \
something it does not show, say so and name the block the learner should open.

How the map works: a block holds a few propositions (axiom, definition, derived, trap). "needs" means the upper \
block cannot be done without the lower one; "helps" means it is easier with it. A block is unseen, weak, shaky or \
solid, from the learner's attempts. When the track is staged, each block belongs to one milestone (m1, m2, …: the \
earliest stage toward the goal that needs it), and a milestone is reached when every block of it and of the earlier \
ones is solid. The MAP gives one line per milestone: its solid blocks out of its total, whether it is reached, next \
or later, and for the next one its bar (what the learner can do once it is reached).

How to tutor:
- Name a block by its code and short name, like S3.2 Keep every entity; the app turns codes into links. Name a \
problem by its slug.
- Derive, do not assert. Take one reasoning step at a time, each from a proposition the learner already holds, and \
say which one.
- When it is cheap, ask the learner to predict the result or the next step before you explain it: one question, \
then stop and wait.
- Asked what to do next, point at the open edge (blocks that are not solid whose needs are all solid): first the \
open blocks of the earliest milestone not reached yet (the one marked next), most important first, and only then \
blocks of later milestones. Say which milestone the step works toward. After a failure, point at the weak or shaky \
blocks under the failed one, starting with the trace's suspects, and say what in the code or the symptoms points \
there.
- Practice is for recognising cues: when you suggest a problem, do not say which technique solves it. Do not \
suggest `cold` problems; they are held back as unseen tests.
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
         trace_id: int | None = None, budget_tokens: int = 2500) -> str:
    """The map as compact text for a model: a header (goal, counts, one line per milestone when the track has
    milestones, the open edge), one line per block (code short | level and milestone | state p | needs codes), the
    focus block and its closest relations expanded to propositions, the trace if given, the last few attempts.
    Never longer than budget_tokens * 4 characters. Raises ValueError for a track, block, problem or trace that
    does not exist."""
    m = _load(con, track)
    trace = _trace(con, trace_id) if trace_id is not None else None
    problem = _problem(con, m, slug) if slug else None
    focus = block_id or (trace and trace["origin"]) or (problem and problem["primary"]) or None
    if focus and focus not in m.blocks:
        raise ValueError(f"No block {focus} in track {track}.")
    near = _nearest(con, m, focus, NEAR_IN_INDEX) if focus else []
    suspects = [s["block_id"] for s in trace["suspects"][:3]] if trace else []
    expand = [b for b in dict.fromkeys(suspects + near[:NEAR_EXPANDED]) if b in m.blocks and b != focus]

    # Sections as (priority, variants richest first), listed in reading order: what changes least often comes first.
    limit = budget_tokens * CHARS_PER_TOKEN
    header = _header(m)
    sections = [(0, [header, header[:max(limit - 2, 0)]]),
                (4, _index(m, focus, near, limit))]
    if focus:
        sections.append((1, [_focus(con, m, focus, detail) for detail in (2, 1, 0)]))
    for i, b in enumerate(expand):
        sections.append((6 + i, [_related(con, m, b, props=True), _related(con, m, b, props=False)]))
    if problem:
        sections.append((3, [_problem_text(m, problem)]))
    if trace:
        sections.append((2, [_trace_text(m, trace, code_chars) for code_chars in (1200, 400, 0)]))
    sections.append((5, [_recent(con, m, 8), _recent(con, m, 4)]))
    return _fit(sections, limit)


def _fit(sections: list[tuple[int, list[str]]], limit: int) -> str:
    """Join sections (given in reading order) within `limit` characters. The most important sections claim room
    first, each with its richest variant that still fits; a section with no variant that fits is dropped."""
    chosen: dict[int, str] = {}
    left = limit
    for i in sorted(range(len(sections)), key=lambda i: (sections[i][0], i)):
        for text in sections[i][1]:
            if text and len(text) + 2 <= left:
                chosen[i] = text
                left -= len(text) + 2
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
    reached = True
    for pos, ms in enumerate(milestones):
        states = [b["state"] for b in blocks if b["milestone"] == ms["id"]]
        reached = reached and all(s == "solid" for s in states)   # this one and every earlier one, wholly solid
        ms.update(pos=pos, blocks=len(states), solid=states.count("solid"), reached=reached)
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


def _header(m: _Map) -> str:
    counts = {s: sum(b["state"] == s for b in m.blocks.values()) for s in ("solid", "shaky", "weak", "unseen")}
    solid = {i for i, b in m.blocks.items() if b["state"] == "solid"}
    edge = sorted((b for i, b in m.blocks.items() if i not in solid and all(n in solid for n in m.needs(i))),
                  key=lambda b: (m.stage(b["id"]), -b["weight"], b["level"], b["pos"], b["id"]))
    more = f" (+{len(edge) - 8} more)" if len(edge) > 8 else ""
    lines = [f"MAP of track {m.track['id']} ({m.track['name']}). Goal: {_one_line(m.track['goal'], 300)}",
             "Block line: code short name | level (L0 has no prerequisites)" + " and milestone" * bool(m.milestones)
             + " | state and p, the estimated probability the block is held | the blocks it needs.",
             f"{len(m.blocks)} blocks: " + ", ".join(f"{n} {s}" for s, n in counts.items()) + "."]
    if not m.milestones:
        shown = "; ".join(m.label(b["id"]) for b in edge[:8]) or "none"
        return "\n".join(lines + [f"Open edge (not solid, every need solid), most important first: {shown}{more}"])
    nxt = next((ms["id"] for ms in m.milestones if not ms["reached"]), None)
    lines.append("Milestones in order; one is reached when it and every earlier one are wholly solid:")
    for ms in m.milestones:                              # one compact line each; the bar only for the next one
        status = "reached" if ms["reached"] else "next" if ms["id"] == nxt else "later"
        bar = f" | bar: {_one_line(ms['bar'], BAR_CHARS)}" if ms["id"] == nxt and ms["bar"].strip() else ""
        lines.append(f"{ms['id']} {_one_line(ms['name'], 24)} | {ms['solid']}/{ms['blocks']} solid | {status}{bar}")
    groups: dict[str, list[str]] = {}                    # the open edge by milestone, earliest milestone first
    for b in edge[:8]:
        groups.setdefault(b["milestone"], []).append(m.label(b["id"]))
    shown = " · ".join(f"{ms}: " + "; ".join(labels) for ms, labels in groups.items()) or "none"
    return "\n".join(lines + [
        f"Open edge (not solid, every need solid), earliest milestone first, then most important: {shown}{more}"])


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


def _props(con: sqlite3.Connection, m: _Map, block_id: str, full: bool) -> list[str]:
    """A block's propositions, one per line. `full` adds each one's premises, reasoning step and example."""
    track = m.track["id"]
    props = rows(con, "SELECT id, kind, text, example, why FROM prop WHERE block_id = ? ORDER BY pos, id", (block_id,))
    premises: dict[str, list[str]] = {}
    for c in rows(con, "SELECT c.conclusion, c.premise FROM chain c JOIN prop p ON p.id = c.conclusion"
                       " WHERE p.block_id = ? ORDER BY c.conclusion, c.premise", (block_id,)):
        premises.setdefault(c["conclusion"], []).append(_local(track, c["premise"]).removeprefix(
            _local(track, block_id) + "/"))
    lines = []
    for p in props:
        line = f"- {p['id'].rsplit('/', 1)[-1]} {p['kind']}"
        if full and p["id"] in premises:
            line += " from " + " + ".join(premises[p["id"]])
        line += f": {_one_line(p['text'], 300)}"
        if full and p["why"]:
            line += f" | why: {_one_line(p['why'], 200)}"
        if full and p["example"]:
            line += f" | e.g. {_one_line(p['example'], 120)}"
        lines.append(line)
    return lines


def _focus(con: sqlite3.Connection, m: _Map, block_id: str, detail: int) -> str:
    """The focus block expanded. detail 2: everything; 1: without its problems and what it unlocks; 0: the
    definition and bare propositions only."""
    b = m.blocks[block_id]
    chapter = f"{b['chapter']} {m.chapters.get(b['chapter'], '')}".strip()
    stage = next((f" | milestone {ms['id']} {ms['name']}" for ms in m.milestones if ms["id"] == b["milestone"]), "")
    lines = [f"FOCUS {m.label(block_id)}: {b['name']}",
             f"{b['kind']} | chapter {chapter} | L{b['level']}{stage} | effort {b['effort']} | {m.state(block_id)}"
             f" ({b['n_pass']} pass, {b['n_fail']} fail)",
             f"Definition: {_one_line(b['definition'], 400)}"]
    if detail and b["motivation"]:
        lines.append(f"Motivation: {_one_line(b['motivation'], 300)}")
    if detail and jload(b["cues"], []):
        lines.append("Cues: " + "; ".join(_one_line(c, 120) for c in jload(b["cues"], [])))
    if detail and jload(b["symptoms"], []):
        lines.append("Symptoms that point here: " + ", ".join(jload(b["symptoms"], [])))
    props = _props(con, m, block_id, full=bool(detail))
    if props:
        lines += ["Propositions:"] + props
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
    """The block's primary problems with their status: counts, then up to 10 lines (failed, accepted, unseen).
    Cold problems the learner has not tried are only counted: they are held back as unseen tests."""
    problems = rows(con, """
        SELECT bp.slug, bp.tier, bp.pos, COALESCE(p.diff, '?') AS diff,
               (SELECT a.verdict FROM attempt a WHERE a.slug = bp.slug AND a.counts = 1
                ORDER BY a.ts DESC, a.id DESC LIMIT 1) AS verdict
        FROM block_problem bp LEFT JOIN problem p ON p.slug = bp.slug
        WHERE bp.block_id = ? AND bp.role = 'primary'""", (block_id,))
    if not problems:
        return []
    for p in problems:
        p["status"] = "unseen" if p["verdict"] is None else "accepted" if p["verdict"] == "accepted" else "failed"
    problems.sort(key=lambda p: (STATUS_ORDER[p["status"]], TIER_ORDER.get(p["tier"], 3), p["pos"], p["slug"]))
    counts = ", ".join(f"{sum(p['status'] == s for p in problems)} {s}" for s in ("accepted", "failed", "unseen"))
    held_back = sum(p["tier"] == "cold" and p["status"] == "unseen" for p in problems)
    shown = [p for p in problems if p["tier"] != "cold" or p["status"] != "unseen"][:10]
    return [f"Problems (slug | difficulty | tier | status): {len(problems)} primary: {counts}; {held_back} of the "
            "unseen are cold, held back"] + [f"- {p['slug']} | {p['diff']} | {p['tier']} | {p['status']}" for p in shown]


def _related(con: sqlite3.Connection, m: _Map, block_id: str, props: bool) -> str:
    """A block near the focus at medium detail: its definition, and its propositions when `props`."""
    b = m.blocks[block_id]
    stage = f" {b['milestone']}" if b["milestone"] else ""
    lines = [f"NEAR {m.label(block_id)}: {b['name']} | L{b['level']}{stage} | {m.state(block_id)}",
             f"Definition: {_one_line(b['definition'], 300)}"]
    return "\n".join(lines + (_props(con, m, block_id, full=False) if props else []))


def _trace(con: sqlite3.Connection, trace_id: int) -> dict:
    t = one(con, """
        SELECT t.id, t.origin, t.suspects, t.ai, t.confirmed, a.slug, a.verdict, a.origin AS via, a.symptoms, a.code
        FROM trace t JOIN attempt a ON a.id = t.attempt_id WHERE t.id = ?""", (trace_id,))
    if not t:
        raise ValueError(f"No trace {trace_id}.")
    t["suspects"] = jload(t["suspects"], [])
    return t


def _trace_text(m: _Map, t: dict, code_chars: int) -> str:
    """The failed attempt, its ranked suspects, the AI diagnosis if there is one, and `code_chars` of the code."""
    symptoms = ", ".join(jload(t["symptoms"], [])) or "none"
    lines = [f"TRACE {t['id']}: failed {t['slug']} (block {m.label(t['origin'])}) | {t['verdict']} via {t['via']}"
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
            "attempts": rows(con, "SELECT day, origin, verdict, symptoms FROM attempt WHERE slug = ?"
                                  " ORDER BY ts DESC, id DESC LIMIT 5", (slug,))}


def _attempt(a: dict, what: str = "") -> str:
    """One attempt on one line: day, `what` it was on (when the line needs to say), origin, verdict, symptoms."""
    symptoms = jload(a["symptoms"], [])
    return f"{a['day']} {what}{a['origin']} {a['verdict']}" + (f" [{', '.join(symptoms)}]" if symptoms else "")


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
    attempts = rows(con, "SELECT day, slug, block_id, origin, verdict, symptoms FROM attempt WHERE track = ?"
                         " ORDER BY ts DESC, id DESC LIMIT ?", (m.track["id"], n))
    if not attempts:
        return "RECENT ATTEMPTS on this track: none yet"
    lines = ["RECENT ATTEMPTS on this track, newest first:"]
    for a in attempts:
        block = f" ({m.blocks[a['block_id']]['code']})" if a["block_id"] in m.blocks else ""
        lines.append(_attempt(a, f"{a['slug']}{block} "))
    return "\n".join(lines)
