"""Curriculum files: validate curricula/<track>/curriculum.json, lint it, and load it into the database.

The file format is template/curriculum.schema.json. `validate` adds the checks a JSON Schema cannot express
(references resolve, the needs-graph has no cycle, every premise sits in the block or under it, no proposition
rests on itself, no block needs a block of a later milestone, a problem turns only on propositions of its own
blocks). `lint` reports what is loadable but unfinished or weak: the quality rules of template/TEMPLATE.md
that need no judgement. `load` replaces a track's curriculum rows and leaves problems and activity alone.

  uv run python -m blocks.curriculum lint FILE [--summary] [--strict]
  uv run python -m blocks.curriculum evidence FILE [--write]
"""
from __future__ import annotations

import json
import re
import sqlite3
import sys
import time
from pathlib import Path

from . import config
from .db import jdump

SCHEMA_PATH = config.ROOT / "template" / "curriculum.schema.json"


def read(path: Path | str) -> dict:
    return json.loads(Path(path).read_text())


def path_for(track: str) -> Path:
    return config.CURRICULA / track / "curriculum.json"


def levels(block_ids: list[str], needs: list[tuple[str, str]]) -> dict[str, int]:
    """Depth of every block: 0 with no hard prerequisite, else 1 + the deepest prerequisite. `needs` holds (from, to).
    Raises ValueError naming a cycle if there is one."""
    pre: dict[str, list[str]] = {b: [] for b in block_ids}
    for a, b in needs:
        if a in pre and b in pre:
            pre[b].append(a)
    out: dict[str, int] = {}
    state: dict[str, int] = {}                           # 1 = on the stack, 2 = done

    def visit(b: str, trail: list[str]) -> int:
        if state.get(b) == 2:
            return out[b]
        if state.get(b) == 1:
            raise ValueError("cycle in needs: " + " -> ".join(trail[trail.index(b):] + [b]))
        state[b] = 1
        out[b] = 1 + max((visit(a, trail + [b]) for a in pre[b]), default=-1)
        state[b] = 2
        return out[b]

    for b in block_ids:
        visit(b, [])
    return out


