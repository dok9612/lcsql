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


def test_practice_is_topped_up_from_unseen_problems_keeping_two_back():
    plist = [{"slug": f"c{i}", "tier": "cold", "num": i, "title": "", "diff": "E", "premium": 0, "asks": i / 100,
              "planned": 0} for i in range(1, 6)] + [
             {"slug": "l1", "tier": "learn", "num": 9, "title": "", "diff": "E", "premium": 0, "asks": 0, "planned": 0}]
    rec = roadmap._recommend(plist)
    assert [p["slug"] for p in rec["practice"]] == ["c5", "c4", "c3"]          # most asked first, three of five
    assert all(p["pool"] == "unseen" for p in rec["practice"])
    assert [p["slug"] for p in rec["held"]] == ["c2", "c1"]                   # COLD_KEEP stay unseen
    few = roadmap._recommend([p for p in plist if p["slug"] in ("c1", "c2")])
    assert few["practice"] == [] and len(few["held"]) == 2                      # never dips below two held back


def test_a_block_with_every_recommended_problem_solved_is_done(con):
    for slug in ("a-learn", "b-learn", "b-prac-1", "b-prac-2"):
        engine.record_attempt(con, slug=slug, origin="submit", verdict="accepted")
    engine.record_attempt(con, slug="b-learn", origin="submit", verdict="wrong")  # B takes blame, may stay shaky
    rm = roadmap.roadmap(con, "t", goal="m2")
    b = next(b for b in rm["stages"][0]["blocks"] if b["code"] == "B")
    assert b["done"] is (b["state"] == "solid" or all(
        p["status"] == "accepted" for p in b["problems"]["learn"] + b["problems"]["practice"]))
    assert rm["next"]["code"] in ("B", "C")
    assert rm["next"]["code"] != "A"
