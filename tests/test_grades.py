"""Grades: how one sitting on one problem is graded, and what each grade proves for the blocks (engine._apply), plus
set_grade, regrade and the routes of blocks/api/grades.py.

The curriculum is test_engine's: E needs D; D needs B and C (and is helped by A) and p-d requires B and C; B and C
need A. p-a is A's problem, p-b B's, p-c C's, p-d D's, p-e E's (labelled, never fetched).
"""
from __future__ import annotations

import time

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from blocks import config, curriculum, db, engine, grades, mastery
from blocks.api import grades as grades_api
from test_engine import DOC, FETCHED

DAY = 86400.0
MINUTE = 60.0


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


def _graded(con, attempt_id: int) -> tuple[str, str, int]:
    r = con.execute("SELECT grade, miss, graded FROM attempt WHERE id = ?", (attempt_id,)).fetchone()
    return r["grade"], r["miss"], r["graded"]


def _mastery(con, block_id: str) -> dict:
    return db.one(con, "SELECT state, p, n_pass, n_fail FROM mastery WHERE block_id = ?", (block_id,)) or {
        "state": "unseen", "p": 0.5, "n_pass": 0, "n_fail": 0}


def _record(con, slug: str, verdict: str = "accepted", origin: str = "submit", **more) -> dict:
    return engine.record_attempt(con, slug=slug, origin=origin, verdict=verdict, **more)


# ───────────────────────── the words ─────────────────────────

def test_the_vocabulary_and_its_checks():
    assert grades.SOLVED == ("clean", "self_fixed", "hint") and mastery.PROOF_REASON == "primary_pass"
    words = grades.catalog()
    assert [g["id"] for g in words["grades"]] == list(grades.GRADES)
    assert [m["id"] for m in words["misses"]] == list(grades.MISSES)
    assert words["grades"][2] == {"id": "hint", "label": "With a hint", "explain": "Right after reading a hint.",
                                  "credit": 0.4}
    assert all(set(m) == {"id", "label", "explain"} and m["label"] and m["explain"] for m in words["misses"])
    grades.check("fail", "idea")
    grades.check("", "", optional=True)
    for bad in (("great", ""), ("", ""), ("hint", "luck"), ("clean", "idea")):
        with pytest.raises(ValueError):
            grades.check(*bad)


# ───────────────────────── record_attempt ─────────────────────────

def test_credit_scales_with_the_grade(con):
    now = time.time()
    clean = _record(con, "p-d", grade="clean", ts=now - 4 * DAY)
    fixed = _record(con, "p-d", grade="self_fixed", miss="boundary", ts=now - 3 * DAY)
    hinted = _record(con, "p-d", grade="hint", ts=now - 2 * DAY)
    assert _evidence(con, clean["attempt_id"]) == {
        "t:D": (1.0, "primary_pass"), "t:B": (0.5, "required_pass"), "t:C": (0.5, "required_pass")}
    assert _evidence(con, fixed["attempt_id"]) == {
        "t:D": (0.8, "primary_pass"), "t:B": (0.4, "required_pass"), "t:C": (0.4, "required_pass")}
    assert _evidence(con, hinted["attempt_id"]) == {
        "t:D": (0.4, engine.HINTED_PASS), "t:B": (0.2, "required_pass"), "t:C": (0.2, "required_pass")}
    assert [_graded(con, o["attempt_id"]) for o in (clean, fixed, hinted)] == [
        ("clean", "", 1), ("self_fixed", "boundary", 1), ("hint", "", 1)]
    assert (clean["grade"], fixed["grade"], hinted["grade"], clean["trace_id"]) == ("clean", "self_fixed", "hint", None)

    implied = _record(con, "p-e", grade="hint")                    # no `requires`: D is implied, scaled the same
    assert _evidence(con, implied["attempt_id"]) == {"t:E": (0.4, engine.HINTED_PASS), "t:D": (0.1, "implied_pass")}

    failed = _record(con, "p-b", grade="fail", miss="idea")         # accepted, but the learner says not solved
    assert failed["grade"] == "fail" and failed["trace_id"] is not None
    blame = _evidence(con, failed["attempt_id"])
    assert all(signal < 0 and reason == "suspect" for signal, reason in blame.values())
    assert sum(signal for signal, _ in blame.values()) == pytest.approx(engine.FAILURE, abs=1e-3)


