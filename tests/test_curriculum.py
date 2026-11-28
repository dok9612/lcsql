"""blocks/curriculum.py: validate (every error class), lint (every warning), load, milestones (format, database
migration, scripts/assign_milestones.py), and the template's worked example."""
from __future__ import annotations

import copy
import importlib.util
import json
import re
import sqlite3
import subprocess
import sys

import pytest

from blocks import config, curriculum, db

EXAMPLE = config.ROOT / "template" / "example" / "curriculum.json"


def prop(pid, kind, text, frm=None, why="it follows in one step"):
    p = {"id": pid, "kind": kind, "text": text}
    if frm:
        p.update({"from": frm, "why": why})
    return p


def block(bid, kind, short, props, **kw):
    return {"id": bid, "chapter": "1", "name": f"The long name of {short}", "short": short, "kind": kind,
            "definition": f"What {short} is, and when it applies.", "motivation": "A task that fails without it.",
            "cues": ["the statement has a tell-tale feature"], "symptoms": ["wrong"], "props": props, **kw}


def base() -> dict:
    """A small curriculum that is valid and has no lint warning: a chain A1.1 -> A1.2 -> A1.3."""
    return {
        "format": 1,
        "track": {"id": "demo", "name": "Demo", "goal": "Solve the cold problems.",
                  "symptoms": {"wrong": "a wrong result", "slow": "too slow"}},
        "chapters": [{"id": "1", "name": "One"}],
        "blocks": [
            block("A1.1", "foundation", "Ground", [
                prop("A1.1/p1", "axiom", "Every x is a y."),
                prop("A1.1/p2", "definition", "A z is an x with a tail."),
                prop("A1.1/p3", "derived", "Every z is a y.", ["A1.1/p1", "A1.1/p2"]),
            ]),
            block("A1.2", "derived", "Middle", [
                prop("A1.2/p1", "definition", "A w is a z that is green."),
                prop("A1.2/p2", "derived", "Every w is a y.", ["A1.2/p1", "A1.1/p3"]),
                prop("A1.2/p3", "trap", "Not every y is a w.", ["A1.2/p2"]),
            ]),
            block("A1.3", "derived", "Top", [
                prop("A1.3/p1", "definition", "A v is a pair of w."),
                prop("A1.3/p2", "derived", "Both members of a v are y.", ["A1.3/p1", "A1.2/p2"]),
            ]),
        ],
        "edges": [
            {"from": "A1.1", "to": "A1.2", "kind": "needs", "why": "uses that every z is a y"},
            {"from": "A1.2", "to": "A1.3", "kind": "needs", "why": "uses that every w is a y"},
        ],
        "problems": [
            {"slug": "ground-one", "primary": "A1.1", "tier": "learn"},
            {"slug": "middle-one", "primary": "A1.2", "requires": ["A1.1"], "tier": "learn"},
            {"slug": "middle-two", "primary": "A1.2", "tier": "cold"},
            {"slug": "top-one", "primary": "A1.3", "requires": ["A1.2"], "tier": "learn"},
        ],
    }


def errors_after(change) -> str:
    doc = base()
    change(doc)
    return "\n".join(curriculum.validate(doc))


def rules_after(change) -> list[str]:
    doc = base()
    change(doc)
    assert curriculum.validate(doc) == [], "the lint fixture must stay loadable"
    return [rule for rule, _ in curriculum.lint_rules(doc)]


def b(doc, bid):
    return next(x for x in doc["blocks"] if x["id"] == bid)


def p(doc, pid):
    return next(x for blk in doc["blocks"] for x in blk["props"] if x["id"] == pid)


# ───────────────────────── validate ─────────────────────────

def test_base_is_valid_and_clean():
    assert curriculum.validate(base()) == []
    assert curriculum.lint(base()) == []


VALIDATE_CASES = {
    "schema: missing field": (lambda d: d["track"].pop("goal"), "schema: /track"),
    "schema: unknown field": (lambda d: b(d, "A1.1").update(colour="red"), "schema: /blocks/0"),
    "schema: short too long": (lambda d: b(d, "A1.1").update(short="x" * 21), "schema: /blocks/0/short"),
    "schema: bad edge kind": (lambda d: d["edges"][0].update(kind="requires"), "schema: /edges/0/kind"),
    "schema: bad prop id": (lambda d: p(d, "A1.1/p1").update(id="A1.1-p1"), "schema: /blocks/0/props/0/id"),
    "block twice": (lambda d: d["blocks"].append(copy.deepcopy(b(d, "A1.3")) | {"props": []}), "block A1.3 is defined twice"),
    "chapter twice": (lambda d: d["chapters"].append({"id": "1", "name": "Again"}), "chapter '1' is defined twice"),
    "unknown chapter": (lambda d: b(d, "A1.2").update(chapter="9"), "block A1.2: chapter '9' is not in chapters"),
    "unknown symptom": (lambda d: b(d, "A1.2").update(symptoms=["fanout"]), "symptom 'fanout' is not in track.symptoms"),
    "edge to nothing": (lambda d: d["edges"][0].update(to="A9.9"), "A9.9 is not a block"),
    "edge from nothing": (lambda d: d["edges"].append({"from": "Z1", "to": "A1.3", "kind": "helps", "why": "w"}), "Z1 is not a block"),
    "self link": (lambda d: d["edges"].append({"from": "A1.3", "to": "A1.3", "kind": "relates", "why": "w"}), "a block cannot link to itself"),
    "edge twice": (lambda d: d["edges"].append(dict(d["edges"][0])), "edge A1.1 -> A1.2 (needs) is listed twice"),
    "needs cycle": (lambda d: (b(d, "A1.1").update(kind="derived"),
                               d["edges"].append({"from": "A1.3", "to": "A1.1", "kind": "needs", "why": "w"})),
                    "cycle in needs: A1.1 -> A1.3 -> A1.2 -> A1.1"),
    "foundation with a need": (lambda d: b(d, "A1.2").update(kind="foundation"), "block A1.2: a foundation cannot have a 'needs' edge into it"),
    "prop twice": (lambda d: b(d, "A1.1")["props"].append(prop("A1.1/p1", "axiom", "Again.")), "proposition A1.1/p1 is defined twice"),
    "prop in the wrong block": (lambda d: p(d, "A1.2/p1").update(id="A1.1/p9"), "its id must start with its block's id A1.2/"),
    "derived without premises": (lambda d: (p(d, "A1.2/p2").pop("from"), p(d, "A1.2/p2").pop("why")), "proposition A1.2/p2: derived, but has no premises"),
    "axiom with premises": (lambda d: p(d, "A1.1/p1").update({"from": ["A1.1/p2"], "why": "w"}), "an axiom is accepted as is and takes no premises"),
    "definition with premises": (lambda d: p(d, "A1.1/p2").update({"from": ["A1.1/p1"], "why": "w"}), "an definition is accepted as is"),
    "premises without why": (lambda d: p(d, "A1.2/p2").pop("why"), "proposition A1.2/p2: has premises but no 'why'"),
    "premise missing": (lambda d: p(d, "A1.2/p2").update({"from": ["A1.1/p7"]}), "premise A1.1/p7 does not exist"),
    "own premise": (lambda d: p(d, "A1.2/p2").update({"from": ["A1.2/p2"]}), "proposition A1.2/p2: cannot be its own premise"),
    "premise from above": (lambda d: p(d, "A1.2/p2").update({"from": ["A1.3/p1"]}), "premise A1.3/p1 is in block A1.3, which A1.2 does not need"),
    "premise through helps only": (lambda d: d["edges"][0].update(kind="helps"), "premise A1.1/p3 is in block A1.1, which A1.2 does not need"),
    "circular reasoning": (lambda d: (p(d, "A1.1/p1").update({"kind": "derived", "from": ["A1.1/p3"], "why": "w"})),
                           "circular reasoning: A1.1/p1 <- A1.1/p3 <- A1.1/p1"),
    "primary missing": (lambda d: d["problems"][0].update(primary="A7.7"), "problem ground-one: primary block A7.7 does not exist"),
    "required missing": (lambda d: d["problems"][1].update(requires=["A7.7"]), "problem middle-one: required block A7.7 does not exist"),
    "primary in requires": (lambda d: d["problems"][1].update(requires=["A1.2"]), "problem middle-one: its primary block is also in requires"),
    "problem twice": (lambda d: d["problems"].append({"slug": "top-one", "primary": "A1.1"}), "problem top-one is labelled twice"),
}


