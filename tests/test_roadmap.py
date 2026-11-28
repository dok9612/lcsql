"""The roadmap: stages per milestone, learning order, recommended problems, the blind checkpoint, personal progress."""
from __future__ import annotations

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from blocks import curriculum, db, engine, roadmap  # noqa: E402


def _block(code: str, milestone: str, kind: str = "derived", weight: float = 0.5) -> dict:
    return {"id": code, "chapter": "1", "name": f"Block {code}", "short": code, "kind": kind, "weight": weight,
            "definition": f"{code} is a thing. More words.", "milestone": milestone}


DOC = {
    "format": 1,
    "track": {"id": "t", "name": "Test", "goal": "Pass the tests."},
    "milestones": [{"id": "m1", "name": "First", "description": "The base.", "bar": "Solve two unseen Easy."},
                   {"id": "m2", "name": "Second", "description": "More.", "bar": "Solve two unseen Medium."}],
    "chapters": [{"id": "1", "name": "One"}],
    "blocks": [_block("A", "m1", "foundation", 0.1), _block("B", "m1", weight=0.9), _block("C", "m1", weight=0.2),
               _block("D", "m2", weight=1.0)],
    "edges": [{"from": "A", "to": "B", "kind": "needs", "why": "B uses A"},
              {"from": "A", "to": "C", "kind": "needs", "why": "C uses A"},
              {"from": "B", "to": "D", "kind": "needs", "why": "D uses B"}],
    "problems": [
        {"slug": "a-learn", "primary": "A", "tier": "learn"}, {"slug": "a-cold", "primary": "A", "tier": "cold"},
        {"slug": "b-learn", "primary": "B", "tier": "learn"}, {"slug": "b-prac-1", "primary": "B", "tier": "practice"},
        {"slug": "b-prac-2", "primary": "B", "tier": "practice"}, {"slug": "b-cold", "primary": "B", "tier": "cold"},
        {"slug": "c-learn", "primary": "C", "tier": "learn"}, {"slug": "d-learn", "primary": "D", "tier": "learn"},
        {"slug": "d-cold", "primary": "D", "tier": "cold"},
    ],
}
ASKS = {"b-prac-2": 0.03, "b-prac-1": 0.01}


@pytest.fixture
def con(tmp_path):
    con = db.connect(tmp_path / "t.db")
    curriculum.load(con, DOC)
    for i, p in enumerate(DOC["problems"]):
        con.execute("INSERT INTO problem (slug, track, num, title, diff, asks) VALUES (?,?,?,?,?,?)",
                    (p["slug"], "t", 100 + i, p["slug"].title(), "E", ASKS.get(p["slug"], 0)))
    con.commit()
    engine.rebuild(con)
    yield con
    con.close()


def test_stages_follow_milestones_and_needs(con):
    rm = roadmap.roadmap(con, "t", goal="m2", personal=False)
    assert [s["milestone"]["id"] for s in rm["stages"]] == ["m1", "m2"]
    first = [b["code"] for b in rm["stages"][0]["blocks"]]
    assert first[0] == "A" and set(first) == {"A", "B", "C"}
    assert first.index("B") < first.index("C")                # ready together: the more asked block first
    assert [b["code"] for b in rm["stages"][1]["blocks"]] == ["D"]
    assert [b["step"] for s in rm["stages"] for b in s["blocks"]] == [1, 2, 3, 4]
    only_first = roadmap.roadmap(con, "t", goal="m1", personal=False)
    assert [s["milestone"]["id"] for s in only_first["stages"]] == ["m1"]


def test_problems_learn_then_most_asked_practice_and_a_blind_checkpoint(con):
    rm = roadmap.roadmap(con, "t", goal="m2", personal=False)
    b = next(b for b in rm["stages"][0]["blocks"] if b["code"] == "B")
    assert [p["slug"] for p in b["problems"]["learn"]] == ["b-learn"]
    assert [p["slug"] for p in b["problems"]["practice"]] == ["b-prac-2", "b-prac-1"]
    listed = {p["slug"] for s in rm["stages"] for b in s["blocks"] for k in ("learn", "practice")
              for p in b["problems"][k]}
    assert not any(s.endswith("cold") for s in listed)        # cold problems are never shown under their block
    assert {p["slug"] for p in rm["stages"][0]["checkpoint"]} == {"a-cold", "b-cold"}
    assert "block" not in rm["stages"][0]["checkpoint"][0]


def test_personal_progress_and_where_you_are(con):
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted")    # now: evidence at full weight
    engine.record_attempt(con, slug="a-cold", origin="submit", verdict="accepted")
    rm = roadmap.roadmap(con, "t", goal="m2")
    a = rm["stages"][0]["blocks"][0]
    assert a["code"] == "A" and a["state"] == "solid" and a["problems"]["learn"][0]["status"] == "accepted"
    assert rm["next"]["code"] == "B" and rm["next"]["slug"] == "b-learn"
    assert rm["stages"][0]["solid"] == 1 and rm["totals"]["solid"] == 1