def test_a_wrong_submit_then_an_accept_in_one_sitting_is_self_fixed(con):
    start = time.time() - 2 * 3600
    wrong = _record(con, "p-d", "wrong", symptoms=["missing_rows"], ts=start)
    assert _graded(con, wrong["attempt_id"]) == ("fail", "", 0) and _evidence(con, wrong["attempt_id"])
    assert _mastery(con, "t:D")["n_fail"] == 1
    blamed = set(_evidence(con, wrong["attempt_id"]))

    solved = _record(con, "p-d", ts=start + 40 * MINUTE)            # past FAILURE_WINDOW, within the sitting
    assert solved["grade"] == "self_fixed" and _graded(con, solved["attempt_id"]) == ("self_fixed", "", 0)
    assert _evidence(con, wrong["attempt_id"]) == {}                # the failure's evidence goes; its rows stay
    assert db.one(con, "SELECT COUNT(*) AS n FROM trace WHERE attempt_id = ?", (wrong["attempt_id"],))["n"] == 1
    assert _evidence(con, solved["attempt_id"])["t:D"] == (0.8, "primary_pass")
    assert _mastery(con, "t:D")["n_fail"] == 0 and _mastery(con, "t:D")["n_pass"] == 1
    assert blamed | {"t:D", "t:B", "t:C"} <= {m["block_id"] for m in solved["mastery"]}   # the blamed are recomputed

    again = _record(con, "p-d", ts=start + 50 * MINUTE)             # graded clean, but the solve before stands
    assert again["grade"] == "clean" and _evidence(con, again["attempt_id"]) == {}
    late_wrong = _record(con, "p-c", "wrong", ts=start - grades.SITTING_S)
    late_accept = _record(con, "p-c", ts=start + MINUTE)            # more than SITTING_S after it: not one sitting
    assert late_accept["grade"] == "clean" and _evidence(con, late_wrong["attempt_id"])


def _all_evidence(con) -> list[dict]:
    return db.rows(con, "SELECT attempt_id, block_id, signal, reason FROM evidence ORDER BY attempt_id, block_id")


def test_two_accepts_in_a_row_give_one_pass_and_the_next_day_a_second(con):
    start = time.time() - 2 * DAY
    first = _record(con, "p-d", ts=start)
    second = _record(con, "p-d", ts=start + 12)                     # submitted again, 12 seconds later
    assert (first["grade"], second["grade"]) == ("clean", "clean")
    assert _graded(con, second["attempt_id"]) == ("clean", "", 0)  # its row and grade are stored as usual
    assert _evidence(con, second["attempt_id"]) == {} and second["mastery"] == []
    assert _mastery(con, "t:D")["n_pass"] == 1 and _mastery(con, "t:B")["n_pass"] == 1

    next_day = _record(con, "p-d", ts=start + DAY)                  # a sitting of its own
    assert _evidence(con, next_day["attempt_id"])["t:D"] == (1.0, "primary_pass")
    assert _mastery(con, "t:D")["n_pass"] == 2

    recorded = _all_evidence(con)
    out = engine.recredit(con, "t")                                 # the replay gives the same evidence
    assert (out["credited"], out["repeats"]) == (2, 1) and _all_evidence(con) == recorded
    assert engine.regrade(con, "t")["repeats"] == 1 and _all_evidence(con) == recorded