@pytest.mark.parametrize("name", VALIDATE_CASES)
def test_validate_reports(name):
    change, expected = VALIDATE_CASES[name]
    assert expected in errors_after(change)


def test_validate_passes_premises_from_a_block_further_down():
    def change(d):
        p(d, "A1.3/p2")["from"] = ["A1.3/p1", "A1.1/p3"]        # A1.1 is under A1.3 through A1.2
    assert errors_after(change) == ""


def test_levels():
    lv = curriculum.levels(["a", "b", "c", "d"], [("a", "b"), ("b", "c"), ("a", "c")])
    assert lv == {"a": 0, "b": 1, "c": 2, "d": 0}
    with pytest.raises(ValueError, match="cycle in needs"):
        curriculum.levels(["a", "b"], [("a", "b"), ("b", "a")])


# ───────────────────────── lint ─────────────────────────

def extra_block(d, bid="A1.4", short="Side", kind="derived", under="A1.1"):
    d["blocks"].append(block(bid, kind, short, [
        prop(f"{bid}/p1", "definition", "A u is a z that is red."),
        prop(f"{bid}/p2", "derived", "Every u is a y.", [f"{bid}/p1"] + (["A1.1/p3"] if under else [])),
    ]))
    if under:
        d["edges"].append({"from": under, "to": bid, "kind": "needs", "why": "uses that every z is a y"})
    d["problems"].append({"slug": f"{short.lower()}-one", "primary": bid, "tier": "learn"})


LINT_CASES = {
    "hedge in an axiom": (lambda d: p(d, "A1.1/p1").update(text="An x is usually a y."), "hedge"),
    "hedge in a definition": (lambda d: p(d, "A1.1/p2").update(text="A z is an x that may have a tail."), "hedge"),
    "hedge phrase": (lambda d: p(d, "A1.1/p1").update(text="In most cases an x is a y."), "hedge"),
    "hedge in a block definition": (lambda d: b(d, "A1.2").update(definition="Often a green z."), "hedge"),
    "no motivation": (lambda d: b(d, "A1.2").update(motivation=" "), "no-motivation"),
    "no cues": (lambda d: b(d, "A1.2").pop("cues"), "no-cues"),
    "no symptoms": (lambda d: b(d, "A1.2").update(symptoms=[]), "no-symptoms"),
    "no vocabulary": (lambda d: (d["track"].update(symptoms={}), [x.update(symptoms=[]) for x in d["blocks"]]), "no-vocabulary"),
    "too few propositions": (lambda d: b(d, "A1.3")["props"].pop(), "few-props"),
    "too many propositions": (lambda d: b(d, "A1.2")["props"].extend(
        prop(f"A1.2/p{k}", "derived", f"Consequence {k}.", ["A1.2/p2"]) for k in range(4, 10)), "many-props"),
    "only axioms": (lambda d: (p(d, "A1.1/p3").update(kind="axiom"), p(d, "A1.1/p3").pop("from"),
                               p(d, "A1.1/p3").pop("why")), "only-axioms"),
    "nothing derived": (lambda d: (b(d, "A1.3")["props"].pop(),
                                   b(d, "A1.3")["props"].append(prop("A1.3/p2", "trap", "A v is not a w."))), "no-derived"),
    "cue is the short label": (lambda d: b(d, "A1.2").update(cues=["a task that calls for the middle"]), "cue-names-block"),
    "cue is the name": (lambda d: b(d, "A1.3").update(cues=["Use the long name of Top here"]), "cue-names-block"),
    "redundant needs": (lambda d: d["edges"].append({"from": "A1.1", "to": "A1.3", "kind": "needs", "why": "w"}), "redundant-needs"),
    "no primary problem": (lambda d: d["problems"].pop(), "no-primary-problem"),
    "no learn problem": (lambda d: d["problems"][3].update(tier="practice"), "no-learn-problem"),
    "tier left out is not learn": (lambda d: d["problems"][3].pop("tier"), "no-learn-problem"),
    "learn problem needs a block not under its own": (lambda d: (extra_block(d), d["problems"][3].update(requires=["A1.4"])),
                                                      "learn-reaches-out"),
    "short used twice": (lambda d: b(d, "A1.3").update(short="middle"), "duplicate-short"),
    "derived with nothing under it": (lambda d: extra_block(d, under=None), "derived-without-needs"),
    "premise listed after its conclusion": (lambda d: b(d, "A1.1")["props"].reverse(), "premise-order"),
    "two links between one pair": (lambda d: d["edges"].append({"from": "A1.2", "to": "A1.1", "kind": "helps", "why": "w"}), "double-link"),
}