def validate(doc: dict) -> list[str]:
    """Every problem found, as sentences. An empty list means the file can be loaded."""
    errs: list[str] = []
    try:
        import jsonschema
        v = jsonschema.Draft202012Validator(json.loads(SCHEMA_PATH.read_text()))
        for e in sorted(v.iter_errors(doc), key=lambda e: list(e.absolute_path)):
            errs.append("schema: /" + "/".join(str(p) for p in e.absolute_path) + ": " + e.message[:200])
    except ImportError:                                   # jsonschema is a dependency; this is for bare scripts
        pass
    if errs:
        return errs

    ids = [b["id"] for b in doc["blocks"]]
    seen: set[str] = set()
    for i in ids:
        if i in seen:
            errs.append(f"block {i} is defined twice")
        seen.add(i)
    chapters: set[str] = set()
    for c in doc["chapters"]:
        if c["id"] in chapters:
            errs.append(f"chapter {c['id']!r} is defined twice")
        chapters.add(c["id"])
    symptoms = set((doc["track"].get("symptoms") or {}).keys())
    for b in doc["blocks"]:
        if b["chapter"] not in chapters:
            errs.append(f"block {b['id']}: chapter {b['chapter']!r} is not in chapters")
        for s in b.get("symptoms", []):
            if s not in symptoms:
                errs.append(f"block {b['id']}: symptom {s!r} is not in track.symptoms")

    needs: list[tuple[str, str]] = []
    pairs: set[tuple[str, str, str]] = set()
    for e in doc["edges"]:
        for end in ("from", "to"):
            if e[end] not in seen:
                errs.append(f"edge {e['from']} -> {e['to']}: {e[end]} is not a block")
        if e["from"] == e["to"]:
            errs.append(f"edge {e['from']} -> {e['to']}: a block cannot link to itself")
        k = (e["from"], e["to"], e["kind"])
        if k in pairs:
            errs.append(f"edge {e['from']} -> {e['to']} ({e['kind']}) is listed twice")
        pairs.add(k)
        if e["kind"] == "needs":
            needs.append((e["from"], e["to"]))
    lv: dict[str, int] = {}
    try:
        lv = levels(ids, needs)
    except ValueError as ex:
        errs.append(str(ex))

    errs += _milestone_errors(doc, needs)

    has_need = {b for _, b in needs}
    prop_block: dict[str, str] = {}
    for b in doc["blocks"]:
        if b["kind"] == "foundation" and b["id"] in has_need:
            errs.append(f"block {b['id']}: a foundation cannot have a 'needs' edge into it")
        for p in b.get("props", []):
            if p["id"] in prop_block:
                errs.append(f"proposition {p['id']} is defined twice")
            if p["id"].split("/")[0] != b["id"]:
                errs.append(f"proposition {p['id']}: its id must start with its block's id {b['id']}/")
            prop_block[p["id"]] = b["id"]
    # everything a block may build on: its hard prerequisites, transitively
    pre: dict[str, set[str]] = {i: set() for i in ids}
    for a, b in needs:
        if a in pre and b in pre:
            pre[b].add(a)
    closure: dict[str, set[str]] = {}

    def below(b: str) -> set[str]:
        if b not in closure:
            closure[b] = set()
            acc: set[str] = set()
            for a in pre[b]:
                acc |= {a} | below(a)
            closure[b] = acc
        return closure[b]

    if lv:
        for b in doc["blocks"]:
            for p in b.get("props", []):
                frm = p.get("from", [])
                if p["kind"] == "derived" and not frm:
                    errs.append(f"proposition {p['id']}: derived, but has no premises in 'from'")
                if p["kind"] in ("axiom", "definition") and frm:
                    errs.append(f"proposition {p['id']}: an {p['kind']} is accepted as is and takes no premises")
                if frm and not p.get("why"):
                    errs.append(f"proposition {p['id']}: has premises but no 'why' (the reasoning step)")
                for q in frm:
                    if q not in prop_block:
                        errs.append(f"proposition {p['id']}: premise {q} does not exist")
                    elif q == p["id"]:
                        errs.append(f"proposition {p['id']}: cannot be its own premise")
                    elif prop_block[q] != b["id"] and prop_block[q] not in below(b["id"]):
                        errs.append(f"proposition {p['id']}: premise {q} is in block {prop_block[q]}, which "
                                    f"{b['id']} does not need (add a 'needs' edge or drop the premise)")

    # a proposition that rests on itself, through any number of steps, proves nothing
    prem = {p["id"]: [q for q in p.get("from", []) if q in prop_block and q != p["id"]]
            for b in doc["blocks"] for p in b.get("props", [])}
    mark: dict[str, int] = {}                            # 1 = on the stack, 2 = done

    def walk(p: str, trail: list[str]) -> None:
        if mark.get(p) == 2:
            return
        if mark.get(p) == 1:
            errs.append("circular reasoning: " + " <- ".join(trail[trail.index(p):] + [p]))
            return
        mark[p] = 1
        for q in prem.get(p, []):
            walk(q, trail + [p])
        mark[p] = 2

    for p in prem:
        walk(p, [])

    for pr in doc.get("problems", []):
        if pr["primary"] not in seen:
            errs.append(f"problem {pr['slug']}: primary block {pr['primary']} does not exist")
        for r in pr.get("requires", []):
            if r not in seen:
                errs.append(f"problem {pr['slug']}: required block {r} does not exist")
            elif r == pr["primary"]:
                errs.append(f"problem {pr['slug']}: its primary block is also in requires")
        for q in pr.get("props", []):
            if q not in prop_block:
                errs.append(f"problem {pr['slug']}: proposition {q} does not exist")
            elif prop_block[q] != pr["primary"] and prop_block[q] not in pr.get("requires", []):
                errs.append(f"problem {pr['slug']}: proposition {q} is in block {prop_block[q]}, which is neither "
                            f"the problem's primary block nor one it requires")
    slugs = [pr["slug"] for pr in doc.get("problems", [])]
    for s in {s for s in slugs if slugs.count(s) > 1}:
        errs.append(f"problem {s} is labelled twice")
    return errs