def test_grading_the_first_accept_fail_makes_the_second_count(con):
    start = time.time() - 2 * DAY
    first = _record(con, "p-d", ts=start)
    second = _record(con, "p-d", ts=start + 12)
    assert _evidence(con, second["attempt_id"]) == {}

    engine.set_grade(con, first["attempt_id"], "fail", "idea")      # the first was not the learner's own
    assert all(signal < 0 for signal, _ in _evidence(con, first["attempt_id"]).values())
    assert _evidence(con, second["attempt_id"]) == {
        "t:D": (1.0, "primary_pass"), "t:B": (0.5, "required_pass"), "t:C": (0.5, "required_pass")}
    assert _graded(con, second["attempt_id"]) == ("clean", "", 0)
    assert (_mastery(con, "t:D")["n_pass"], _mastery(con, "t:D")["n_fail"]) == (1, 1)
    graded = _all_evidence(con)
    engine.recredit(con, "t")
    assert [(e["attempt_id"], e["block_id"], e["reason"]) for e in _all_evidence(con)] == [
        (e["attempt_id"], e["block_id"], e["reason"]) for e in graded]          # suspects' shares may differ

    engine.set_grade(con, first["attempt_id"], "clean")             # back again: the first stands, the second rests
    assert _evidence(con, first["attempt_id"])["t:D"] == (1.0, "primary_pass")
    assert _evidence(con, second["attempt_id"]) == {}
    assert (_mastery(con, "t:D")["n_pass"], _mastery(con, "t:D")["n_fail"]) == (1, 0)


def test_a_solve_a_wrong_submit_and_an_accept_in_one_sitting_give_one_pass(con):
    start = time.time() - DAY
    first = _record(con, "p-b", ts=start)
    wrong = _record(con, "p-b", "wrong", ts=start + 5 * MINUTE)
    again = _record(con, "p-b", ts=start + 10 * MINUTE)
    assert again["grade"] == "self_fixed"                            # graded for what happened since the first
    assert _evidence(con, wrong["attempt_id"]) == {} and _evidence(con, again["attempt_id"]) == {}
    assert _evidence(con, first["attempt_id"])["t:B"] == (1.0, "primary_pass")
    assert (_mastery(con, "t:B")["n_pass"], _mastery(con, "t:B")["n_fail"]) == (1, 0)


def test_a_failed_local_run_then_an_accept_is_clean(con):
    start = time.time() - 3600
    run = _record(con, "p-c", "wrong", origin="run_local", ts=start)
    errored = _record(con, "p-c", "error", origin="run_leetcode", ts=start + MINUTE)
    assert run["trace_id"] and errored["trace_id"]                  # failed runs count: graded, traced
    assert _graded(con, run["attempt_id"]) == ("fail", "", 0)
    solved = _record(con, "p-c", ts=start + 5 * MINUTE)
    assert solved["grade"] == "clean"                               # testing your code is not a wrong submission
    assert _evidence(con, run["attempt_id"]) == {} and _evidence(con, errored["attempt_id"]) == {}
    assert _mastery(con, "t:C")["n_fail"] == 0

    _record(con, "p-b", "wrong", origin="manual", ts=start)         # a manual log of a wrong answer is a submission
    _record(con, "p-b", "wrong", origin="run_local", ts=start + MINUTE)
    assert _record(con, "p-b", ts=start + 2 * MINUTE)["grade"] == "self_fixed"

    passing_run = _record(con, "p-a", origin="run_local", grade="clean")
    assert _graded(con, passing_run["attempt_id"]) == ("", "", 0)  # does not count: keeps no grade
    assert passing_run["grade"] == "" and _evidence(con, passing_run["attempt_id"]) == {}


def test_an_accept_after_the_solution_is_a_failure_and_after_a_hint_is_hinted(con):
    read = _record(con, "p-d", help="solution")
    assert read["grade"] == "fail" and read["trace_id"] is not None
    assert db.one(con, "SELECT grade, help, graded FROM attempt WHERE id = ?", (read["attempt_id"],)) == {
        "grade": "fail", "help": "solution", "graded": 0}
    assert all(signal < 0 for signal, _ in _evidence(con, read["attempt_id"]).values())
    assert _mastery(con, "t:D")["n_pass"] == 0

    nudged = _record(con, "p-b", help="hint")
    assert nudged["grade"] == "hint" and _evidence(con, nudged["attempt_id"])["t:B"] == (0.4, engine.HINTED_PASS)