@pytest.mark.parametrize("name", LINT_CASES)
def test_lint_warns(name):
    change, rule = LINT_CASES[name]
    assert rule in rules_after(change)


def test_lint_messages_name_the_place():
    doc = base()
    p(doc, "A1.1/p1")["text"] = "An x is usually a y."
    doc["edges"].append({"from": "A1.1", "to": "A1.3", "kind": "needs", "why": "w"})
    msgs = curriculum.lint(doc)
    assert any(m.startswith("proposition A1.1/p1: axiom with the hedge word 'usually'") for m in msgs)
    assert any("edge A1.1 -> A1.3 (needs): already implied by A1.1 -> A1.2 -> A1.3" in m for m in msgs)
    assert len(msgs) == 2


def test_lint_leaves_sound_things_alone():
    def change(d):
        p(d, "A1.2/p2")["text"] = "A w is usually a y in practice."       # a derived proposition may state a tendency
        p(d, "A1.1/p1")["text"] = "In May every x is a y."                # the month, not the hedge
        b(d, "A1.2")["cues"] = ["the statement asks for the middlemost row"]   # 'middle' only inside another word
        extra_block(d)                                                    # a second block over A1.1: no redundancy
        d["edges"].append({"from": "A1.4", "to": "A1.3", "kind": "relates", "why": "commonly confused"})
    assert rules_after(change) == []


def test_lint_without_a_problems_list_asks_for_no_problems():
    doc = base()
    doc.pop("problems")
    assert curriculum.lint(doc) == []
    doc["problems"] = []
    assert [r for r, _ in curriculum.lint_rules(doc)] == ["no-primary-problem"] * 3


def test_lint_reports_an_unfinished_file_per_block():
    doc = base()
    for blk in doc["blocks"]:
        for k in ("motivation", "cues", "symptoms", "props"):
            blk.pop(k)
    doc["track"]["symptoms"] = {}
    assert curriculum.validate(doc) == []
    rules = [r for r, _ in curriculum.lint_rules(doc)]
    assert {r: rules.count(r) for r in set(rules)} == {
        "no-vocabulary": 1, "no-motivation": 3, "no-cues": 3, "no-symptoms": 3, "few-props": 3}


def test_evidence_is_the_share_of_problems_that_also_required_the_block():
    doc = base()
    doc["edges"].append({"from": "A1.1", "to": "A1.3", "kind": "relates", "why": "w"})
    extra_block(doc)
    doc["problems"] = [x for x in doc["problems"] if x["primary"] != "A1.4"]
    assert curriculum.evidence(doc) == {("A1.1", "A1.2"): 0.5, ("A1.2", "A1.3"): 1.0, ("A1.1", "A1.4"): None}


# ───────────────────────── load ─────────────────────────

@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "blocks.db")
    yield c
    c.close()


def test_load_writes_every_table(con):
    doc = base()
    doc["edges"].append({"from": "A1.1", "to": "A1.3", "kind": "helps", "why": "a shortcut", "evidence": 0.25})
    out = curriculum.load(con, doc)
    assert out == {"track": "demo", "blocks": 3, "props": 8, "chains": 7, "edges": 3, "problems": 4, "milestones": 0,
                   "links": 0}
    assert db.rows(con, "SELECT * FROM milestone") == []                   # a file without milestones: none
    assert {x["milestone"] for x in db.rows(con, "SELECT milestone FROM block")} == {""}

    t = db.one(con, "SELECT * FROM track WHERE id = 'demo'")
    assert (t["name"], t["goal"], t["version"]) == ("Demo", "Solve the cold problems.", 1)
    assert json.loads(t["symptoms"]) == {"wrong": "a wrong result", "slow": "too slow"}
    assert db.rows(con, "SELECT id, name, pos FROM chapter WHERE track = 'demo'") == [{"id": "1", "name": "One", "pos": 0}]

    blocks = db.rows(con, "SELECT * FROM block WHERE track = 'demo' ORDER BY pos")
    assert [(x["id"], x["code"], x["level"], x["kind"]) for x in blocks] == [
        ("demo:A1.1", "A1.1", 0, "foundation"), ("demo:A1.2", "A1.2", 1, "derived"), ("demo:A1.3", "A1.3", 2, "derived")]
    assert json.loads(blocks[0]["cues"]) == ["the statement has a tell-tale feature"]
    assert json.loads(blocks[0]["symptoms"]) == ["wrong"]
    assert blocks[0]["motivation"] == "A task that fails without it."
    assert (blocks[0]["effort"], blocks[0]["weight"]) == (2, 0)          # the defaults for fields left out

    props = db.rows(con, "SELECT id, block_id, pos, kind, why FROM prop ORDER BY block_id, pos")
    assert [x["id"] for x in props][:3] == ["demo:A1.1/p1", "demo:A1.1/p2", "demo:A1.1/p3"]
    assert props[2] == {"id": "demo:A1.1/p3", "block_id": "demo:A1.1", "pos": 2, "kind": "derived",
                        "why": "it follows in one step"}
    chain = db.rows(con, "SELECT premise FROM chain WHERE conclusion = 'demo:A1.2/p2' ORDER BY premise")
    assert [x["premise"] for x in chain] == ["demo:A1.1/p3", "demo:A1.2/p1"]            # a chain that crosses blocks

    edges = {(x["src"], x["dst"], x["kind"]): x for x in db.rows(con, "SELECT * FROM edge")}
    assert edges[("demo:A1.1", "demo:A1.2", "needs")]["weight"] == 1.0
    assert edges[("demo:A1.1", "demo:A1.2", "needs")]["evidence"] is None
    assert edges[("demo:A1.1", "demo:A1.3", "helps")]["weight"] == 0.4
    assert edges[("demo:A1.1", "demo:A1.3", "helps")]["evidence"] == 0.25

    bp = db.rows(con, "SELECT block_id, slug, role, tier FROM block_problem ORDER BY slug, role")
    assert {"block_id": "demo:A1.2", "slug": "middle-one", "role": "primary", "tier": "learn"} in bp
    assert {"block_id": "demo:A1.1", "slug": "middle-one", "role": "requires", "tier": "learn"} in bp
    assert len(bp) == 6