def _milestone_errors(doc: dict, needs: list[tuple[str, str]]) -> list[str]:
    """The milestone rules: ids are unique; when the file has milestones every block names one of them; a block's
    `needs` are all in the same or an earlier milestone. A file without milestones has none on its blocks."""
    errs: list[str] = []
    order: dict[str, int] = {}                           # milestone id -> position
    name: dict[str, str] = {}
    for m in doc.get("milestones") or []:
        if m["id"] in order:
            errs.append(f"milestone {m['id']!r} is defined twice")
            continue
        order[m["id"]] = len(order)
        name[m["id"]] = m["name"]
    at: dict[str, str] = {}                              # block id -> its milestone, when that milestone exists
    for b in doc["blocks"]:
        ms = b.get("milestone")
        if not order:
            if ms is not None:
                errs.append(f"block {b['id']}: milestone {ms!r}, but the file defines no milestones")
        elif ms is None:
            errs.append(f"block {b['id']}: no milestone; the file has milestones, so every block names one "
                        f"({', '.join(order)})")
        elif ms not in order:
            errs.append(f"block {b['id']}: milestone {ms!r} is not in milestones ({', '.join(order)})")
        else:
            at[b["id"]] = ms
    for a, b in needs:
        if a in at and b in at and order[at[a]] > order[at[b]]:
            errs.append(f"edge {a} -> {b} (needs): {b} is in milestone {at[b]} ({name[at[b]]}) but needs {a}, which "
                        f"is in the later milestone {at[a]} ({name[at[a]]}); move {a} to {at[b]} or earlier, or "
                        f"{b} to {at[a]} or later")
    return errs


def load(con: sqlite3.Connection, doc: dict) -> dict:
    """Replace the track's curriculum with `doc` (already valid). Returns counts."""
    errs = validate(doc)
    if errs:
        raise ValueError("curriculum is not valid:\n  " + "\n  ".join(errs[:40]))
    t = doc["track"]
    tid = t["id"]
    gid = lambda local: f"{tid}:{local}"                 # noqa: E731  (global id)
    needs = [(e["from"], e["to"]) for e in doc["edges"] if e["kind"] == "needs"]
    lv = levels([b["id"] for b in doc["blocks"]], needs)

    with con:
        con.execute("DELETE FROM block_problem WHERE block_id IN (SELECT id FROM block WHERE track = ?)", (tid,))
        con.execute("DELETE FROM track WHERE id = ?", (tid,))   # cascades to chapter, milestone, block, prop, chain, edge
        con.execute("INSERT INTO track (id, name, goal, lang, symptoms, version, loaded_at) VALUES (?,?,?,?,?,?,?)",
                    (tid, t["name"], t["goal"], t.get("lang") or config.TRACK_LANG.get(tid, ""),
                     jdump(t.get("symptoms") or {}), doc["format"], time.time()))
        for i, c in enumerate(doc["chapters"]):
            con.execute("INSERT INTO chapter (track, id, name, pos) VALUES (?,?,?,?)", (tid, c["id"], c["name"], i))
        milestones = doc.get("milestones") or []             # a file without milestones leaves the track with none
        for i, m in enumerate(milestones):
            con.execute("INSERT INTO milestone (track, id, name, description, bar, pos) VALUES (?,?,?,?,?,?)",
                        (tid, m["id"], m["name"], m.get("description", ""), m.get("bar", ""), i))
        for i, b in enumerate(doc["blocks"]):
            con.execute(
                "INSERT INTO block (id, track, code, chapter, name, short, kind, definition, motivation, cues, symptoms,"
                " effort, weight, level, pos, milestone) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (gid(b["id"]), tid, b["id"], b["chapter"], b["name"], b["short"], b["kind"], b["definition"],
                 b.get("motivation", ""), jdump(b.get("cues", [])), jdump(b.get("symptoms", [])),
                 b.get("effort", 2), b.get("weight", 0), lv[b["id"]], i, b.get("milestone", "") if milestones else ""))
        n_props = n_chain = 0
        for b in doc["blocks"]:
            for j, p in enumerate(b.get("props", [])):
                con.execute("INSERT INTO prop (id, block_id, pos, kind, text, example, why) VALUES (?,?,?,?,?,?,?)",
                            (gid(p["id"]), gid(b["id"]), j, p["kind"], p["text"], p.get("example", ""), p.get("why", "")))
                n_props += 1
        for b in doc["blocks"]:
            for p in b.get("props", []):
                for q in p.get("from", []):
                    con.execute("INSERT INTO chain (conclusion, premise) VALUES (?,?)", (gid(p["id"]), gid(q)))
                    n_chain += 1
        for e in doc["edges"]:
            con.execute("INSERT INTO edge (src, dst, kind, why, weight, evidence) VALUES (?,?,?,?,?,?)",
                        (gid(e["from"]), gid(e["to"]), e["kind"], e["why"],
                         e.get("weight", {"needs": 1.0, "helps": 0.4, "relates": 0.25}[e["kind"]]), e.get("evidence")))
        pos: dict[str, int] = {}
        n_links = 0
        for pr in doc.get("problems", []):
            k = pos[pr["primary"]] = pos.get(pr["primary"], 0) + 1
            con.execute("INSERT OR REPLACE INTO block_problem (block_id, slug, role, tier, pos, cue, trap)"
                        " VALUES (?,?,?,?,?,?,?)", (gid(pr["primary"]), pr["slug"], "primary", pr.get("tier", "practice"),
                                                    k, pr.get("cue", ""), pr.get("trap", "")))
            for r in pr.get("requires", []):
                con.execute("INSERT OR REPLACE INTO block_problem (block_id, slug, role, tier, pos) VALUES (?,?,?,?,?)",
                            (gid(r), pr["slug"], "requires", pr.get("tier", "practice"), k))
            for j, q in enumerate(pr.get("props", [])):         # the old rows went with the track's propositions
                con.execute("INSERT OR IGNORE INTO problem_prop (slug, prop_id, pos) VALUES (?,?,?)",
                            (pr["slug"], gid(q), j))
                n_links += 1
    return {"track": tid, "blocks": len(doc["blocks"]), "props": n_props, "chains": n_chain,
            "edges": len(doc["edges"]), "problems": len(doc.get("problems", [])), "milestones": len(milestones),
            "links": n_links}