def test_a_hinted_pass_alone_never_makes_a_block_solid(con):
    now = time.time()
    for i in range(6):                                              # six sittings, each past SITTING_S
        _record(con, "p-a", grade="hint", ts=now - (6 - i) * 4 * 3600)
    a = _mastery(con, "t:A")
    assert a["p"] >= mastery.SOLID_P and a["state"] == "shaky" and a["n_pass"] == 6
    _record(con, "p-a", grade="clean", ts=now + 4 * 3600)
    a = _mastery(con, "t:A")
    assert a["p"] >= mastery.SOLID_P and a["state"] == "shaky"     # one independent solve: one proof of two
    _record(con, "p-a", grade="clean", ts=now + 8 * 3600)
    assert _mastery(con, "t:A")["state"] == "solid"

    _record(con, "p-c", grade="self_fixed", ts=now - DAY)
    _record(con, "p-c", grade="self_fixed")
    assert _mastery(con, "t:C")["state"] == "solid"                 # self-fixed is independent: it proves


# The calibration's three claims (data/work/calibration.md, section 3), checked through the engine as it records
# today: evidence on the problem's own blocks, one event per sitting, the estimator by order.

def test_a_weak_block_never_becomes_shaky_by_time_alone(con):
    long_ago = time.time() - 400 * DAY
    _record(con, "p-b", "wrong", ts=long_ago)                       # all of the blame on B
    _record(con, "p-d", "wrong", ts=long_ago + DAY)                 # shared by D, B and C, B (the weakest) most
    for block in ("t:B", "t:D", "t:C"):
        for later in (0, 65, 365, 3650):
            assert mastery.recompute(con, block, time.time() + later * DAY) is None   # nothing moves
            assert _mastery(con, block)["state"] == "weak"


def test_one_clean_and_one_hinted_solve_are_not_solid(con):
    start = time.time() - 3 * DAY
    _record(con, "p-a", grade="clean", ts=start)
    _record(con, "p-a", grade="hint", ts=start + DAY)
    assert _mastery(con, "t:A")["state"] == "shaky"
    _record(con, "p-b", ts=start + 2 * DAY)                         # an implied pass on A on top: still not solid
    assert _mastery(con, "t:A")["state"] == "shaky"

    _record(con, "p-c", grade="hint", ts=start)                     # the other order
    _record(con, "p-c", grade="clean", ts=start + DAY)
    assert _mastery(con, "t:C")["state"] == "shaky"


def test_two_independent_solves_of_its_own_problems_are_solid(con):
    start = time.time() - 3 * DAY
    _record(con, "p-a", ts=start)
    assert _mastery(con, "t:A")["state"] == "shaky"                 # one is not enough
    _record(con, "p-a", ts=start + DAY)
    assert _mastery(con, "t:A")["state"] == "solid"
    _record(con, "p-c", grade="self_fixed", ts=start)               # the weakest pair of independent solves
    _record(con, "p-c", grade="self_fixed", ts=start + DAY)
    assert _mastery(con, "t:C")["state"] == "solid"
    _record(con, "p-b", ts=start)                                   # two sittings within SITTING_S are one solve
    _record(con, "p-b", ts=start + 60)
    assert _mastery(con, "t:B")["state"] == "shaky"


def test_legacy_detail_gives_the_grade(con):
    def legacy(slug, verdict, detail, **more):
        return engine.record_attempt(con, slug=slug, origin="legacy", verdict=verdict, detail=detail, **more)

    hinted = legacy("p-b", "accepted", {"legacy": "lc.db:1", "result": "hint", "miss": "code", "mode": "resolve"})
    assert _graded(con, hinted["attempt_id"]) == ("hint", "code", 1)
    assert _evidence(con, hinted["attempt_id"])["t:B"] == (0.4, engine.HINTED_PASS)
    fixed = legacy("p-c", "accepted", {"legacy": "lc.db:2", "result": "self_fixed"})
    assert _graded(con, fixed["attempt_id"]) == ("self_fixed", "", 1)    # no wrong row needed: the record says so
    clean = legacy("p-a", "accepted", {"legacy": "lc.db:3", "result": "clean", "miss": "idea"})
    assert _graded(con, clean["attempt_id"]) == ("clean", "", 1)          # a clean solve carries no miss
    failed = legacy("p-d", "wrong", {"legacy": "lc.db:4", "result": "fail", "miss": "idea"})
    assert _graded(con, failed["attempt_id"]) == ("fail", "idea", 1) and failed["trace_id"] is not None
    dayonly = legacy("p-a", "accepted", {"legacy": "state.json:solved:p-a@2026-01-01"})
    assert _graded(con, dayonly["attempt_id"]) == ("clean", "", 0)       # the record does not say: derived
    given = legacy("p-b", "accepted", {"legacy": "lc.db:5", "result": "clean"}, grade="hint")
    assert _graded(con, given["attempt_id"]) == ("hint", "", 1)          # a given grade beats the record