def test_reload_replaces_the_track_and_nothing_else(con):
    curriculum.load(con, base())
    other = base()
    other["track"]["id"] = "other"
    curriculum.load(con, other)
    con.execute("INSERT INTO problem (slug, track, title) VALUES ('top-one', 'demo', 'Top one')")
    con.execute("INSERT INTO attempt (ts, day, track, slug, block_id, origin, verdict) "
                "VALUES (1, '2026-01-01', 'demo', 'top-one', 'demo:A1.3', 'manual', 'accepted')")
    con.commit()

    doc = base()
    doc["blocks"].pop()                                                    # A1.3 is gone ...
    doc["edges"].pop()
    doc["problems"].pop()
    b(doc, "A1.2")["name"] = "Renamed"                                     # ... and A1.2 changed
    b(doc, "A1.2")["props"].pop()
    doc["edges"].append({"from": "A1.2", "to": "A1.1", "kind": "relates", "why": "confused with each other"})
    out = curriculum.load(con, doc)
    assert (out["blocks"], out["props"], out["edges"], out["problems"]) == (2, 5, 2, 3)

    assert [x["id"] for x in db.rows(con, "SELECT id FROM block WHERE track = 'demo' ORDER BY pos")] == ["demo:A1.1", "demo:A1.2"]
    assert db.one(con, "SELECT name FROM block WHERE id = 'demo:A1.2'")["name"] == "Renamed"
    assert db.one(con, "SELECT count(*) AS n FROM prop WHERE block_id LIKE 'demo:%'")["n"] == 5
    assert db.one(con, "SELECT count(*) AS n FROM prop WHERE block_id = 'demo:A1.3'")["n"] == 0
    assert db.one(con, "SELECT count(*) AS n FROM chain WHERE conclusion LIKE 'demo:A1.3%'")["n"] == 0
    assert db.one(con, "SELECT count(*) AS n FROM edge WHERE src LIKE 'demo:%'")["n"] == 2
    assert db.one(con, "SELECT weight FROM edge WHERE kind = 'relates' AND src LIKE 'demo:%'")["weight"] == 0.25
    assert db.one(con, "SELECT count(*) AS n FROM block_problem WHERE block_id LIKE 'demo:%'")["n"] == 4
    assert db.one(con, "SELECT count(*) AS n FROM block_problem WHERE slug = 'top-one' AND block_id LIKE 'demo:%'")["n"] == 0
    # the other track, the problems and the learner's activity are untouched
    assert db.one(con, "SELECT count(*) AS n FROM block WHERE track = 'other'")["n"] == 3
    assert db.one(con, "SELECT count(*) AS n FROM block_problem WHERE block_id LIKE 'other:%'")["n"] == 6
    assert db.one(con, "SELECT count(*) AS n FROM problem")["n"] == 1
    assert db.one(con, "SELECT count(*) AS n FROM attempt")["n"] == 1


def test_load_refuses_an_invalid_file_and_keeps_what_was_there(con):
    curriculum.load(con, base())
    doc = base()
    doc["edges"][0]["to"] = "A9.9"
    with pytest.raises(ValueError, match="A9.9 is not a block"):
        curriculum.load(con, doc)
    assert db.one(con, "SELECT count(*) AS n FROM block WHERE track = 'demo'")["n"] == 3


def test_load_file_read_and_path_for(con, tmp_path):
    f = tmp_path / "curriculum.json"
    f.write_text(json.dumps(base()))
    assert curriculum.read(f)["track"]["id"] == "demo"
    assert curriculum.load_file(con, f)["blocks"] == 3
    assert curriculum.path_for("sql") == config.CURRICULA / "sql" / "curriculum.json"


# ───────────────────────── milestones ─────────────────────────

def staged() -> dict:
    """`base()` staged into two milestones, valid and with no lint warning: A1.1 and A1.2 in m1, A1.3 in m2."""
    doc = base()
    doc["milestones"] = [{"id": "m1", "name": "Fundamentals", "description": "The base.", "bar": "Solve ground-one cold."},
                         {"id": "m2", "name": "Screening", "description": "The rest.", "bar": "Solve top-one cold."}]
    for blk, ms in zip(doc["blocks"], ("m1", "m1", "m2")):
        blk["milestone"] = ms
    return doc


def test_staged_is_valid_and_clean():
    assert curriculum.validate(staged()) == []
    assert curriculum.lint(staged()) == []


MILESTONE_ERRORS = {
    "schema: unknown field": (lambda d: d["milestones"][0].update(colour="red"), "schema: /milestones/0"),
    "schema: no name": (lambda d: d["milestones"][0].pop("name"), "schema: /milestones/0"),
    "schema: bad id": (lambda d: d["milestones"][0].update(id="M 1"), "schema: /milestones/0/id"),
    "milestone twice": (lambda d: d["milestones"].append({"id": "m1", "name": "Again"}), "milestone 'm1' is defined twice"),
    "block without one": (lambda d: b(d, "A1.2").pop("milestone"),
                          "block A1.2: no milestone; the file has milestones, so every block names one (m1, m2)"),
    "block names an unknown one": (lambda d: b(d, "A1.3").update(milestone="m9"),
                                   "block A1.3: milestone 'm9' is not in milestones (m1, m2)"),
    "a file without milestones": (lambda d: d.pop("milestones"),
                                  "block A1.1: milestone 'm1', but the file defines no milestones"),
    "an empty list is no milestones": (lambda d: d.update(milestones=[]),
                                       "block A1.3: milestone 'm2', but the file defines no milestones"),
    "needs a later milestone": (lambda d: (b(d, "A1.1").update(milestone="m2"), b(d, "A1.2").update(milestone="m1")),
                                "edge A1.1 -> A1.2 (needs): A1.2 is in milestone m1 (Fundamentals) but needs A1.1, "
                                "which is in the later milestone m2 (Screening)"),
}


@pytest.mark.parametrize("name", MILESTONE_ERRORS)
def test_validate_reports_milestones(name):
    change, expected = MILESTONE_ERRORS[name]
    doc = staged()
    change(doc)
    assert expected in "\n".join(curriculum.validate(doc))


