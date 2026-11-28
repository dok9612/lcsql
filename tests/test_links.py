"""Problems linked to the propositions they turn on: the curriculum file's problems[].props, the problem_prop table,
what /api/block and /api/props say about them, and blocks/linker.py (the questions, reading an answer, applying it)."""
from __future__ import annotations

import pytest

from blocks import curriculum, db, engine, linker
from test_curriculum import base


@pytest.fixture
def con(tmp_path):
    c = db.connect(tmp_path / "t.db")
    yield c
    c.close()


def linked() -> dict:
    doc = base()
    by = {p["slug"]: p for p in doc["problems"]}
    first = {b["id"]: b["props"][0]["id"] for b in doc["blocks"]}
    by["ground-one"]["props"] = [first["A1.1"]]
    by["middle-one"]["props"] = [first["A1.2"], first["A1.1"]]          # its primary block's, then a required block's
    return doc


def test_a_problem_turns_only_on_propositions_of_its_own_blocks():
    assert curriculum.validate(linked()) == []
    doc = linked()
    doc["problems"][0]["props"] = ["A1.1/p99"]
    assert any("A1.1/p99 does not exist" in e for e in curriculum.validate(doc))
    doc = linked()
    doc["problems"][0]["props"] = [doc["blocks"][2]["props"][0]["id"]]  # ground-one neither has nor requires A1.3
    assert any("neither the problem's primary block nor one it requires" in e for e in curriculum.validate(doc))


def test_load_writes_the_links_and_a_reload_replaces_them(con):
    assert curriculum.load(con, linked())["links"] == 3
    rows = db.rows(con, "SELECT slug, prop_id, pos FROM problem_prop ORDER BY slug, pos")
    assert [(r["slug"], r["prop_id"].split(":")[1], r["pos"]) for r in rows] == [
        ("ground-one", "A1.1/p1", 0), ("middle-one", "A1.2/p1", 0), ("middle-one", "A1.1/p1", 1)]
    assert curriculum.load(con, base())["links"] == 0                    # the old rows went with the propositions
    assert db.rows(con, "SELECT * FROM problem_prop") == []


def test_the_block_and_the_proposition_graph_carry_the_links(con):
    curriculum.load(con, linked())
    engine.rebuild(con, "demo")
    con.execute("INSERT INTO problem (slug, track, num, title, diff) VALUES ('middle-one', 'demo', 7, 'Middle One', 'E')")
    con.commit()
    engine.record_attempt(con, slug="middle-one", origin="submit", verdict="accepted")

    ground = engine.block_detail(con, "demo:A1.1")
    by = {p["slug"]: p for p in ground["problems"]}
    assert (by["ground-one"]["props"], by["ground-one"]["home"]) == (["demo:A1.1/p1"], "A1.1")
    assert (by["middle-one"]["role"], by["middle-one"]["props"], by["middle-one"]["home"]) == (
        "requires", ["demo:A1.1/p1"], "A1.2")                            # only this block's propositions
    middle = {p["slug"]: p for p in engine.block_detail(con, "demo:A1.2")["problems"]}
    assert middle["middle-one"]["props"] == ["demo:A1.2/p1"] and middle["middle-two"]["props"] == []

    counts = {p["id"]: (p["n_problems"], p["n_solved"]) for p in engine.props_graph(con, "demo")["props"]}
    assert counts["demo:A1.1/p1"] == (2, 1) and counts["demo:A1.2/p1"] == (1, 1) and counts["demo:A1.1/p2"] == (0, 0)


def test_questions_cover_each_block_with_its_problems_in_slices():
    doc = linked()
    asked = linker.questions(doc, {"ground-one": {"title": "Ground One", "diff": "E", "content": "<p>Find <b>it</b>.</p>"}})
    assert [(q.block, q.part, list(q.roles.items())) for q in asked] == [
        ("A1.1", 0, [("ground-one", "primary"), ("middle-one", "requires")]),
        ("A1.2", 0, [("middle-one", "primary"), ("middle-two", "primary"), ("top-one", "requires")]),
        ("A1.3", 0, [("top-one", "primary")])]
    first = asked[0]
    assert first.labels[0] == "p1" and "- ground-one | primary | E | Ground One" in first.prompt
    assert "statement: Find it ." in first.prompt                        # no cue and no trap: the statement's opening
    assert "requires (its crux is A1.2:" in first.prompt
    assert [q.name for q in linker.questions(doc, only={"A1.2"}, chunk=2)] == ["A1.2.0", "A1.2.1"]
    assert linker.questions(doc)[0].key == linker.questions(doc)[0].key  # the cache key is the question itself


def test_reading_an_answer_keeps_only_what_was_asked():
    q = linker.questions(linked(), only={"A1.2"})[0]
    text = 'Here: {"middle-one": ["p1", "p1", "p9", 3], "middle-two": [], "top-one": ["p1", "p2", "p3"], "other": ["p1"]}'
    assert linker.read_answer(q, text) == {"middle-one": ["p1"], "middle-two": [], "top-one": ["p1", "p2"]}
    with pytest.raises(ValueError, match="no JSON object"):
        linker.read_answer(q, "I cannot say.")
    with pytest.raises(ValueError, match="missing from the answer"):
        linker.read_answer(q, '{"middle-one": ["p1"]}')


def test_applying_answers_orders_by_block_and_keeps_what_was_not_asked():
    doc = linked()
    out = linker.apply(doc, {"A1.2": {"middle-one": ["p2", "p1"], "middle-two": [], "top-one": ["p1"]}})
    by = {p["slug"]: p for p in out["problems"]}
    assert by["middle-one"]["props"] == ["A1.2/p2", "A1.2/p1", "A1.1/p1"]   # A1.1 was not asked: its link stays
    assert "props" not in by["middle-two"] and by["top-one"]["props"] == ["A1.2/p1"]
    assert by["ground-one"]["props"] == ["A1.1/p1"] and curriculum.validate(out) == []
    cover = linker.coverage(out)
    assert (cover["problems"], cover["linked"], cover["links"], cover["props_linked"]) == (4, 3, 5, 3)