def test_record_attempt_refuses_an_unknown_grade_miss_or_help(con):
    for more in ({"grade": "great"}, {"grade": "hint", "miss": "luck"}, {"grade": "clean", "miss": "idea"},
                 {"help": "oracle"}):
        with pytest.raises(ValueError):
            _record(con, "p-a", **more)
    assert con.execute("SELECT COUNT(*) FROM attempt").fetchone()[0] == 0


def test_confirming_a_failure_a_later_solve_stands_for_moves_no_blame(con):
    start = time.time() - 3600
    wrong = _record(con, "p-d", "wrong", ts=start)
    _record(con, "p-d", ts=start + 5 * MINUTE)                      # self-fixed: the failure's evidence went
    engine.confirm_trace(con, wrong["trace_id"], "t:C")
    assert _evidence(con, wrong["attempt_id"]) == {}
    assert db.one(con, "SELECT confirmed FROM trace WHERE attempt_id = ?", (wrong["attempt_id"],))["confirmed"] == "t:C"
    assert _mastery(con, "t:C")["n_fail"] == 0
    engine.recredit(con, "t")                                       # the replay agrees
    assert _evidence(con, wrong["attempt_id"]) == {} and _mastery(con, "t:C")["n_fail"] == 0
    assert db.one(con, "SELECT confirmed FROM trace WHERE attempt_id = ?", (wrong["attempt_id"],))["confirmed"] == "t:C"


def test_a_failure_never_touches_a_block_that_is_neither_primary_nor_required(con):
    lone = _record(con, "p-e", "wrong", symptoms=["missing_rows"])  # E needs D, which needs B and C, which need A
    suspects = {s["block_id"] for s in db.jload(
        db.one(con, "SELECT suspects FROM trace WHERE id = ?", (lone["trace_id"],))["suspects"], [])}
    assert suspects > {"t:E"}                                       # the trace still looks below E
    assert _evidence(con, lone["attempt_id"]) == {"t:E": (engine.FAILURE, "suspect")}
    assert [_mastery(con, b)["state"] for b in ("t:D", "t:B", "t:C", "t:A")] == ["unseen"] * 4

    wide = _record(con, "p-d", "wrong")                             # p-d requires B and C; A only helps D
    assert set(_evidence(con, wide["attempt_id"])) == {"t:D", "t:B", "t:C"}
    assert _mastery(con, "t:A")["state"] == "unseen" and _mastery(con, "t:F")["state"] == "unseen"


def test_the_weaker_of_two_own_blocks_takes_more(con):
    start = time.time() - 2 * DAY
    _record(con, "p-c", ts=start)                                   # C: two clean solves in two sittings
    _record(con, "p-c", ts=start + DAY)
    _record(con, "p-b", "wrong", ts=start + DAY)                    # B: a failure of its own
    when = time.time()
    before = {b: mastery.compute(con, b, when)["p"] for b in ("t:D", "t:B", "t:C")}
    assert before["t:B"] < 0.5 == before["t:D"] < before["t:C"]

    out = _record(con, "p-d", "wrong", ts=when)
    blame = {b: signal for b, (signal, _) in _evidence(con, out["attempt_id"]).items()}
    gaps = {b: 1 - p for b, p in before.items()}
    assert blame == {b: pytest.approx(engine.FAILURE * g / sum(gaps.values()), abs=1e-4) for b, g in gaps.items()}
    assert blame["t:B"] < blame["t:D"] < blame["t:C"] < 0           # the least known takes most

    replayed = engine.recredit(con, "t")                            # the replay shares it the same way
    assert replayed["traces"] == 2
    assert {b: s for b, (s, _) in _evidence(con, out["attempt_id"]).items()} == {
        b: pytest.approx(s, abs=2e-3) for b, s in blame.items()}