def test_validate_orders_milestones_by_their_place_in_the_list_and_ignores_other_links():
    doc = staged()
    doc["milestones"].reverse()                                            # now m2 comes first: A1.3 (m2) needs A1.2 (m1)
    errs = curriculum.validate(doc)
    assert len(errs) == 1 and "A1.3 is in milestone m2 (Screening) but needs A1.2" in errs[0]

    doc = staged()                                                         # helps and relates carry no order
    doc["edges"] += [{"from": "A1.3", "to": "A1.1", "kind": "helps", "why": "a shortcut"}]
    assert curriculum.validate(doc) == []


def lint_staged(change) -> list[str]:
    doc = staged()
    change(doc)
    assert curriculum.validate(doc) == [], "the lint fixture must stay loadable"
    return [rule for rule, _ in curriculum.lint_rules(doc)]


def test_lint_warns_about_milestones():
    assert lint_staged(lambda d: d["milestones"][1].update(bar=" ")) == ["milestone-no-bar"]
    assert lint_staged(lambda d: d["milestones"].append({"id": "m3", "name": "Later", "bar": "x"})) == ["empty-milestone"]
    assert lint_staged(lambda d: b(d, "A1.2").update(milestone="m2")) == ["last-milestone-heavy"]        # 2 of 3
    # a foundation that is not in the first milestone (its dependents moved with it, or the file would not load)
    assert lint_staged(lambda d: [x.update(milestone="m2") for x in d["blocks"]]) == [
        "empty-milestone", "last-milestone-heavy", "foundation-not-first"]

    def no_learn(d):                                                       # m2 = {A1.3}, whose only problem is `learn`
        d["problems"][3]["tier"] = "practice"
    assert lint_staged(no_learn) == ["no-learn-problem", "milestone-no-learn"]

    def no_problem_list(d):                                                # nothing is asked of a file with no task bank
        d.pop("problems")
    assert lint_staged(no_problem_list) == []


def test_lint_milestone_messages_name_the_place():
    doc = staged()
    b(doc, "A1.2")["milestone"] = "m2"
    doc["milestones"][0].pop("bar")
    assert curriculum.lint(doc) == [
        "milestone m1: no bar (what the learner can do when it is reached, concretely enough to test themselves against)",
        "milestone m2: holds 2 of 3 blocks, more than half; the last milestone is what is left over, not where most "
        "of the track is: move what the earlier bars need to the milestone that needs it"]


def test_load_writes_milestones_and_a_reload_without_them_removes_them(con):
    assert curriculum.load(con, staged())["milestones"] == 2
    assert db.rows(con, "SELECT * FROM milestone ORDER BY pos") == [
        {"track": "demo", "id": "m1", "name": "Fundamentals", "description": "The base.", "bar": "Solve ground-one cold.", "pos": 0},
        {"track": "demo", "id": "m2", "name": "Screening", "description": "The rest.", "bar": "Solve top-one cold.", "pos": 1}]
    assert [x["milestone"] for x in db.rows(con, "SELECT milestone FROM block ORDER BY pos")] == ["m1", "m1", "m2"]

    other = staged()                                                       # a second track with the same milestone ids
    other["track"]["id"] = "other"
    other["milestones"][0].pop("description")
    curriculum.load(con, other)
    assert db.one(con, "SELECT description, bar FROM milestone WHERE track = 'other' AND id = 'm1'") == {
        "description": "", "bar": "Solve ground-one cold."}

    assert curriculum.load(con, base())["milestones"] == 0
    assert [x["track"] for x in db.rows(con, "SELECT track FROM milestone")] == ["other", "other"]
    assert {x["milestone"] for x in db.rows(con, "SELECT milestone FROM block WHERE track = 'demo'")} == {""}


def test_connect_adds_the_milestone_column_to_a_database_made_before_it(tmp_path):
    path = tmp_path / "old.db"
    old = sqlite3.connect(path)                                            # the block table as it was before milestones
    old.executescript("""
        CREATE TABLE track (id TEXT PRIMARY KEY, name TEXT NOT NULL, goal TEXT NOT NULL DEFAULT '',
            lang TEXT NOT NULL DEFAULT '', symptoms TEXT NOT NULL DEFAULT '{}', version INTEGER NOT NULL DEFAULT 1,
            loaded_at REAL NOT NULL DEFAULT 0);
        CREATE TABLE block (id TEXT PRIMARY KEY, track TEXT NOT NULL REFERENCES track(id) ON DELETE CASCADE,
            code TEXT NOT NULL, chapter TEXT NOT NULL DEFAULT '', name TEXT NOT NULL, short TEXT NOT NULL DEFAULT '',
            kind TEXT NOT NULL DEFAULT 'derived', definition TEXT NOT NULL DEFAULT '', motivation TEXT NOT NULL DEFAULT '',
            cues TEXT NOT NULL DEFAULT '[]', symptoms TEXT NOT NULL DEFAULT '[]', effort INTEGER NOT NULL DEFAULT 2,
            weight REAL NOT NULL DEFAULT 0, level INTEGER NOT NULL DEFAULT 0, pos INTEGER NOT NULL DEFAULT 0);
        INSERT INTO track (id, name) VALUES ('sql', 'SQL');
        INSERT INTO block (id, track, code, name, weight) VALUES ('sql:S1.1', 'sql', 'S1.1', 'Row filter', 0.5);
    """)
    old.commit()
    old.close()

    for _ in range(2):                                                     # the second connect finds nothing to do
        c = db.connect(path)
        assert db.one(c, "SELECT id, weight, milestone FROM block") == {"id": "sql:S1.1", "weight": 0.5, "milestone": ""}
        assert [r[1] for r in c.execute("PRAGMA table_info(block)")].count("milestone") == 1
        assert db.rows(c, "SELECT * FROM milestone") == []
        c.close()
    c = db.connect(path)
    assert curriculum.load(c, staged())["milestones"] == 2                 # and the migrated database takes a staged file
    assert db.one(c, "SELECT milestone FROM block WHERE id = 'demo:A1.3'")["milestone"] == "m2"
    assert db.one(c, "SELECT milestone FROM block WHERE id = 'sql:S1.1'")["milestone"] == ""
    c.close()


# ───────────────────────── scripts/assign_milestones.py ─────────────────────────