def test_default_goal_is_the_next_milestone_and_unknown_goal_is_404(con):
    assert roadmap.roadmap(con, "t")["goal"] == "m1"
    with pytest.raises(engine.NotFound):
        roadmap.roadmap(con, "t", goal="m9")
    with pytest.raises(engine.NotFound):
        roadmap.roadmap(con, "nope")


def test_markdown_is_generic(con):
    md = roadmap.to_markdown(con, "t")
    assert "## Stage 1 · m1 First" in md and "## Stage 2 · m2 Second" in md and "Checkpoint" in md
    assert "you are here" not in md and "solid" not in md


def test_api_route(con, monkeypatch, tmp_path):
    from starlette.testclient import TestClient

    from blocks import config, web
    monkeypatch.setattr(config, "DB_PATH", Path(con.execute("PRAGMA database_list").fetchone()[2]))
    client = TestClient(web.build())
    ok = client.get("/api/roadmap?track=t&goal=m2")
    assert ok.status_code == 200 and len(ok.json()["stages"]) == 2
    assert client.get("/api/roadmap?track=t&goal=m9").status_code == 404
    assert client.get("/api/roadmap").status_code == 400


def test_cold_problems_are_never_listed_under_their_block():
    plist = [{"slug": f"c{i}", "tier": "cold", "num": i, "title": "", "diff": "E", "premium": 0, "asks": i / 100,
              "planned": 0} for i in range(1, 6)] + [
             {"slug": "l1", "tier": "learn", "num": 9, "title": "", "diff": "E", "premium": 0, "asks": 0, "planned": 0}]
    rec = roadmap._recommend(plist)
    assert [p["slug"] for p in rec["learn"]] == ["l1"] and rec["practice"] == []   # no practice: none topped up
    assert [p["slug"] for p in rec["held"]] == ["c5", "c4", "c3", "c2", "c1"]       # every cold one held back


def test_done_is_solid_and_a_solved_list_does_not_make_it_done(con):
    for slug in ("a-learn", "a-cold"):
        engine.record_attempt(con, slug=slug, origin="submit", verdict="accepted")   # A solid
    for slug in ("b-learn", "b-prac-1", "b-prac-2"):
        engine.record_attempt(con, slug=slug, origin="submit", verdict="accepted", help="hint")
    rm = roadmap.roadmap(con, "t", goal="m2")
    blocks = {b["code"]: b for s in rm["stages"] for b in s["blocks"]}
    assert all(b["done"] is (b["state"] == "solid") for b in blocks.values())
    b = blocks["B"]
    assert all(roadmap._solved(p) for p in b["problems"]["learn"] + b["problems"]["practice"])
    assert b["state"] != "solid" and not b["done"]
    assert b["state_why"] == "Shaky: your solves of its own problems needed a hint; solve one on your own."
    n = rm["next"]
    assert n["code"] == "B" and n["slug"] == "b-prac-2" and "on your own this time" in n["why"]
    assert n["title"] == "B-Prac-2" and n["num"] and n["diff"] == "E"                  # a title, never a slug


def test_the_next_step_is_never_a_cold_problem(con):
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted", help="hint")   # solved, with a hint
    rm = roadmap.roadmap(con, "t", goal="m2")
    a = rm["stages"][0]["blocks"][0]
    assert a["code"] == "A" and a["state"] == "shaky" and not a["done"]                  # not on your own: not done
    assert rm["next"]["code"] == "A" and rm["next"]["slug"] == "a-learn"                 # again, not a-cold
    assert a["state_why"].startswith("Shaky: ")


def test_a_block_is_done_when_solid_or_when_its_recommended_problems_are_solved_on_your_own(con):
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted")      # A: one clean pass
    rm = roadmap.roadmap(con, "t", goal="m2")
    a = rm["stages"][0]["blocks"][0]
    assert (a["code"], a["state"], a["done"]) == ("A", "shaky", True)                    # its own work is finished
    assert rm["next"]["code"] != "A"                                                     # the path moves on
    assert roadmap.done_blocks(con, "t")[a["id"]] is True
    following = [b for s in rm["stages"] for b in s["blocks"] if "A" in b["needs"]]
    assert following and all(b["open"] or b["done"] for b in following if set(b["needs"]) == {"A"})