def load_file(con: sqlite3.Connection, path: Path | str) -> dict:
    return load(con, read(path))


# ───────────────────────── lint: loadable, but is it finished and is it good? ─────────────────────────

HEDGES = ("usually", "often", "typically", "generally", "in most cases", "sometimes", "may", "might")
_HEDGE = re.compile(r"\b(" + "|".join(re.escape(h) for h in HEDGES) + r")\b", re.IGNORECASE)
MIN_PROPS, MAX_PROPS = 2, 8


def _hedges(text: str) -> list[str]:
    """The hedge words in `text`, each once, in order. 'May' with a capital inside a sentence is the month."""
    out: list[str] = []
    for m in _HEDGE.finditer(text):
        w = m.group(0)
        if w == "May" and text[:m.start()].rstrip()[-1:] not in ("", ".", ";", ":", "!", "?"):
            continue
        if w.lower() not in out:
            out.append(w.lower())
    return out


def _norm(text: str) -> str:
    return " ".join(re.sub(r"[^a-z0-9]+", " ", text.lower()).split())


def _under(ids: list[str], needs: list[tuple[str, str]]) -> dict[str, set[str]] | None:
    """Everything under each block along `needs`, or None when the needs-graph has a cycle."""
    try:
        lv = levels(ids, needs)
    except ValueError:
        return None
    pre: dict[str, set[str]] = {i: set() for i in ids}
    for a, b in needs:
        if a in pre and b in pre:
            pre[b].add(a)
    under: dict[str, set[str]] = {}
    for b in sorted(pre, key=lambda i: lv[i]):           # prerequisites are always at a lower level
        under[b] = set(pre[b])
        for a in pre[b]:
            under[b] |= under[a]
    return under


def _path(a: str, b: str, pre: dict[str, set[str]], under: dict[str, set[str]]) -> list[str]:
    """One needs-path a -> ... -> b that has at least one block in between, or []."""
    for c in sorted(pre[b]):
        if c != a and a in under[c]:
            tail = [b]
            while c != a:                                # walk down from c toward a
                tail.insert(0, c)
                c = a if a in pre[c] else next(x for x in sorted(pre[c]) if a in under[x])
            return [a] + tail
    return []