def _assign():
    spec = importlib.util.spec_from_file_location("assign_milestones", config.ROOT / "scripts" / "assign_milestones.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def weighted() -> dict:
    """Ten blocks with weights and efforts. G is the base; chains G -> A -> B and G -> C; D, E, F, H stand alone;
    Z (no weight) is needed by E; Y (no weight) is needed by nothing. Total weight 10."""
    spec = [("G", 2.0, 1), ("A", 1.0, 1), ("B", 1.0, 2), ("C", 2.0, 4), ("D", 1.0, 1), ("E", 1.0, 2), ("F", 1.0, 5),
            ("H", 1.0, 5), ("Z", 0.0, 1), ("Y", 0.0, 1)]
    needs = [("G", "A"), ("A", "B"), ("G", "C"), ("Z", "E")]
    under = {t for _, t in needs}
    doc = base()
    doc["blocks"] = [{"id": i, "chapter": "1", "name": f"Block {i}", "short": i, "definition": f"What {i} is.",
                      "kind": "derived" if i in under else "foundation", "effort": e, "weight": w / 2}
                     for i, w, e in spec]
    doc["edges"] = [{"from": a, "to": z, "kind": "needs", "why": f"{z} uses {a}"} for a, z in needs]
    doc["problems"] = [{"slug": f"p-{i.lower()}", "primary": i, "tier": "learn"} for i, _, _ in spec]
    return doc


def test_assign_orders_by_weight_per_effort_and_cuts_at_the_cumulative_share():
    am = _assign()
    out = am.propose(weighted())
    order = out["order"]
    assert out["total"] == 5.0
    # weight / effort, counting unplaced prerequisites: G 2/1 first. Then D and A tie at 1/1 (the lower level goes
    # first), C at 2/4 and B at 1/2 tie (more weight goes first), E drags Z in (1 / (2 + 1)), F and H at 1/5 (file
    # order), and Y, which has no weight and which nothing needs, last.
    assert [o["id"] for o in order] == ["G", "D", "A", "C", "B", "Z", "E", "F", "H", "Y"]
    assert [(o["id"], o["via"]) for o in order if o["via"] != o["id"]] == [("Z", "E")]
    assert [round(o["cum"], 2) for o in order] == [0.2, 0.3, 0.4, 0.6, 0.7, 0.7, 0.8, 0.9, 1.0, 1.0]
    at = {o["id"]: am.IDS[o["milestone"]] for o in order}
    # the middle of each block's share against the cuts 0.30, 0.62, 0.87: G .10, D .25 | A .35, C .50 | B .65, E .75,
    # F .85 | H .95. Z has no weight: it lands where E needs it. Y has none either and nothing needs it: m4.
    assert at == {"G": "m1", "D": "m1", "A": "m2", "C": "m2", "B": "m3", "E": "m3", "Z": "m3", "F": "m3", "H": "m4", "Y": "m4"}
    assert am.propose(weighted()) == out                                    # deterministic

    wide = am.propose(weighted(), (0.05, 0.5, 0.95))                        # other cuts; a block is never split
    assert [am.IDS[o["milestone"]] for o in wide["order"]] == ["m2", "m2", "m2", "m2", "m3", "m3", "m3", "m3", "m3", "m4"]


def test_assign_counts_the_prerequisites_a_block_drags_in_and_keeps_them_no_later():
    am = _assign()
    doc = weighted()
    b(doc, "G")["effort"] = 5                                               # the base is now costly: 2 / 5
    out = am.propose(doc)
    # D (1/1) goes first. With G unplaced, A costs G too (3/6), B costs G and A (4/8), C costs G (4/9): B wins the
    # tie with A on weight, and what it needs is placed before it, deepest first.
    assert [(o["id"], o["via"]) for o in out["order"]][:5] == [("D", "D"), ("G", "B"), ("A", "B"), ("B", "B"), ("C", "C")]
    staged_doc = am.apply(doc, out)
    assert curriculum.validate(staged_doc) == []                            # no block needs a later milestone
    at = {x["id"]: am.IDS.index(x["milestone"]) for x in staged_doc["blocks"]}
    assert all(at[e["from"]] <= at[e["to"]] for e in doc["edges"])

    doc = weighted()                                                        # a block with no weight under two others
    doc["edges"] += [{"from": "Y", "to": w, "kind": "needs", "why": f"{w} uses Y"} for w in ("H", "A")]
    b(doc, "A")["kind"] = b(doc, "H")["kind"] = "derived"
    at = {o["id"]: am.IDS[o["milestone"]] for o in am.propose(doc)["order"]}
    assert (at["A"], at["H"], at["Y"]) == ("m2", "m4", "m2")                # ... goes to the earliest that needs it

    doc = weighted()                                                        # no weights at all: nothing to go by
    for blk in doc["blocks"]:
        blk.pop("weight")
    with pytest.raises(ValueError, match="no block has a weight"):
        am.propose(doc)


def test_assign_apply_writes_the_four_milestones_and_keeps_edited_texts():
    am = _assign()
    doc = weighted()
    out = am.apply(doc, am.propose(doc))
    assert list(out)[:4] == ["format", "track", "chapters", "milestones"]   # where a reader looks for it
    assert [(m["id"], m["name"]) for m in out["milestones"]] == [
        ("m1", "Fundamentals"), ("m2", "Screening"), ("m3", "Fair chance"), ("m4", "Confident")]
    assert all(m["description"] and m["bar"] for m in out["milestones"])
    assert "Solve the cold problems." in out["milestones"][3]["bar"]        # an unknown track: worded from its goal
    assert list(out["blocks"][0])[:3] == ["id", "chapter", "milestone"]
    assert "milestones" not in doc and "milestone" not in doc["blocks"][0]  # the input is left alone
    for track in ("sql", "dsa"):
        texts = am.milestone_texts({"id": track, "name": track.upper(), "goal": "g"})
        assert [m["id"] for m in texts] == list(am.IDS) and all(len(m["bar"]) > 60 for m in texts)
        assert "LeetCode" in texts[0]["bar"] and "cold problems of every block" in texts[3]["bar"]

    out["milestones"][1]["bar"] = "A bar the architect rewrote."
    b(out, "H")["milestone"] = "m1"                                         # ... and a block moved by judgement
    again = am.apply(out, am.propose(out))
    assert again["milestones"][1]["bar"] == "A bar the architect rewrote."
    assert b(again, "H")["milestone"] == "m4"                               # the proposal is recomputed from scratch


def test_assign_cli_prints_a_table_and_writes_only_when_asked(tmp_path, capsys):
    am = _assign()
    f = tmp_path / "c.json"
    f.write_text(json.dumps(weighted()))
    before = f.read_text()
    assert am.main(["demo", "--file", str(f), "--verbose"]) == 0
    out = capsys.readouterr().out
    assert "track demo: 10 blocks, total weight 5.0000, cuts 0.30, 0.62, 0.87" in out
    for row in (r"m1\s+Fundamentals\s+2\s+0\.300\s+0\.300\s+2\s+G D",            # blocks, share, cum., effort, codes
                r"m2\s+Screening\s+2\s+0\.300\s+0\.600\s+5\s+A C",
                r"m3\s+Fair chance\s+4\s+0\.300\s+0\.900\s+10\s+B Z° E F",
                r"m4\s+Confident\s+2\s+0\.100\s+1\.000\s+6\s+H Y°",
                r"m3\s+Z\s+Z\s+0\.000\s+0\.700\s+1\s+0\.1667\s+E"):                # --verbose: one line per block
        assert re.search(f"^{row}$", out, re.MULTILINE), row
    assert "nothing written" in out and f.read_text() == before

    assert am.main(["demo", "--file", str(f), "--write"]) == 0
    doc = curriculum.read(f)
    assert curriculum.validate(doc) == [] and len(doc["milestones"]) == 4
    assert {x["id"]: x["milestone"] for x in doc["blocks"]}["E"] == "m3"
    assert "wrote" in capsys.readouterr().out
    assert am.main(["demo", "--file", str(f)]) == 0                         # a staged file can be staged again
    assert "differs from the file's current assignment in 0 blocks" in capsys.readouterr().out
    moved = curriculum.read(f)
    b(moved, "H")["milestone"] = "m1"                                       # a block placed by judgement ...
    f.write_text(json.dumps(moved))
    assert am.main(["demo", "--file", str(f), "--write"]) == 0             # ... is overwritten by --write, which says so
    out = capsys.readouterr().out
    assert "differs from the file's current assignment in 1 block: H m1→m4" in out
    assert "This replaced the file's own placement of the 1 block listed above as differing." in out
    assert b(curriculum.read(f), "H")["milestone"] == "m4"

    assert am.main(["demo", "--file", str(f), "--cuts", "0.5,0.4,0.9"]) == 2
    assert am.main(["sql", "--file", str(f)]) == 2                          # the file holds another track
    capsys.readouterr()
    bad = weighted()
    bad["edges"][0]["to"] = "Q"
    f.write_text(json.dumps(bad))
    assert am.main(["demo", "--file", str(f), "--write"]) == 1 and "Q is not a block" in capsys.readouterr().out
    assert curriculum.read(f) == bad


def test_assign_table_keeps_wrapped_codes_in_their_column():
    am = _assign()
    doc = base()
    doc["blocks"] = [{"id": f"LONGBLOCK{i}", "chapter": "1", "name": f"Block {i}", "short": f"B{i}", "kind": "foundation",
                      "definition": "x", "effort": 1, "weight": 0.5} for i in range(40)]
    doc["edges"], doc["problems"] = [], []
    rows = am.table(doc, am.propose(doc), am.DEFAULT_CUTS).splitlines()
    first = next(r for r in rows if r.startswith("m1 "))                   # 12 equal blocks: more than one line of codes
    start = first.index("LONGBLOCK0 ")
    after = rows[rows.index(first) + 1]
    assert after[:start] == " " * start and after[start:].startswith("LONGBLOCK")


# ───────────────────────── the command line ─────────────────────────

def test_cli_lint(tmp_path, capsys):
    f = tmp_path / "c.json"
    f.write_text(json.dumps(base()))
    assert curriculum.main(["lint", str(f)]) == 0
    assert "0 warnings" in capsys.readouterr().out

    doc = base()
    b(doc, "A1.2")["motivation"] = ""
    f.write_text(json.dumps(doc))
    assert curriculum.main(["lint", str(f)]) == 0                         # warnings are not errors
    out = capsys.readouterr().out
    assert "block A1.2: no motivation" in out and "1 warning: 1 no-motivation" in out
    assert curriculum.main(["lint", str(f), "--strict"]) == 1
    capsys.readouterr()
    assert curriculum.main(["lint", str(f), "--summary"]) == 0
    out = capsys.readouterr().out
    assert "block A1.2" not in out and "1 warning: 1 no-motivation" in out

    doc["edges"][0]["to"] = "A9.9"
    f.write_text(json.dumps(doc))
    assert curriculum.main(["lint", str(f)]) == 1                         # not loadable: errors, no lint
    assert "A9.9 is not a block" in capsys.readouterr().out


def test_cli_evidence_writes_measured_values(tmp_path, capsys):
    f = tmp_path / "c.json"
    f.write_text(json.dumps(base()))
    assert curriculum.main(["evidence", str(f), "--write"]) == 0
    assert "A1.1 -> A1.2 (needs): 0.500" in capsys.readouterr().out
    assert [e["evidence"] for e in curriculum.read(f)["edges"]] == [0.5, 1.0]


def test_module_runs_as_a_script():
    r = subprocess.run([sys.executable, "-m", "blocks.curriculum", "lint", str(EXAMPLE), "--strict"],
                       cwd=config.ROOT, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "0 warnings" in r.stdout


# ───────────────────────── the worked example ─────────────────────────

def test_example_is_valid_with_no_lint_warning():
    doc = curriculum.read(EXAMPLE)
    assert curriculum.validate(doc) == []
    assert curriculum.lint(doc) == []


def test_example_is_a_complete_curriculum():
    doc = curriculum.read(EXAMPLE)
    blocks = doc["blocks"]
    assert 8 <= len(blocks) <= 12
    lv = curriculum.levels([x["id"] for x in blocks], [(e["from"], e["to"]) for e in doc["edges"] if e["kind"] == "needs"])
    assert max(lv.values()) >= 3
    assert {e["kind"] for e in doc["edges"]} == {"needs", "helps", "relates"}
    assert doc["track"]["symptoms"] and doc["track"]["context"]
    used = {s for x in blocks for s in x["symptoms"]}
    assert used == set(doc["track"]["symptoms"]), "every tag of the vocabulary points at some block"
    owner = {q["id"]: x["id"] for x in blocks for q in x["props"]}
    crossing = 0
    for x in blocks:
        assert 3 <= len(x["props"]) <= 6, x["id"]
        assert x["motivation"] and x["effort"] and "weight" in x and len(x["cues"]) >= 2
        assert (lv[x["id"]] == 0) == (x["kind"] == "foundation")
        for q in x["props"]:
            assert q["example"], q["id"]
            crossing += sum(owner[f] != x["id"] for f in q.get("from", []))
    assert crossing >= len(blocks), "chains cross blocks"
    tiers = {pr["tier"] for pr in doc["problems"]}
    assert tiers == {"learn", "practice", "cold"}
    assert all(pr["cue"] and pr["trap"] for pr in doc["problems"])
    measured = curriculum.evidence(doc)
    assert all(e["evidence"] == measured[(e["from"], e["to"])] for e in doc["edges"] if e["kind"] != "relates")


def test_example_is_staged_into_four_milestones_that_are_not_its_chapters():
    doc = curriculum.read(EXAMPLE)
    ms = doc["milestones"]
    assert [m["id"] for m in ms] == ["m1", "m2", "m3", "m4"]
    assert all(m["name"] and m["description"] and len(m["bar"]) > 80 for m in ms)
    at = {x["id"]: x["milestone"] for x in doc["blocks"]}
    sizes = [sum(v == m["id"] for v in at.values()) for m in ms]
    assert all(2 <= n <= 4 for n in sizes) and sum(sizes) == len(doc["blocks"])
    assert {at[x["id"]] for x in doc["blocks"] if x["kind"] == "foundation"} == {"m1"}
    chapters_of = {m["id"]: {x["chapter"] for x in doc["blocks"] if x["milestone"] == m["id"]} for m in ms}
    assert len({x["milestone"] for x in doc["blocks"] if x["chapter"] == "1"}) >= 3      # one chapter, three stages
    assert sum(len(c) > 1 for c in chapters_of.values()) >= 2, "milestones cut across chapters"
    cold = {pr["slug"] for pr in doc["problems"] if pr["tier"] == "cold"}
    assert not any(slug in m["bar"] + m["description"] for m in ms for slug in cold)
    assert "milestones" in doc["track"]["context"]


def test_example_claims_recompute():
    r = subprocess.run([sys.executable, str(EXAMPLE.parent / "verify.py")], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout[-2000:] + r.stderr
    assert not [line for line in r.stdout.splitlines() if line.startswith("FAIL ")]


def test_example_loads(con):
    out = curriculum.load_file(con, EXAMPLE)
    assert out["track"] == "tvm" and out["blocks"] == 11 and out["milestones"] == 4
    assert db.rows(con, "SELECT milestone, COUNT(*) AS n FROM block WHERE track = 'tvm' GROUP BY milestone ORDER BY 1") == [
        {"milestone": "m1", "n": 3}, {"milestone": "m2", "n": 3}, {"milestone": "m3", "n": 2}, {"milestone": "m4", "n": 3}]
    assert db.one(con, "SELECT max(level) AS m FROM block WHERE track = 'tvm'")["m"] == 5


# ───────────────────────── the template's own files ─────────────────────────

TEMPLATE = config.ROOT / "template"
ROLES = ["surveyor", "block-architect", "linker", "adjudicator", "author", "verifier", "merger"]


def test_the_miniature_in_the_template_is_a_valid_file():
    text = (TEMPLATE / "TEMPLATE.md").read_text()
    mini = json.loads(text.split("```json\n", 1)[1].split("\n```", 1)[0])
    assert curriculum.validate(mini) == []
    assert mini["milestones"][0]["bar"] and {x["milestone"] for x in mini["blocks"]} == {"m1"}
    example = {q["id"]: q["text"] for x in curriculum.read(EXAMPLE)["blocks"] for q in x["props"]}
    assert mini["blocks"][0]["props"][2]["text"] == example["T1.1/p3"]      # the miniature quotes the example


@pytest.mark.parametrize("role", ROLES)
def test_every_swarm_role_has_a_brief_with_an_exact_output_shape(role):
    text = (TEMPLATE / "prompts" / f"{role}.md").read_text()
    assert f'"role": "{role}"' in text, "the brief states its JSON output, tagged with the role"
    assert "{goal}" in text or role == "merger", "the brief takes its inputs through placeholders"
    assert "Return one JSON object and nothing else" in text or role == "merger"


def test_the_template_and_the_briefs_carry_milestones():
    text = (TEMPLATE / "TEMPLATE.md").read_text()
    for phrase in ("**A milestone** (one entry of `milestones`)", "earliest milestone", "prerequisite closure",
                   "Never by chapter order", "**Milestones that mirror chapters.**", "**A milestone's `bar`**",
                   "scripts/assign_milestones.py"):
        assert phrase in text, phrase
    for role in ("block-architect", "merger", "verifier"):
        brief = (TEMPLATE / "prompts" / f"{role}.md").read_text()
        assert "{milestones}" in brief and "`NONE`" in brief, role
    assert '"milestone": "<milestone id>"' in (TEMPLATE / "prompts" / "merger.md").read_text()
    assert '"staging"' in (TEMPLATE / "prompts" / "verifier.md").read_text()
    for name in (TEMPLATE / "README.md", config.ROOT / ".claude" / "skills" / "curriculum" / "SKILL.md"):
        assert "scripts/assign_milestones.py" in name.read_text(), name


def test_the_schema_holds_milestones_as_the_contract_says():
    schema = json.loads((TEMPLATE / "curriculum.schema.json").read_text())
    ms = schema["properties"]["milestones"]["items"]
    assert "milestones" not in schema["required"] and ms["required"] == ["id", "name"]
    assert set(ms["properties"]) == {"id", "name", "description", "bar"} and ms["additionalProperties"] is False
    block = schema["$defs"]["block"]
    assert block["properties"]["milestone"]["type"] == "string" and "milestone" not in block["required"]


def test_the_template_names_every_lint_rule_word():
    text = (TEMPLATE / "TEMPLATE.md").read_text()
    for hedge in curriculum.HEDGES:
        assert f"`{hedge}`" in text
    for cmd in ("uv run python -m blocks validate", "uv run python -m blocks.curriculum lint", "uv run python -m blocks load"):
        assert cmd in text


def test_the_skill_has_frontmatter_and_points_at_the_template():
    text = (config.ROOT / ".claude" / "skills" / "curriculum" / "SKILL.md").read_text()
    head = text.split("---")[1]
    assert "name: curriculum" in head and "description:" in head
    assert "template/TEMPLATE.md" in text and "$ARGUMENTS" in text