def test_why_a_block_is_not_solid_in_one_sentence():
    ev = lambda *rows: [{"signal": s, "reason": r} for s, r in rows]  # noqa: E731
    assert roadmap._state_why("solid", ev((1, "primary_pass")), ["clean"]) == ""
    assert roadmap._state_why("unseen", [], []) == ""
    assert roadmap._state_why("shaky", ev((0.3, "implied_pass")), []) == \
        "Shaky: it was credited through problems of other blocks; solve one of its own."
    assert roadmap._state_why("shaky", ev((1, "primary_pass"), (0.4, "hinted_pass"), (0.4, "hinted_pass")),
                              ["hint", "hint", "clean"]) == "Shaky: 2 of your last 3 solves of its problems needed a hint."
    assert roadmap._state_why("shaky", ev((1, "primary_pass"), (-0.5, "suspect")), ["clean"]) == \
        "Shaky: 1 of your last 2 tries at its problems failed; solve one of its problems on your own."
    assert roadmap._state_why("weak", ev((-1, "confirmed"), (-0.5, "suspect")), []) == \
        "Weak: 2 of your last 2 tries at its problems failed; solve one of its own problems on your own."
    assert roadmap._state_why("weak", ev((-1, "suspect")), []) == \
        "Weak: your last try at its problems failed; solve one of its own problems on your own."
    newest = [{"signal": 0.25, "reason": "implied_pass", "ts": 10 + k} for k in range(roadmap.RECENT_TRIES)]
    old = [{"signal": -1, "reason": "confirmed", "ts": 0}] + newest                     # not among the newest tries
    assert roadmap._state_why("weak", old, []).startswith("Weak: older failed tries still outweigh")
    recent = [{"signal": -1, "reason": "suspect", "ts": 20}] + newest
    assert roadmap._state_why("weak", recent, []).startswith(f"Weak: 1 of your last {roadmap.RECENT_TRIES} tries")


def test_each_problem_carries_the_grade_of_its_latest_counted_attempt(con):
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="wrong")
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted", grade="self_fixed")
    engine.record_attempt(con, slug="b-learn", origin="submit", verdict="accepted", help="hint")
    rm = roadmap.roadmap(con, "t", goal="m2")
    probs = {p["slug"]: p for s in rm["stages"] for b in s["blocks"] for k in ("learn", "practice")
             for p in b["problems"][k]}
    assert probs["a-learn"]["grade"] == "self_fixed" and probs["a-learn"]["status"] == "accepted"
    assert probs["b-learn"]["grade"] == "hint"
    assert probs["c-learn"]["grade"] == "" and probs["c-learn"]["status"] == "unseen"
    assert all("grade" in p for s in rm["stages"] for p in s["checkpoint"])
    generic = roadmap.roadmap(con, "t", goal="m2", personal=False)
    assert all("grade" not in p for s in generic["stages"] for b in s["blocks"] for p in b["problems"]["learn"])


def test_an_accept_written_from_a_solution_does_not_solve_the_problem(con):
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted", help="solution")
    rm = roadmap.roadmap(con, "t", goal="m2")
    a = rm["stages"][0]["blocks"][0]
    assert a["problems"]["learn"][0]["status"] == "accepted" and a["problems"]["learn"][0]["grade"] == "fail"
    assert not a["done"]
    assert rm["next"]["code"] == "A" and rm["next"]["slug"] == "a-learn"
    assert "did not solve it" in rm["next"]["why"]


def test_next_says_why_in_one_plain_sentence(con):
    rm = roadmap.roadmap(con, "t", goal="m2")
    why = rm["next"]["why"]
    assert why.startswith("A A is the first block on your path that is not done yet") and why.endswith(".")
    assert why.count(". ") == 0                              # one sentence
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted")
    engine.record_attempt(con, slug="a-cold", origin="submit", verdict="accepted")
    engine.record_attempt(con, slug="b-learn", origin="submit", verdict="accepted")
    rm = roadmap.roadmap(con, "t", goal="m2")
    assert rm["next"]["slug"] == "b-prac-2" and rm["next"]["why"].endswith("this one is for practice.")


def test_minutes_left_counts_only_what_is_not_done(con):
    rm = roadmap.roadmap(con, "t", goal="m2")
    assert rm["totals"]["minutes_left"] == rm["totals"]["minutes"]           # nothing solved: all of it is left
    assert [s["minutes_left"] for s in rm["stages"]] == [s["minutes"] for s in rm["stages"]]
    engine.record_attempt(con, slug="a-learn", origin="submit", verdict="accepted")
    engine.record_attempt(con, slug="a-cold", origin="submit", verdict="accepted")    # a checkpoint problem of m1
    rm = roadmap.roadmap(con, "t", goal="m2")
    a = rm["stages"][0]["blocks"][0]
    assert a["done"]
    assert rm["stages"][0]["minutes_left"] == rm["stages"][0]["minutes"] - a["minutes"] - roadmap.MINUTES["E"]
    assert rm["totals"]["minutes_left"] == sum(s["minutes_left"] for s in rm["stages"])
    assert "minutes_left" not in roadmap.roadmap(con, "t", goal="m2", personal=False)["totals"]