def lint_rules(doc: dict) -> list[tuple[str, str]]:
    """(rule, sentence) for every quality rule the file breaks. See `lint`."""
    out: list[tuple[str, str]] = []
    blocks = doc.get("blocks", [])
    ids = [b["id"] for b in blocks]
    edges = doc.get("edges", [])
    needs = [(e["from"], e["to"]) for e in edges if e.get("kind") == "needs"]
    has_need = {b for _, b in needs}

    if not (doc.get("track", {}).get("symptoms") or {}):
        out.append(("no-vocabulary", "track: symptoms is empty; define the track's failure vocabulary before "
                                     "blocks can point at it"))

    under = _under(ids, needs)
    primary: dict[str, list[str]] = {}
    for pr in doc.get("problems") or []:
        primary.setdefault(pr.get("primary", ""), []).append(pr.get("tier", "practice"))
        if pr.get("tier") == "learn" and under is not None and pr.get("primary") in under:
            far = [r for r in pr.get("requires", []) if r in under and r not in under[pr["primary"]]]
            if far:
                out.append(("learn-reaches-out", f"problem {pr['slug']}: tier 'learn' for {pr['primary']}, but it "
                            f"requires {', '.join(far)}, which {'is' if len(far) == 1 else 'are'} not under "
                            f"{pr['primary']}; a first contact needs nothing beyond the block and what it needs"))

    shorts: dict[str, list[str]] = {}
    for b in blocks:
        shorts.setdefault(_norm(b.get("short", "")), []).append(b["id"])

    for b in blocks:
        i = b["id"]
        for w in _hedges(b.get("definition", "")):
            out.append(("hedge", f"block {i}: its definition hedges with {w!r}; say exactly when it holds"))
        if not b.get("motivation", "").strip():
            out.append(("no-motivation", f"block {i}: no motivation (the task that cannot be done without it)"))
        cues = [c for c in b.get("cues", []) if c.strip()]
        if not cues:
            out.append(("no-cues", f"block {i}: no cues (the features of a task that should bring it to mind)"))
        if not b.get("symptoms"):
            out.append(("no-symptoms", f"block {i}: no symptoms (the failure signatures that point at it)"))
        names = {n for n in (_norm(b.get("name", "")), _norm(b.get("short", ""))) if len(n) >= 3}
        for c in cues:
            hit = next((n for n in sorted(names, key=len) if f" {n} " in f" {_norm(c)} "), None)
            if hit:
                out.append(("cue-names-block", f"block {i}: cue {c!r} contains the block's own name ({hit!r}); "
                                               "a cue is a feature of the task, not the name of the technique"))
        same = [x for x in shorts[_norm(b.get("short", ""))] if x != i]
        if same:
            out.append(("duplicate-short", f"block {i}: short {b.get('short', '')!r} is also the short of "
                                           + ", ".join(same)))
        if b.get("kind") == "derived" and i not in has_need:
            out.append(("derived-without-needs", f"block {i}: kind is 'derived' but no 'needs' edge leads into it; "
                                                 "it is a foundation, or an edge is missing"))

        props = b.get("props", [])
        if len(props) < MIN_PROPS:
            out.append(("few-props", f"block {i}: {len(props)} proposition{'s' * (len(props) != 1)}; a concept "
                                     f"needs at least {MIN_PROPS}"))
        if len(props) > MAX_PROPS:
            out.append(("many-props", f"block {i}: {len(props)} propositions; more than {MAX_PROPS} is a chapter, "
                                      "split it"))
        kinds = [p.get("kind") for p in props]
        if props and all(k in ("axiom", "definition") for k in kinds):
            out.append(("only-axioms", f"block {i}: every proposition is an axiom or a definition; that is a list, "
                                       "not a concept: derive what can be derived, state the trap"))
        elif props and b.get("kind") != "foundation" and "derived" not in kinds:
            out.append(("no-derived", f"block {i}: not a foundation, yet no proposition is derived; say what "
                                      "follows from the blocks under it"))
        at = {p["id"]: n for n, p in enumerate(props)}
        for n, p in enumerate(props):
            if p.get("kind") in ("axiom", "definition"):
                for w in _hedges(p.get("text", "")):
                    out.append(("hedge", f"proposition {p['id']}: {p['kind']} with the hedge word {w!r}; state the "
                                         "condition or split it until each part holds without exception"))
            late = [q for q in p.get("from", []) if at.get(q, -1) > n]
            if late:
                out.append(("premise-order", f"proposition {p['id']}: premise {', '.join(late)} is listed after "
                                             "it; put premises before what they imply"))

        if "problems" in doc:
            if i not in primary:
                out.append(("no-primary-problem", f"block {i}: no problem has it as primary; nothing can show "
                                                  "it is held"))
            elif "learn" not in primary[i]:
                out.append(("no-learn-problem", f"block {i}: {len(primary[i])} primary "
                                                f"problem{'s' * (len(primary[i]) != 1)}, none of tier 'learn' "
                                                "(first contact, plain cue)"))

    if under is not None:
        pre: dict[str, set[str]] = {i: set() for i in ids}
        for a, b in needs:
            if a in pre and b in pre:
                pre[b].add(a)
        for a, b in needs:
            via = _path(a, b, pre, under) if a in pre and b in pre else []
            if via:
                out.append(("redundant-needs", f"edge {a} -> {b} (needs): already implied by "
                                               + " -> ".join(via) + "; drop it"))

    out += _milestone_rules(doc)
    out += _link_rules(doc)

    kinds_of: dict[frozenset, list[tuple[str, str, str]]] = {}
    for e in edges:
        kinds_of.setdefault(frozenset((e["from"], e["to"])), []).append((e["from"], e["to"], e.get("kind", "")))
    for links in kinds_of.values():
        if len(links) > 1:
            a, b, _ = links[0]
            out.append(("double-link", f"blocks {a} and {b} are linked {len(links)} times ("
                        + ", ".join(f"{x} -> {y} {k}" for x, y, k in links) + "); keep the strongest one, or "
                        "'relates' when neither comes first"))
    return out


