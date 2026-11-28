"""The engine: relation, mastery, record_attempt, trace, confirm_trace, and the graph endpoints.

The curriculum is a small diamond with a tail:   E needs D;  D needs B and C (and is helped by A);  B and C need A;
F relates to B. Problems are named by made-up slugs.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # `uv run pytest` does not put the repository on the path

from blocks import config, curriculum, db, engine, mastery, relation, trace  # noqa: E402
from blocks.api import graph as graph_api  # noqa: E402

DAY = 86400.0
MINUTE = 60.0


def _block(code: str, kind: str = "derived", symptoms: tuple = (), props: tuple = ()) -> dict:
    return {"id": code, "chapter": "1", "name": f"Block {code}", "short": code, "kind": kind,
            "definition": f"What {code} is.", "symptoms": list(symptoms), "props": list(props)}


def _edge(src: str, dst: str, kind: str = "needs", **more) -> dict:
    return {"from": src, "to": dst, "kind": kind, "why": f"{dst} uses {src}", **more}


DOC = {
    "format": 1,
    "track": {"id": "t", "name": "Test", "goal": "Pass the tests.",
              "symptoms": {"missing_rows": "fewer rows than expected", "extra_rows": "more rows than expected"}},
    "chapters": [{"id": "1", "name": "One"}],
    "blocks": [
        _block("A", "foundation", props=({"id": "A/p1", "kind": "axiom", "text": "A holds."},)),
        _block("F", "foundation"),
        _block("B", symptoms=("missing_rows",),
               props=({"id": "B/p1", "kind": "derived", "text": "B follows.", "from": ["A/p1"], "why": "one step"},)),
        _block("C", symptoms=("extra_rows",)),
        _block("D"),
        _block("E"),
    ],
    "edges": [
        _edge("A", "B"), _edge("A", "C"), _edge("B", "D", evidence=0.9), _edge("C", "D"), _edge("A", "D", "helps"),
        _edge("D", "E"), _edge("F", "B", "relates"),
    ],
    "problems": [
        {"slug": "p-a", "primary": "A", "tier": "learn"},
        {"slug": "p-b", "primary": "B"},
        {"slug": "p-c", "primary": "C"},
        {"slug": "p-d", "primary": "D", "requires": ["B", "C"], "tier": "learn", "cue": "a cue", "trap": "a trap"},
        {"slug": "p-e", "primary": "E"},                      # labelled, never fetched: no `problem` row
    ],
}
FETCHED = ("p-a", "p-b", "p-c", "p-d", "p-free")              # p-free has no label


@pytest.fixture
def con(tmp_path):
    con = db.connect(tmp_path / "t.db")
    curriculum.load(con, DOC)
    for i, slug in enumerate(FETCHED):
        con.execute("INSERT INTO problem (slug, track, num, title, diff, content) VALUES (?,?,?,?,?,?)",
                    (slug, "t", 100 + i, slug.upper(), "E", "<p>statement</p>"))
    con.commit()
    engine.rebuild(con)
    yield con
    con.close()


def _evidence(con, attempt_id: int) -> dict[str, tuple[float, str]]:
    return {r["block_id"]: (r["signal"], r["reason"])
            for r in con.execute("SELECT block_id, signal, reason FROM evidence WHERE attempt_id = ?", (attempt_id,))}


def _state(con, block_id: str) -> str:
    row = con.execute("SELECT state FROM mastery WHERE block_id = ?", (block_id,)).fetchone()
    return row["state"] if row else "unseen"


# ───────────────────────── relation ─────────────────────────

def test_relation_ranks_a_direct_prerequisite_above_a_distant_one(con):
    stored = db.rows(con, "SELECT b, score FROM relation WHERE a = 't:E' ORDER BY score DESC")
    order = [r["b"] for r in stored]
    assert order[0] == "t:D"                                  # E needs D directly; B, C and A are further down
    assert set(order) == {"t:D", "t:B", "t:C", "t:A", "t:F"}  # everything below E, and never E itself
    assert stored[0]["score"] > 1.5 * stored[1]["score"]

    mass = relation.scores(con, "t:E")
    assert sum(mass.values()) == pytest.approx(1.0)
    assert max(mass, key=mass.get) == "t:E"
    assert mass["t:D"] == pytest.approx(stored[0]["score"])


def test_relation_walks_down_weighs_evidence_and_crosses_relates_both_ways(con):
    from_d = relation.scores(con, "t:D")
    assert "t:E" not in from_d                                # E uses D: that is up, not down
    assert from_d["t:B"] > from_d["t:C"]                      # the B link was measured at 0.9, so it weighs 1.4
    assert from_d["t:B"] / from_d["t:C"] > 1.3
    assert relation.scores(con, "t:F")["t:B"] > 0
    assert relation.scores(con, "t:B")["t:F"] > 0
    assert relation.scores(con, "t:A") == {"t:A": pytest.approx(1.0)}


# ───────────────────────── mastery ─────────────────────────

def test_mastery_states_across_the_thresholds():
    now = 1_000_000_000.0
    assert mastery.estimate([], now) == {"state": "unseen", "p": 0.5, "n_pass": 0, "n_fail": 0, "last_ts": 0.0}

    one_pass = mastery.estimate([(1.0, "primary_pass", now)], now)
    assert (one_pass["state"], one_pass["p"]) == ("shaky", pytest.approx(2 / 3, abs=1e-4))

    two_passes = mastery.estimate([(1.0, "primary_pass", now), (1.0, "primary_pass", now - 5)], now)
    assert (two_passes["state"], two_passes["p"]) == ("solid", pytest.approx(2.8 / 3.8, abs=1e-4))   # older: x 0.8
    assert (two_passes["n_pass"], two_passes["n_fail"], two_passes["last_ts"]) == (2, 0, now)

    unproven = mastery.estimate([(0.5, "required_pass", now)] * 3, now)      # p = 2.5 / 3.5, but never its own problem
    assert unproven["p"] >= mastery.SOLID_P and unproven["state"] == "shaky"
    one_proof = mastery.estimate([(1.0, "primary_pass", now), (0.5, "required_pass", now - 5),
                                  (0.5, "required_pass", now - 9)], now)
    assert one_proof["p"] >= mastery.SOLID_P and one_proof["state"] == "shaky"   # PROOF_COUNT = 2 solves of its own

    failed = mastery.estimate([(-1.0, "suspect", now)], now)
    assert (failed["state"], failed["p"], failed["n_fail"]) == ("weak", pytest.approx(1 / 3, abs=1e-4), 1)

    grazed = mastery.estimate([(-0.2, "suspect", now)], now)                 # p = 1 / 2.2, just above the weak line
    assert grazed["state"] == "shaky"

    mixed = mastery.estimate([(1.0, "primary_pass", now), (1.0, "primary_pass", now), (-1.0, "confirmed", now)], now)
    assert (mixed["state"], mixed["p"], mixed["n_pass"], mixed["n_fail"]) == ("shaky", 0.6, 2, 1)


def test_time_alone_changes_nothing_the_order_of_the_evidence_does():
    now = 1_000_000_000.0

    def rows(*steps: tuple[float, str], age_days: float = 0) -> list[tuple]:   # oldest first, a minute apart
        start = now - age_days * DAY - len(steps) * MINUTE
        return [(signal, reason, start + i * MINUTE) for i, (signal, reason) in enumerate(steps)]

    clean, fail = (1.0, "primary_pass"), (-1.0, "suspect")

    def standing(evidence: list[tuple]) -> tuple:
        e = mastery.estimate(evidence, now)
        return e["state"], e["p"], e["n_pass"], e["n_fail"]

    for age in (0, 30, 60, 365):                              # no calendar: old evidence weighs what new does
        assert standing(rows(clean, clean, age_days=age)) == standing(rows(clean, clean))
        assert standing(rows(fail, age_days=age)) == ("weak", pytest.approx(1 / 3, abs=1e-4), 0, 1)
    assert mastery.estimate(rows(clean, clean), now)["state"] == "solid"

    later_fail = mastery.estimate(rows(clean, clean, fail), now)              # 1 + 0.8 + 0.64 for, 1 against
    assert (later_fail["state"], later_fail["p"]) == ("shaky", pytest.approx(2.44 / 4.44, abs=1e-4))
    assert mastery.estimate(rows(clean, fail), now)["p"] < mastery.estimate(rows(fail, clean), now)["p"]

    implied = (0.25, "implied_pass")                          # small rows age older ones by their size only
    kept = mastery.estimate(rows(clean, clean, *[implied] * 10), now)
    assert (kept["state"], kept["p"]) == ("solid", pytest.approx(0.80, abs=1e-3))

    together = mastery.estimate([(1.0, "primary_pass", now), (-1.0, "suspect", now)], now)   # same ts: no order
    assert together["p"] == 0.5


def test_mastery_is_recomputed_from_the_evidence_rows(con):
    old = time.time() - 60 * DAY
    engine.record_attempt(con, slug="p-b", origin="submit", verdict="accepted", ts=old)
    row = db.one(con, "SELECT state, p, n_pass, last_ts FROM mastery WHERE block_id = 't:B'")
    assert row == {"state": "shaky", "p": pytest.approx(2 / 3, abs=1e-3), "n_pass": 1, "last_ts": old}   # no fading

    con.execute("DELETE FROM evidence")                       # the rows are the only input
    assert mastery.recompute(con, "t:B") == {"block_id": "t:B", "state": "unseen", "p": 0.5, "was": "shaky"}
    assert mastery.recompute(con, "t:B") is None
    assert con.execute("SELECT COUNT(*) FROM mastery WHERE block_id = 't:B'").fetchone()[0] == 0


# ───────────────────────── record_attempt ─────────────────────────

def test_a_pass_credits_the_primary_and_required_blocks(con):
    out = engine.record_attempt(con, slug="p-d", origin="submit", verdict="accepted", code="select 1", minutes=7,
                                ts=time.time() - 4 * 3600)          # a sitting of its own: past grades.SITTING_S
    assert out["block_id"] == "t:D" and out["trace_id"] is None
    assert _evidence(con, out["attempt_id"]) == {
        "t:D": (1.0, "primary_pass"), "t:B": (0.5, "required_pass"), "t:C": (0.5, "required_pass")}
    assert {m["block_id"]: (m["state"], m["was"]) for m in out["mastery"]} == {
        "t:D": ("shaky", "unseen"), "t:B": ("shaky", "unseen"), "t:C": ("shaky", "unseen")}
    attempt = db.one(con, "SELECT track, block_id, counts, minutes, code, day FROM attempt WHERE id = ?", (out["attempt_id"],))
    assert attempt == {"track": "t", "block_id": "t:D", "counts": 1, "minutes": 7, "code": "select 1",
                       "day": time.strftime("%Y-%m-%d", time.localtime(time.time() - 4 * 3600))}

    again = engine.record_attempt(con, slug="p-d", origin="manual", verdict="accepted")
    d = next(m for m in again["mastery"] if m["block_id"] == "t:D")
    assert (d["state"], d["was"], d["p"]) == ("solid", "shaky", pytest.approx(2.8 / 3.8, abs=1e-3))   # 2 proofs


def test_a_pass_without_requires_credits_the_direct_needs(con):
    out = engine.record_attempt(con, slug="p-e", origin="submit", verdict="accepted")
    assert _evidence(con, out["attempt_id"]) == {"t:E": (1.0, "primary_pass"), "t:D": (0.25, "implied_pass")}
    out = engine.record_attempt(con, slug="p-b", origin="legacy", verdict="accepted")
    assert _evidence(con, out["attempt_id"]) == {"t:B": (1.0, "primary_pass"), "t:A": (0.25, "implied_pass")}


def test_a_failure_stores_a_trace_and_blames_the_problems_own_blocks(con):
    out = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong", symptoms=["missing_rows"])
    assert out["trace_id"] is not None and out["block_id"] == "t:D"
    stored = db.one(con, "SELECT attempt_id, origin, suspects, confirmed FROM trace WHERE id = ?", (out["trace_id"],))
    suspects = db.jload(stored["suspects"], [])
    assert (stored["attempt_id"], stored["origin"], stored["confirmed"]) == (out["attempt_id"], "t:D", "")
    assert sum(s["score"] for s in suspects) == pytest.approx(1.0, abs=1e-3)
    assert "t:A" in {s["block_id"] for s in suspects}          # the trace still names blocks below the problem

    evidence = _evidence(con, out["attempt_id"])                # ... but the blame stays on its own blocks
    assert set(evidence) == {"t:D", "t:B", "t:C"}               # the primary block and the two it requires
    assert all(reason == "suspect" for _, reason in evidence.values())
    assert [evidence[b][0] for b in ("t:D", "t:B", "t:C")] == [pytest.approx(-1 / 3, abs=1e-4)] * 3  # all unseen
    assert sum(signal for signal, _ in evidence.values()) == pytest.approx(-1.0, abs=1e-3)
    assert {m["block_id"] for m in out["mastery"]} == set(evidence)
    assert all(m["was"] == "unseen" and m["state"] == "weak" for m in out["mastery"])

    alone = engine.record_attempt(con, slug="p-b", origin="submit", verdict="wrong")       # requires nothing
    assert _evidence(con, alone["attempt_id"]) == {"t:B": (-1.0, "suspect")}


def test_an_unlabelled_problem_gets_an_attempt_and_nothing_else(con):
    out = engine.record_attempt(con, slug="p-free", origin="submit", verdict="wrong", symptoms=["missing_rows"])
    assert out == {"attempt_id": out["attempt_id"], "trace_id": None, "block_id": None, "grade": "fail", "mastery": []}
    assert db.one(con, "SELECT block_id, counts, symptoms, grade, graded FROM attempt WHERE id = ?",
                  (out["attempt_id"],)) == {"block_id": None, "counts": 1, "symptoms": '["missing_rows"]',
                                            "grade": "fail", "graded": 0}      # graded, though it proves nothing
    assert con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0
    assert con.execute("SELECT COUNT(*) FROM trace").fetchone()[0] == 0


def test_counts_defaults_and_an_attempt_that_does_not_count(con):
    def counted(out):
        return con.execute("SELECT counts FROM attempt WHERE id = ?", (out["attempt_id"],)).fetchone()[0]

    run_pass = engine.record_attempt(con, slug="p-d", origin="run_local", verdict="accepted")
    assert counted(run_pass) == 0 and run_pass["trace_id"] is None and run_pass["mastery"] == []
    assert _evidence(con, run_pass["attempt_id"]) == {}

    quiet_fail = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong", counts=False)
    assert counted(quiet_fail) == 0 and quiet_fail["trace_id"] is None and quiet_fail["mastery"] == []
    assert con.execute("SELECT COUNT(*) FROM evidence").fetchone()[0] == 0

    run_fail = engine.record_attempt(con, slug="p-d", origin="run_leetcode", verdict="error")
    assert counted(run_fail) == 1 and run_fail["trace_id"] is not None and _evidence(con, run_fail["attempt_id"])

    for origin in ("submit", "manual", "legacy"):
        assert counted(engine.record_attempt(con, slug="p-a", origin=origin, verdict="accepted")) == 1


def test_record_attempt_refuses_what_it_does_not_know(con):
    with pytest.raises(ValueError):
        engine.record_attempt(con, slug="p-d", origin="telepathy", verdict="accepted")
    with pytest.raises(ValueError):
        engine.record_attempt(con, slug="p-d", origin="submit", verdict="meh")
    with pytest.raises(engine.NotFound):
        engine.record_attempt(con, slug="no-such-problem", origin="submit", verdict="accepted")
    assert con.execute("SELECT COUNT(*) FROM attempt").fetchone()[0] == 0


def test_failures_within_thirty_minutes_count_once(con):
    start = time.time() - 120 * MINUTE
    first = engine.record_attempt(con, slug="p-d", origin="run_local", verdict="wrong", ts=start)
    second = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong", ts=start + 10 * MINUTE)
    assert _evidence(con, first["attempt_id"]) == {}
    assert _evidence(con, second["attempt_id"])
    assert con.execute("SELECT COUNT(*) FROM attempt").fetchone()[0] == 2
    assert db.one(con, "SELECT n_pass, n_fail FROM mastery WHERE block_id = 't:D'") == {"n_pass": 0, "n_fail": 1}

    other = engine.record_attempt(con, slug="p-b", origin="submit", verdict="wrong", ts=start + 12 * MINUTE)
    assert _evidence(con, second["attempt_id"])               # another problem's failure is its own event

    third = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong", ts=start + 50 * MINUTE)
    assert _evidence(con, second["attempt_id"]) and _evidence(con, third["attempt_id"]) and _evidence(con, other["attempt_id"])
    assert db.one(con, "SELECT n_fail FROM mastery WHERE block_id = 't:D'") == {"n_fail": 2}


# ───────────────────────── trace ─────────────────────────

def _weak_b_solid_c(con) -> None:
    """B has failed its own problem once; C has passed its own twice, in two sittings."""
    engine.record_attempt(con, slug="p-c", origin="submit", verdict="accepted", ts=time.time() - 4 * 3600)
    engine.record_attempt(con, slug="p-c", origin="submit", verdict="accepted")
    engine.record_attempt(con, slug="p-b", origin="submit", verdict="wrong")
    assert (_state(con, "t:B"), _state(con, "t:C")) == ("weak", "solid")


def test_trace_puts_a_weak_matching_prerequisite_ahead_of_a_solid_one(con):
    _weak_b_solid_c(con)
    suspects = trace.suspects(con, origin="t:D", slug="p-d", symptoms=["missing_rows"])
    by_id = {s["block_id"]: s for s in suspects}
    order = [s["block_id"] for s in suspects]
    assert order[:2] == ["t:D", "t:B"]
    assert "t:C" not in order or order.index("t:B") < order.index("t:C")
    assert len(suspects) <= trace.MAX_SUSPECTS and all(s["score"] >= trace.MIN_SCORE for s in suspects)

    b = by_id["t:B"]
    assert b["path"] == ["t:D", "t:B"]
    assert b["symptom"] == 1 + trace.SYMPTOM_BOOST and by_id["t:D"]["symptom"] == 1.0
    assert b["weakness"] == pytest.approx(1 - mastery.compute(con, "t:B")["p"], abs=1e-4)
    assert b["relation"] == pytest.approx(relation.scores(con, "t:D")["t:B"], abs=1e-4)
    assert b["why"] == ("The problem requires it. D needs it: D uses B. It matches `missing_rows`."
                        " Your record on it: 0 passed, 1 failed.")
    assert by_id["t:D"]["path"] == ["t:D"]
    assert by_id["t:D"]["why"] == "The failed problem belongs to this block. You have no record on it yet."
    assert by_id["t:D"]["weakness"] == trace.UNSEEN_WEAKNESS


def test_trace_candidates_scores_and_paths(con):
    everyone = trace.suspects(con, origin="t:E", slug="p-e", symptoms=[])
    ids = [s["block_id"] for s in everyone]
    assert ids[0] == "t:E" and "t:F" not in ids               # F is only related, not below E
    a = next(s for s in everyone if s["block_id"] == "t:A")
    assert a["path"] in (["t:E", "t:D", "t:B", "t:A"], ["t:E", "t:D", "t:C", "t:A"])     # needs chain (1.0) beats helps (0.4)
    assert a["why"].startswith(("B needs it: B uses A.", "C needs it: C uses A."))
    assert sum(s["score"] for s in everyone) == pytest.approx(1.0, abs=1e-3)

    floor = next(s for s in trace.suspects(con, origin="t:A", slug="p-d", symptoms=[]) if s["block_id"] == "t:B")
    assert floor["relation"] == trace.REQUIRES_FLOOR          # required, though not below the origin
    assert floor["path"] == ["t:A", "t:B"] and floor["why"].startswith("The problem requires it.")


def test_confirm_trace_moves_the_blame_onto_one_block(con):
    out = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong", symptoms=["missing_rows"])
    assert len(_evidence(con, out["attempt_id"])) > 1
    assert [t["id"] for t in engine.graph(con, "t")["open_traces"]] == [out["trace_id"]]

    confirmed = engine.confirm_trace(con, out["trace_id"], "t:C")
    assert _evidence(con, out["attempt_id"]) == {"t:C": (-1.0, "confirmed")}
    assert confirmed["confirmed"] == "t:C" and confirmed["id"] == out["trace_id"]
    changed = {m["block_id"]: m for m in confirmed["mastery"]}
    assert (changed["t:C"]["state"], changed["t:C"]["p"]) == ("weak", pytest.approx(1 / 3, abs=1e-4))
    assert changed["t:D"]["state"] == "unseen" and changed["t:D"]["was"] in ("weak", "shaky")
    assert _state(con, "t:D") == "unseen" and _state(con, "t:C") == "weak"
    assert engine.graph(con, "t")["open_traces"] == []

    engine.confirm_trace(con, out["trace_id"], "t:B")         # a change of mind moves it again
    assert _evidence(con, out["attempt_id"]) == {"t:B": (-1.0, "confirmed")}
    assert _state(con, "t:C") == "unseen"

    with pytest.raises(engine.NotFound):
        engine.confirm_trace(con, 999, "t:B")
    with pytest.raises(engine.NotFound):
        engine.confirm_trace(con, out["trace_id"], "t:Z")


def test_rebuild_restores_relation_and_mastery(con):
    engine.record_attempt(con, slug="p-d", origin="submit", verdict="accepted")
    before = (db.rows(con, "SELECT * FROM relation ORDER BY a, b"),
              db.rows(con, "SELECT block_id, state, p, n_pass, n_fail, last_ts FROM mastery ORDER BY block_id"))
    con.execute("DELETE FROM relation")
    con.execute("UPDATE mastery SET state = 'weak', p = 0.1")
    con.commit()
    assert engine.rebuild(con, "t") == {"track": "t", "relations": len(before[0]), "mastery": 3}
    after = (db.rows(con, "SELECT * FROM relation ORDER BY a, b"),
             db.rows(con, "SELECT block_id, state, p, n_pass, n_fail, last_ts FROM mastery ORDER BY block_id"))
    assert after == before
    assert max(r["n"] for r in db.rows(con, "SELECT COUNT(*) AS n FROM relation GROUP BY a")) <= relation.TOP_K
    with pytest.raises(engine.NotFound):
        engine.rebuild(con, "nope")


# ───────────────────────── payloads and endpoints ─────────────────────────

TRACK_FIELDS = {"id", "name", "goal", "blocks", "problems", "labelled", "states", "milestone"}
GRAPH_BLOCK_FIELDS = {"id", "code", "chapter", "milestone", "name", "short", "kind", "level", "effort", "weight",
                      "state", "p", "n_pass", "n_fail", "last_ts", "n_problems", "n_solved", "n_failed",
                      "done", "open"}                    # the last two are added by the route (blocks/roadmap.py `_done`)
BLOCK_FIELDS = {"id", "code", "track", "chapter", "chapter_name", "milestone", "name", "short", "kind", "definition",
                "motivation", "cues", "symptoms", "level", "effort", "weight", "mastery", "props", "needs", "unlocks",
                "related", "problems", "evidence", "climb"}        # `climb`: merged in by the route (blocks/climb.py)
MILESTONE_FIELDS = {"id", "name", "description", "bar", "pos", "blocks", "solid", "shaky", "weak", "unseen", "share",
                    "reached", "done"}
NEIGHBOUR_FIELDS = {"id", "code", "short", "name", "kind", "why", "state"}
PROBLEM_FIELDS = {"slug", "num", "title", "diff", "premium", "role", "tier", "cue", "trap", "status", "last_ts", "have",
                  "home", "props", "grade", "solved_ts"}
EVIDENCE_FIELDS = {"attempt_id", "ts", "slug", "signal", "reason", "grade"}
TRACE_FIELDS = {"id", "created", "origin", "confirmed", "attempt", "suspects", "ai"}
SUSPECT_FIELDS = {"block_id", "code", "short", "name", "state", "score", "relation", "weakness", "symptom", "why", "path"}


@pytest.fixture
def client(con, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    return TestClient(Starlette(routes=graph_api.routes))


def test_get_tracks(con, client):
    engine.record_attempt(con, slug="p-d", origin="submit", verdict="accepted")
    body = client.get("/api/tracks").json()
    assert len(body) == 1 and set(body[0]) == TRACK_FIELDS
    assert body[0] == {"id": "t", "name": "Test", "goal": "Pass the tests.", "blocks": 6, "problems": 5, "labelled": 5,
                       "states": {"solid": 0, "shaky": 3, "weak": 0, "unseen": 3},
                       "milestone": {"reached": None, "next": None}}       # a track without milestones


def test_get_graph(con, client):
    engine.record_attempt(con, slug="p-d", origin="submit", verdict="accepted")
    engine.record_attempt(con, slug="p-b", origin="submit", verdict="accepted", ts=time.time() - 3600)
    failed = engine.record_attempt(con, slug="p-b", origin="run_local", verdict="wrong", symptoms=["missing_rows"])
    engine.record_attempt(con, slug="p-c", origin="run_local", verdict="accepted")       # does not count

    body = client.get("/api/graph", params={"track": "t"}).json()
    assert set(body) == {"track", "chapters", "milestones", "blocks", "edges", "open_traces"}
    assert body["milestones"] == [] and {b["milestone"] for b in body["blocks"]} == {""}   # a track without milestones
    assert body["track"] == {"id": "t", "name": "Test", "goal": "Pass the tests.", "symptoms": DOC["track"]["symptoms"]}
    assert body["chapters"] == [{"id": "1", "name": "One", "pos": 0}]
    assert all(set(b) == GRAPH_BLOCK_FIELDS for b in body["blocks"])
    blocks = {b["id"]: b for b in body["blocks"]}
    assert set(blocks) == {f"t:{code}" for code in "ABCDEF"}
    assert [blocks[f"t:{code}"]["level"] for code in "ABCDEF"] == [0, 1, 1, 2, 3, 0]
    assert (blocks["t:D"]["n_problems"], blocks["t:D"]["n_solved"], blocks["t:D"]["n_failed"]) == (1, 1, 0)
    assert (blocks["t:B"]["n_solved"], blocks["t:B"]["n_failed"]) == (0, 1)              # the latest counted attempt failed
    assert (blocks["t:C"]["n_solved"], blocks["t:C"]["n_failed"]) == (0, 0)
    assert (blocks["t:E"]["state"], blocks["t:E"]["p"], blocks["t:E"]["last_ts"]) == ("unseen", 0.5, 0)
    assert blocks["t:D"]["state"] == "shaky" and blocks["t:D"]["n_pass"] == 1
    assert len(body["edges"]) == len(DOC["edges"])
    assert {"src": "t:B", "dst": "t:D", "kind": "needs", "weight": 1.0, "why": "D uses B"} in body["edges"]
    assert {"src": "t:A", "dst": "t:D", "kind": "helps", "weight": 0.4, "why": "D uses A"} in body["edges"]
    assert len(body["open_traces"]) == 1
    assert set(body["open_traces"][0]) == {"id", "attempt_id", "origin", "slug", "ts", "top"}
    assert body["open_traces"][0] | {"ts": 0} == {"id": failed["trace_id"], "attempt_id": failed["attempt_id"],
                                                  "origin": "t:B", "slug": "p-b", "ts": 0, "top": "t:B"}


def _staged(con) -> None:
    """Reload the test curriculum staged into three milestones: m1 = A, F; m2 = B, C; m3 = D, E. Weights: A 0.125,
    B 0.25, C 0.125, D 0.5; E and F none."""
    doc = dict(DOC, milestones=[{"id": "m1", "name": "Fundamentals", "description": "The base.", "bar": "Solve p-a."},
                                {"id": "m2", "name": "Screening", "bar": "Solve p-b and p-c."},
                                {"id": "m3", "name": "Confident"}])
    where = {"A": "m1", "F": "m1", "B": "m2", "C": "m2", "D": "m3", "E": "m3"}
    weight = {"A": 0.125, "B": 0.25, "C": 0.125, "D": 0.5}
    doc["blocks"] = [b | {"milestone": where[b["id"]], "weight": weight.get(b["id"], 0)} for b in DOC["blocks"]]
    curriculum.load(con, doc)
    engine.rebuild(con)


def _set(con, state: str, *codes: str) -> None:
    for code in codes:
        con.execute("INSERT OR REPLACE INTO mastery (block_id, state, p, n_pass) VALUES (?, ?, 0.6, 2)", (f"t:{code}", state))
    con.commit()


def test_milestones_in_the_graph_the_tracks_and_the_block(con, client):
    _staged(con)
    _set(con, "shaky", "A")
    _set(con, "weak", "B")
    body = client.get("/api/graph", params={"track": "t"}).json()
    assert all(set(m) == MILESTONE_FIELDS for m in body["milestones"])
    assert body["milestones"] == [
        {"id": "m1", "name": "Fundamentals", "description": "The base.", "bar": "Solve p-a.", "pos": 0,
         "blocks": 2, "solid": 0, "shaky": 1, "weak": 0, "unseen": 1, "share": 0.125, "reached": False, "done": 0},
        {"id": "m2", "name": "Screening", "description": "", "bar": "Solve p-b and p-c.", "pos": 1,
         "blocks": 2, "solid": 0, "shaky": 0, "weak": 1, "unseen": 1, "share": 0.375, "reached": False, "done": 0},
        {"id": "m3", "name": "Confident", "description": "", "bar": "", "pos": 2,
         "blocks": 2, "solid": 0, "shaky": 0, "weak": 0, "unseen": 2, "share": 0.5, "reached": False, "done": 0}]
    assert {b["code"]: b["milestone"] for b in body["blocks"]} == {
        "A": "m1", "F": "m1", "B": "m2", "C": "m2", "D": "m3", "E": "m3"}
    assert all(set(b) == GRAPH_BLOCK_FIELDS for b in body["blocks"])
    assert client.get("/api/tracks").json()[0]["milestone"] == {"reached": None, "next": "m1"}
    assert client.get("/api/block/t:D").json()["milestone"] == {"id": "m3", "name": "Confident"}
    assert set(client.get("/api/block/t:A").json()) == BLOCK_FIELDS


def test_a_milestone_is_reached_when_it_and_every_earlier_one_are_wholly_solid(con, client):
    _staged(con)

    def reached() -> tuple[list[bool], dict]:
        ms = client.get("/api/graph", params={"track": "t"}).json()["milestones"]
        return [m["reached"] for m in ms], client.get("/api/tracks").json()[0]["milestone"]

    _set(con, "solid", "A")                                   # half of m1
    assert reached() == ([False, False, False], {"reached": None, "next": "m1"})
    _set(con, "solid", "F")
    assert reached() == ([True, False, False], {"reached": "m1", "next": "m2"})
    _set(con, "solid", "D", "E")                              # all of m3, but m2 is not: m3 is not reached
    assert reached() == ([True, False, False], {"reached": "m1", "next": "m2"})
    _set(con, "solid", "B", "C")
    assert reached() == ([True, True, True], {"reached": "m3", "next": None})
    _set(con, "shaky", "A")                                   # the base slips: nothing above it holds
    assert reached() == ([False, False, False], {"reached": None, "next": "m1"})
    ms = engine.milestones(con, "t")
    assert [(m["solid"], m["shaky"]) for m in ms] == [(1, 1), (2, 0), (2, 0)]
    assert sum(m["share"] for m in ms) == pytest.approx(1.0)


def test_milestone_share_is_zero_when_no_block_has_a_weight(con):
    doc = dict(DOC, milestones=[{"id": "only", "name": "All of it"}])
    doc["blocks"] = [b | {"milestone": "only"} for b in DOC["blocks"]]
    curriculum.load(con, doc)
    assert [(m["blocks"], m["unseen"], m["share"], m["reached"]) for m in engine.milestones(con, "t")] == [(6, 6, 0.0, False)]
    assert engine.milestones(con, "nope") == []


def test_props_graph_lists_every_proposition_and_chain_link(con, client):
    assert engine.props_graph(con, "t") == {
        "props": [{"id": "t:A/p1", "block_id": "t:A", "kind": "axiom", "text": "A holds.", "pos": 0,
                   "n_problems": 0, "n_solved": 0},
                  {"id": "t:B/p1", "block_id": "t:B", "kind": "derived", "text": "B follows.", "pos": 0,
                   "n_problems": 0, "n_solved": 0}],
        "chains": [{"premise": "t:A/p1", "conclusion": "t:B/p1"}],
    }
    with pytest.raises(engine.NotFound):
        engine.props_graph(con, "nope")

    assert client.get("/api/props", params={"track": "t"}).json() == engine.props_graph(con, "t")
    con.execute("DELETE FROM prop")                           # a track without authored propositions
    con.commit()
    assert client.get("/api/props", params={"track": "t"}).json() == {"props": [], "chains": []}


def test_get_block(con, client):
    passed = engine.record_attempt(con, slug="p-d", origin="submit", verdict="accepted", ts=time.time() - 5 * MINUTE)
    failed = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong")

    body = client.get("/api/block/t:D").json()
    assert set(body) == BLOCK_FIELDS
    assert (body["id"], body["code"], body["track"], body["chapter_name"], body["level"]) == ("t:D", "D", "t", "One", 2)
    assert body["milestone"] is None                          # its track has no milestones
    assert set(body["mastery"]) == {"state", "p", "n_pass", "n_fail", "last_ts"}
    assert (body["mastery"]["n_pass"], body["mastery"]["n_fail"]) == (1, 1)
    assert all(set(n) == NEIGHBOUR_FIELDS for n in body["needs"] + body["unlocks"])
    assert [(n["id"], n["kind"]) for n in body["needs"]] == [("t:B", "needs"), ("t:C", "needs"), ("t:A", "helps")]
    assert [(n["id"], n["kind"], n["why"]) for n in body["unlocks"]] == [("t:E", "needs", "E uses D")]
    assert [set(r) for r in body["related"]] == [{"id", "code", "short", "score", "state"}]
    assert body["related"][0]["id"] == "t:F"                  # reached through B; A, B, C, E are already listed
    solved_ts = db.one(con, "SELECT ts FROM attempt WHERE id = ?", (passed["attempt_id"],))["ts"]
    assert body["problems"] == [{"slug": "p-d", "num": 103, "title": "P-D", "diff": "E", "premium": 0, "role": "primary",
                                 "tier": "learn", "cue": "a cue", "trap": "a trap", "status": "failed",
                                 "last_ts": body["problems"][0]["last_ts"], "have": True, "home": "D", "props": [],
                                 "grade": "fail", "solved_ts": solved_ts}]   # the latest attempt failed; solved before
    assert all(set(e) == EVIDENCE_FIELDS for e in body["evidence"])
    assert [(e["attempt_id"], e["reason"], e["grade"]) for e in body["evidence"]] == [
        (failed["attempt_id"], "suspect", "fail"), (passed["attempt_id"], "primary_pass", "clean")]

    b = client.get("/api/block/t:B").json()
    assert b["symptoms"] == ["missing_rows"] and b["cues"] == []
    assert [{k: v for k, v in p.items() if k != "climb"} for p in b["props"]] == [
        {"id": "t:B/p1", "kind": "derived", "text": "B follows.", "example": "", "why": "one step", "from": ["t:A/p1"]}]
    assert [(p["slug"], p["role"]) for p in b["problems"]] == [("p-b", "primary"), ("p-d", "requires")]

    e = client.get("/api/block/t:E").json()                   # its problem is labelled but was never fetched
    assert set(e["problems"][0]) == PROBLEM_FIELDS
    assert e["problems"][0] | {"tier": ""} == {"slug": "p-e", "num": 0, "title": "P E", "diff": "", "premium": 0,
                                               "role": "primary", "tier": "", "cue": "", "trap": "", "status": "unseen",
                                               "last_ts": 0, "have": False, "home": "E", "props": [], "grade": "",
                                               "solved_ts": 0}
    assert e["mastery"] == {"state": "unseen", "p": 0.5, "n_pass": 0, "n_fail": 0, "last_ts": 0}


def test_get_trace_and_confirm(con, client):
    _weak_b_solid_c(con)
    failed = engine.record_attempt(con, slug="p-d", origin="run_local", verdict="wrong", symptoms=["missing_rows"])

    body = client.get(f"/api/trace/{failed['trace_id']}").json()
    assert set(body) == TRACE_FIELDS
    assert (body["id"], body["origin"], body["confirmed"], body["ai"]) == (failed["trace_id"], "t:D", "", None)
    assert body["attempt"] == {"id": failed["attempt_id"], "slug": "p-d", "title": "P-D", "num": 103, "verdict": "wrong",
                               "origin": "run_local", "symptoms": ["missing_rows"], "ts": body["attempt"]["ts"]}
    assert body["suspects"] and all(set(s) == SUSPECT_FIELDS for s in body["suspects"])
    assert [s["block_id"] for s in body["suspects"]][:2] == ["t:D", "t:B"]
    assert body["suspects"][1] | {"score": 0, "relation": 0, "weakness": 0, "why": ""} == {
        "block_id": "t:B", "code": "B", "short": "B", "name": "Block B", "state": "weak", "score": 0, "relation": 0,
        "weakness": 0, "symptom": 2.5, "why": "", "path": ["t:D", "t:B"]}

    con.execute("UPDATE trace SET ai = ? WHERE id = ?", (db.jdump({"block_id": "t:B", "summary": "s"}), failed["trace_id"]))
    con.commit()
    assert client.get(f"/api/trace/{failed['trace_id']}").json()["ai"] == {"block_id": "t:B", "summary": "s"}

    done = client.post(f"/api/trace/{failed['trace_id']}/confirm", json={"block_id": "t:B"})
    assert done.status_code == 200
    assert set(done.json()) == TRACE_FIELDS | {"mastery"}
    assert done.json()["confirmed"] == "t:B"
    assert all(set(m) == {"block_id", "state", "p", "was"} for m in done.json()["mastery"])
    assert _evidence(con, failed["attempt_id"]) == {"t:B": (-1.0, "confirmed")}


def test_unknown_ids_and_bad_requests_answer_with_an_error(con, client):
    failed = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong")
    confirm = f"/api/trace/{failed['trace_id']}/confirm"
    for response, status in (
        (client.get("/api/graph", params={"track": "nope"}), 404),
        (client.get("/api/graph"), 400),
        (client.get("/api/props", params={"track": "nope"}), 404),
        (client.get("/api/props"), 400),
        (client.get("/api/block/t:Z"), 404),
        (client.get("/api/trace/999"), 404),
        (client.post("/api/trace/999/confirm", json={"block_id": "t:B"}), 404),
        (client.post(confirm, json={"block_id": "t:Z"}), 404),
        (client.post(confirm, json={}), 400),
        (client.post(confirm, content=b"not json"), 400),
    ):
        assert response.status_code == status
        assert set(response.json()) == {"error"} and response.json()["error"]
    assert _evidence(con, failed["attempt_id"]) and db.one(con, "SELECT confirmed FROM trace")["confirmed"] == ""


def test_recredit_follows_a_relabel_and_is_idempotent(con):
    import copy
    passed = engine.record_attempt(con, slug="p-b", origin="submit", verdict="accepted", ts=1_000.0)
    failed = engine.record_attempt(con, slug="p-c", origin="submit", verdict="wrong", symptoms=["extra_rows"], ts=2_000.0)
    assert "B" in {b.split(":")[1] for b in _evidence(con, passed["attempt_id"])}
    relabelled = copy.deepcopy(DOC)
    for p in relabelled["problems"]:                          # p-b now belongs to C, p-c to B
        p["primary"] = {"p-b": "C", "p-c": "B"}.get(p["slug"], p["primary"])
    curriculum.load(con, relabelled)
    engine.rebuild(con, "t")
    out = engine.recredit(con, "t")
    assert out["attempts"] == 2 and out["credited"] == 1 and out["traces"] == 1
    assert _evidence(con, passed["attempt_id"])["t:C"] == (engine.PRIMARY_PASS, "primary_pass")
    assert "t:B" not in _evidence(con, passed["attempt_id"])
    t = con.execute("SELECT origin FROM trace WHERE attempt_id = ?", (failed["attempt_id"],)).fetchone()
    assert t["origin"] == "t:B"
    assert con.execute("SELECT block_id FROM attempt WHERE id = ?", (passed["attempt_id"],)).fetchone()[0] == "t:C"
    states = {r["block_id"]: r["state"] for r in con.execute("SELECT block_id, state FROM mastery")}
    again = engine.recredit(con, "t")
    assert again["traces"] == 1
    assert {r["block_id"]: r["state"] for r in con.execute("SELECT block_id, state FROM mastery")} == states


def test_recredit_keeps_a_confirmed_block(con):
    failed = engine.record_attempt(con, slug="p-d", origin="submit", verdict="wrong", ts=1_000.0)
    engine.confirm_trace(con, failed["trace_id"], "t:C")
    engine.recredit(con, "t")
    t = con.execute("SELECT confirmed FROM trace WHERE attempt_id = ?", (failed["attempt_id"],)).fetchone()
    assert t["confirmed"] == "t:C"
    assert _evidence(con, failed["attempt_id"]) == {"t:C": (engine.FAILURE, "confirmed")}