def test_confirm_still_moves_all_of_the_blame(con):
    failed = _record(con, "p-d", "wrong")
    assert len(_evidence(con, failed["attempt_id"])) == 3
    done = engine.confirm_trace(con, failed["trace_id"], "t:A")     # any block, even one the problem does not require
    assert _evidence(con, failed["attempt_id"]) == {"t:A": (engine.FAILURE, "confirmed")}
    assert {m["block_id"]: m["state"] for m in done["mastery"]} == {
        "t:A": "weak", "t:D": "unseen", "t:B": "unseen", "t:C": "unseen"}
    engine.recredit(con, "t")
    assert _evidence(con, failed["attempt_id"]) == {"t:A": (engine.FAILURE, "confirmed")}


def test_the_block_shows_each_problems_grade_and_last_solve(con):
    hinted_at = time.time() - 2 * DAY
    _record(con, "p-a", help="hint", ts=hinted_at)
    a = engine.block_detail(con, "t:A")["problems"][0]
    assert (a["slug"], a["grade"], a["solved_ts"], a["status"]) == ("p-a", "hint", hinted_at, "accepted")
    _record(con, "p-a", help="solution")                            # accepted, but from the solution: not solved
    a = engine.block_detail(con, "t:A")
    assert (a["problems"][0]["grade"], a["problems"][0]["solved_ts"]) == ("fail", hinted_at)
    assert [e["grade"] for e in a["evidence"]] == ["fail", "hint"]
    c = engine.block_detail(con, "t:C")["problems"][0]
    assert (c["slug"], c["grade"], c["solved_ts"]) == ("p-c", "", 0)    # never attempted


# ───────────────────────── set_grade ─────────────────────────

def test_set_grade_from_clean_to_fail_then_to_hint(con):
    out = _record(con, "p-d", symptoms=["missing_rows"])
    assert _mastery(con, "t:D")["state"] == "shaky"

    failed = engine.set_grade(con, out["attempt_id"], "fail", "idea")
    assert set(failed) == {"attempt", "mastery"}
    assert failed["attempt"] | {"ts": 0} == {"id": out["attempt_id"], "slug": "p-d", "track": "t", "ts": 0,
                                             "origin": "submit", "verdict": "accepted", "block_id": "t:D",
                                             "grade": "fail", "miss": "idea", "help": "", "graded": 1}
    blame = _evidence(con, out["attempt_id"])
    assert set(blame) == {"t:D", "t:B", "t:C"}                     # the problem's own blocks
    assert all(signal < 0 and reason == "suspect" for signal, reason in blame.values())
    assert db.one(con, "SELECT COUNT(*) AS n FROM trace WHERE attempt_id = ?", (out["attempt_id"],))["n"] == 1
    d = next(m for m in failed["mastery"] if m["block_id"] == "t:D")
    assert d["was"] == "shaky" and d["p"] < mastery.UNSEEN_P and _mastery(con, "t:D")["n_pass"] == 0
    assert [t["attempt_id"] for t in engine.graph(con, "t")["open_traces"]] == [out["attempt_id"]]

    hinted = engine.set_grade(con, out["attempt_id"], "hint")
    assert (hinted["attempt"]["grade"], hinted["attempt"]["miss"], hinted["attempt"]["graded"]) == ("hint", "", 1)
    assert _evidence(con, out["attempt_id"]) == {
        "t:D": (0.4, engine.HINTED_PASS), "t:B": (0.2, "required_pass"), "t:C": (0.2, "required_pass")}
    assert {m["block_id"]: m["state"] for m in hinted["mastery"]}["t:D"] == "shaky"
    assert db.one(con, "SELECT COUNT(*) AS n FROM trace WHERE attempt_id = ?", (out["attempt_id"],))["n"] == 1
    assert engine.graph(con, "t")["open_traces"] == []              # a solve's trace is not open