def _link_rules(doc: dict) -> list[tuple[str, str]]:
    """Problems linked to the propositions they turn on (problems[].props, written by `blocks link`). Checked only
    once the file has such links: a trap no problem springs teaches a mistake nobody gets to make, and a problem
    with no proposition leads back to nothing."""
    problems = doc.get("problems") or []
    used = {q for pr in problems for q in pr.get("props", [])}
    if not used:
        return []
    out: list[tuple[str, str]] = []
    with_props = {b["id"] for b in doc.get("blocks", []) if b.get("props")}
    for b in doc.get("blocks", []):
        for p in b.get("props", []):
            if p.get("kind") == "trap" and p["id"] not in used:
                out.append(("trap-unsprung", f"proposition {p['id']}: a trap that no problem turns on; label a problem "
                                             "that springs it, or drop it"))
    for pr in problems:
        if not pr.get("props") and pr.get("primary") in with_props:
            out.append(("problem-unlinked", f"problem {pr['slug']}: turns on no proposition of {pr['primary']}; run "
                                            "`blocks link` for that block, or move the problem"))
    return out


def _milestone_rules(doc: dict) -> list[tuple[str, str]]:
    """The milestone warnings of `lint`. Nothing for a file without milestones."""
    milestones = doc.get("milestones") or []
    if not milestones:
        return []
    out: list[tuple[str, str]] = []
    blocks = doc.get("blocks", [])
    first, last = milestones[0], milestones[-1]
    members: dict[str, list[str]] = {m["id"]: [] for m in milestones}
    for b in blocks:
        members.setdefault(b.get("milestone", ""), []).append(b["id"])
    learn = {pr.get("primary") for pr in doc.get("problems") or [] if pr.get("tier") == "learn"}
    for m in milestones:
        i, n = m["id"], len(members[m["id"]])
        if not m.get("bar", "").strip():
            out.append(("milestone-no-bar", f"milestone {i}: no bar (what the learner can do when it is reached, "
                                            "concretely enough to test themselves against)"))
        if not n:
            out.append(("empty-milestone", f"milestone {i}: no block is in it; give it the blocks its bar needs, "
                                           "or drop it"))
        elif "problems" in doc and not learn & set(members[i]):
            out.append(("milestone-no-learn", f"milestone {i}: none of its {n} block{'s' * (n != 1)} has a 'learn' "
                                              "problem; nothing in it can be met for the first time"))
    if len(milestones) > 1 and 2 * len(members[last["id"]]) > len(blocks):
        out.append(("last-milestone-heavy", f"milestone {last['id']}: holds {len(members[last['id']])} of "
                                            f"{len(blocks)} blocks, more than half; the last milestone is what is "
                                            "left over, not where most of the track is: move what the earlier "
                                            "bars need to the milestone that needs it"))
    for b in blocks:
        if b.get("kind") == "foundation" and b.get("milestone") != first["id"]:
            out.append(("foundation-not-first", f"block {b['id']}: a foundation in milestone "
                                                f"{b.get('milestone', '')}, not in the first ({first['id']}); the "
                                                "first milestone is the base everything else stands on"))
    return out


def lint(doc: dict) -> list[str]:
    """Warnings, as sentences, for a file that loads but breaks a quality rule that needs no judgement: hedge
    words in axioms and definitions; a block with no motivation, cues or symptoms, with fewer than 2 or more than
    8 propositions, with only axioms, or (not a foundation) with nothing derived; a cue that names its block; a
    `needs` edge a longer path already implies; a block with no primary or no `learn` problem; a `learn` problem
    that requires a block not under its own; a `short` used twice; a pair of blocks linked twice; a milestone
    with no bar, no block, or no `learn` problem among its blocks; a last milestone holding more than half of the
    blocks; a foundation outside the first milestone. An empty list does not mean the curriculum is good: the
    checks that need judgement are stage 8 of template/TEMPLATE.md."""
    return [msg for _, msg in lint_rules(doc)]


def evidence(doc: dict) -> dict[tuple[str, str], float | None]:
    """Measured strength of every needs / helps edge: the share of `to`'s primary problems that list `from` in
    `requires`. None when `to` has no primary problem (nothing to measure)."""
    prim: dict[str, list[set[str]]] = {}
    for pr in doc.get("problems") or []:
        prim.setdefault(pr["primary"], []).append(set(pr.get("requires", [])))
    out: dict[tuple[str, str], float | None] = {}
    for e in doc.get("edges", []):
        if e["kind"] == "relates":
            continue
        sets = prim.get(e["to"], [])
        out[(e["from"], e["to"])] = round(sum(e["from"] in s for s in sets) / len(sets), 3) if sets else None
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    p = argparse.ArgumentParser(prog="python -m blocks.curriculum", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    s = sub.add_parser("lint", help="validate, then print every quality warning")
    s.add_argument("file")
    s.add_argument("--summary", action="store_true", help="print only the count per rule")
    s.add_argument("--strict", action="store_true", help="exit 1 when there is any warning")
    s = sub.add_parser("evidence", help="measure every needs / helps edge from the problem labels")
    s.add_argument("file")
    s.add_argument("--write", action="store_true", help="store the measured values in the file's edges")
    a = p.parse_args(argv)

    doc = read(a.file)
    errs = validate(doc)
    if errs:
        print("\n".join(errs))
        print(f"{len(errs)} error{'s' * (len(errs) != 1)}: not loadable; fix these before linting")
        return 1
    if a.cmd == "lint":
        found = lint_rules(doc)
        if not a.summary:
            for _, msg in found:
                print(msg)
        count: dict[str, int] = {}
        for rule, _ in found:
            count[rule] = count.get(rule, 0) + 1
        n_props = sum(len(b.get("props", [])) for b in doc["blocks"])
        n_ms = len(doc.get("milestones") or [])
        print(f"valid: {len(doc['blocks'])} blocks, {n_props} propositions, {len(doc['edges'])} edges, "
              f"{len(doc.get('problems') or [])} problems" + (f", {n_ms} milestones" if n_ms else ""))
        print(f"{len(found)} warning{'s' * (len(found) != 1)}"
              + (": " + ", ".join(f"{n} {r}" for r, n in sorted(count.items(), key=lambda x: -x[1])) if found else ""))
        return 1 if (found and a.strict) else 0
    ev = evidence(doc)
    for e in doc["edges"]:
        k = (e["from"], e["to"])
        if e["kind"] != "relates":
            print(f"{e['from']} -> {e['to']} ({e['kind']}): "
                  + ("not measured" if ev[k] is None else f"{ev[k]:.3f}"))
            if a.write:
                e["evidence"] = ev[k]
    if a.write:
        Path(a.file).write_text(json.dumps(doc, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    sys.exit(main())