def test_set_grade_from_fail_to_hint_on_an_accept_after_the_solution(con):
    read = _record(con, "p-b", help="solution")
    assert _mastery(con, "t:B")["n_fail"] == 1 and _mastery(con, "t:B")["n_pass"] == 0
    out = engine.set_grade(con, read["attempt_id"], "hint", "code")
    assert _evidence(con, read["attempt_id"]) == {"t:B": (0.4, engine.HINTED_PASS), "t:A": (0.1, "implied_pass")}
    assert (out["attempt"]["grade"], out["attempt"]["miss"], out["attempt"]["help"]) == ("hint", "code", "solution")
    assert _mastery(con, "t:B")["n_fail"] == 0 and _mastery(con, "t:B")["state"] == "shaky"


def test_set_grade_re_derives_the_whole_sitting(con):
    start = time.time() - 2 * 3600
    wrong = _record(con, "p-d", "wrong", ts=start)
    solved = _record(con, "p-d", ts=start + 40 * MINUTE)
    assert solved["grade"] == "self_fixed" and _evidence(con, wrong["attempt_id"]) == {}

    engine.set_grade(con, solved["attempt_id"], "fail")           # nothing solved it: the wrong submit counts again
    assert _evidence(con, wrong["attempt_id"]) and all(s < 0 for s, _ in _evidence(con, solved["attempt_id"]).values())
    assert _mastery(con, "t:D")["n_fail"] == 2 and _mastery(con, "t:D")["n_pass"] == 0

    engine.set_grade(con, solved["attempt_id"], "clean")
    assert _evidence(con, wrong["attempt_id"]) == {}
    assert _evidence(con, solved["attempt_id"])["t:D"] == (1.0, "primary_pass")
    assert _mastery(con, "t:D")["n_fail"] == 0 and _graded(con, wrong["attempt_id"]) == ("fail", "", 0)


def test_set_grade_refuses_what_it_does_not_know(con):
    out = _record(con, "p-d")
    run = _record(con, "p-d", origin="run_local")                   # a passing run does not count
    for args, error in (((999, "clean"), engine.NotFound), ((out["attempt_id"], "great"), ValueError),
                        ((out["attempt_id"], ""), ValueError), ((out["attempt_id"], "hint", "luck"), ValueError),
                        ((out["attempt_id"], "clean", "idea"), ValueError), ((run["attempt_id"], "clean"), ValueError)):
        with pytest.raises(error):
            engine.set_grade(con, *args)
    assert _graded(con, out["attempt_id"]) == ("clean", "", 0)


# ───────────────────────── regrade and recredit ─────────────────────────

def _history(con) -> dict[str, int]:
    start = time.time() - 3 * DAY
    ids = {"wrong": _record(con, "p-d", "wrong", ts=start)["attempt_id"],
           "fixed": _record(con, "p-d", ts=start + 10 * MINUTE)["attempt_id"],
           "legacy": engine.record_attempt(con, slug="p-b", origin="legacy", verdict="accepted", ts=start + DAY,
                                           detail={"legacy": "lc.db:1", "result": "hint"})["attempt_id"],
           "nudged": _record(con, "p-c", help="hint", ts=start + 2 * DAY)["attempt_id"],
           "run": _record(con, "p-c", origin="run_local", ts=start + 2 * DAY + MINUTE)["attempt_id"]}
    return ids


def _snapshot(con) -> tuple:
    return (db.rows(con, "SELECT id, grade, miss, help, graded FROM attempt ORDER BY id"),
            db.rows(con, "SELECT attempt_id, block_id, signal, reason FROM evidence ORDER BY attempt_id, block_id"),
            db.rows(con, "SELECT block_id, state, n_pass, n_fail FROM mastery ORDER BY block_id"))


def test_regrade_fills_the_grades_of_old_rows_and_is_idempotent(con):
    ids = _history(con)
    recorded = _snapshot(con)
    con.execute("UPDATE attempt SET grade = '', miss = '', graded = 0")    # rows from before grades
    con.commit()

    out = engine.regrade(con, "t")
    assert out["filled"] == 4 and out["grades"] == {"t": {"fail": 1, "hint": 2, "self_fixed": 1}}   # counted only
    assert (out["attempts"], out["credited"], out["traces"]) == (5, 3, 1)
    assert _graded(con, ids["legacy"]) == ("hint", "", 1) and _graded(con, ids["fixed"]) == ("self_fixed", "", 0)
    assert _graded(con, ids["run"]) == ("", "", 0)
    assert _snapshot(con)[0] == recorded[0]                         # the grades record_attempt would have given
    assert _snapshot(con)[1:] == recorded[1:]                       # and the same evidence and mastery

    first = _snapshot(con)
    again = engine.regrade(con, "t")
    assert again["filled"] == 0 and _snapshot(con) == first
    assert engine.regrade(con)["grades"] == out["grades"]
    with pytest.raises(engine.NotFound):
        engine.regrade(con, "nope")


def test_recredit_keeps_the_learners_grades_and_derives_the_rest_again(con):
    ids = _history(con)
    engine.set_grade(con, ids["fixed"], "hint", "idea")
    con.execute("UPDATE attempt SET grade = 'clean' WHERE id = ?", (ids["nudged"],))   # a stale derived grade
    con.commit()
    engine.recredit(con, "t")
    assert _graded(con, ids["fixed"]) == ("hint", "idea", 1)        # graded = 1: never overwritten
    assert _graded(con, ids["nudged"]) == ("hint", "", 0)           # graded = 0: derived again from its help
    assert _graded(con, ids["legacy"]) == ("hint", "", 1)
    assert _evidence(con, ids["fixed"])["t:D"] == (0.4, engine.HINTED_PASS)
    assert _evidence(con, ids["wrong"]) == {}                       # the hinted solve stands for its sitting


# ───────────────────────── routes ─────────────────────────

@pytest.fixture
def client(con, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    return TestClient(Starlette(routes=grades_api.routes))


def test_get_grades(client):
    body = client.get("/api/grades").json()
    assert body == grades.catalog()
    assert [(g["id"], g["credit"]) for g in body["grades"]] == [
        ("clean", 1.0), ("self_fixed", 0.8), ("hint", 0.4), ("fail", 0.0)]


def test_post_a_grade(con, client):
    out = _record(con, "p-d")
    done = client.post(f"/api/attempt/{out['attempt_id']}/grade", json={"grade": "self_fixed", "miss": "boundary"})
    assert done.status_code == 200
    body = done.json()
    assert set(body) == {"attempt", "mastery"}
    assert (body["attempt"]["id"], body["attempt"]["grade"], body["attempt"]["miss"], body["attempt"]["graded"]) == (
        out["attempt_id"], "self_fixed", "boundary", 1)
    assert all(set(m) == {"block_id", "state", "p", "was"} for m in body["mastery"])
    assert _evidence(con, out["attempt_id"])["t:D"] == (0.8, "primary_pass")
    block = engine.block_detail(con, "t:D")
    assert block["problems"][0]["grade"] == "self_fixed" and block["evidence"][0]["grade"] == "self_fixed"

    hinted = client.post(f"/api/attempt/{out['attempt_id']}/grade", json={"grade": "hint"})   # miss left out
    assert hinted.status_code == 200 and hinted.json()["attempt"]["miss"] == ""


def test_post_a_bad_grade_answers_with_an_error(con, client):
    out = _record(con, "p-d")
    run = _record(con, "p-d", origin="run_local")
    url = f"/api/attempt/{out['attempt_id']}/grade"
    for response, status in (
        (client.post(url, json={"grade": "great"}), 400),
        (client.post(url, json={"grade": "hint", "miss": "luck"}), 400),
        (client.post(url, json={"grade": "clean", "miss": "idea"}), 400),
        (client.post(url, json={"grade": 3}), 400),
        (client.post(url, json={"miss": "idea"}), 400),
        (client.post(url, json=["clean"]), 400),
        (client.post(url, content=b"not json"), 400),
        (client.post(f"/api/attempt/{run['attempt_id']}/grade", json={"grade": "clean"}), 400),
        (client.post("/api/attempt/999/grade", json={"grade": "clean"}), 404),
    ):
        assert response.status_code == status
        assert set(response.json()) == {"error"} and response.json()["error"]
    assert _graded(con, out["attempt_id"]) == ("clean", "", 0)
