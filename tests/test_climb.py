"""The climb (blocks/climb.py): rungs, top, kept and carried, flags, standing, next steps, block roll-ups, the journey
and the routes.

The curriculum: A (foundation; propositions p1..p4), B (needs A; p1, p2), C (needs A; no propositions) and D
(foundation; p1), in two milestones (m1 = A; m2 = B, C, D). Which problems turn on which propositions, and whether
each is plain for them:

  a-learn   A learn                 A/p1 plain, A/p2 plain
  a-prac    A practice              A/p1
  a-cold    A cold                  A/p1, A/p3
  b-learn   B learn, requires A     B/p1 plain, B/p2 plain, A/p1 (another block: not plain, half the signal)
  b-learn2  B learn                 B/p2 plain
  c-one, c-two                      C's own problems, no propositions
  d-learn   D learn                 D/p1 plain
  d-prac    D practice              D/p1

So A/p1 and D/p1 can show carrying (top 5); A/p2, A/p3 and B/p1 have one problem and B/p2 two plain ones (top 4);
A/p4 has no problem (top 0, not testable). Attempts are written straight into the attempt table with their grade, at
fixed times. Standing is checked by states and orderings, so that a change of estimator in blocks/mastery.py does not
break these tests; the only exact p is mastery.UNSEEN_P, for a proposition with no evidence or none to blame.
"""
from __future__ import annotations

import datetime as dt
import itertools
import sys
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # `uv run pytest` does not put the repository on the path

from blocks import climb, config, curriculum, db, engine, grades, mastery, roadmap  # noqa: E402
from blocks.api import climb as climb_api  # noqa: E402

DAY = 86400.0
HOUR = 3600.0
MINUTE = 60.0
NOW = dt.datetime(2026, 11, 25, 12, tzinfo=dt.UTC).timestamp()   # a Wednesday noon: the same week anywhere
T0 = NOW - 30 * DAY
NEUTRAL = mastery.UNSEEN_P


def _block(code: str, kind: str = "derived", milestone: str = "m1", props: tuple = ()) -> dict:
    return {"id": code, "chapter": "1", "name": f"Block {code}", "short": code, "kind": kind, "milestone": milestone,
            "definition": f"What {code} is.", "props": list(props)}


def _axiom(pid: str) -> dict:
    return {"id": pid, "kind": "axiom", "text": f"{pid} holds."}


DOC = {
    "format": 1,
    "track": {"id": "t", "name": "Test", "goal": "Pass the tests."},
    "chapters": [{"id": "1", "name": "One"}],
    "milestones": [{"id": "m1", "name": "Base"}, {"id": "m2", "name": "Built on it"}],
    "blocks": [
        _block("A", "foundation", "m1", tuple(_axiom(f"A/p{k}") for k in (1, 2, 3, 4))),
        _block("B", milestone="m2", props=({"id": "B/p1", "kind": "derived", "text": "B follows.", "from": ["A/p1"],
                                            "why": "one step"}, _axiom("B/p2"))),
        _block("C", milestone="m2"),
        _block("D", "foundation", "m2", (_axiom("D/p1"),)),
    ],
    "edges": [{"from": "A", "to": "B", "kind": "needs", "why": "B uses A"},
              {"from": "A", "to": "C", "kind": "needs", "why": "C uses A"}],
    "problems": [
        {"slug": "a-learn", "primary": "A", "tier": "learn", "props": ["A/p1", "A/p2"]},
        {"slug": "a-prac", "primary": "A", "tier": "practice", "props": ["A/p1"]},
        {"slug": "a-cold", "primary": "A", "tier": "cold", "props": ["A/p1", "A/p3"]},
        {"slug": "b-learn", "primary": "B", "tier": "learn", "requires": ["A"], "props": ["B/p1", "B/p2", "A/p1"]},
        {"slug": "b-learn2", "primary": "B", "tier": "learn", "props": ["B/p2"]},
        {"slug": "c-one", "primary": "C", "tier": "learn"},
        {"slug": "c-two", "primary": "C", "tier": "practice"},
        {"slug": "d-learn", "primary": "D", "tier": "learn", "props": ["D/p1"]},
        {"slug": "d-prac", "primary": "D", "tier": "practice", "props": ["D/p1"]},
    ],
}
SLUGS = ("a-learn", "a-prac", "a-cold", "b-learn", "b-learn2", "c-one", "c-two", "d-learn", "d-prac")
PROP_FIELDS = {"rung", "top", "state", "p", "kept", "carried", "flags", "n_problems", "n_solo", "next", "wait_until",
               "due_at"}


@pytest.fixture
def con(tmp_path):
    con = db.connect(tmp_path / "t.db")
    curriculum.load(con, DOC)
    for i, slug in enumerate(SLUGS):
        con.execute("INSERT INTO problem (slug, track, num, title, diff, content) VALUES (?,?,?,?,?,?)",
                    (slug, "t", 100 + i, slug.upper(), "E", "<p>statement</p>"))
    con.commit()
    yield con
    con.close()


def _solve(con, slug: str, grade: str, ts: float, *, origin: str = "manual", verdict: str | None = None,
           counts: int = 1, miss: str = "", help: str = "", graded: int = 1, detail: dict | None = None) -> int:
    """Write one attempt as the engine stores it (grade, miss, help, graded) and return its id."""
    verdict = verdict or ("wrong" if grade == "fail" else "accepted")
    attempt_id = con.execute(
        "INSERT INTO attempt (ts, day, track, slug, origin, verdict, counts, minutes, detail, grade, miss, help,"
        " graded) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (ts, dt.date.fromtimestamp(ts).isoformat(), "t", slug, origin, verdict, counts, 5, db.jdump(detail or {}),
         grade, miss, help, graded)).lastrowid
    con.commit()
    return attempt_id


def _trace(con, attempt_id: int, confirmed: str, ai: dict | None = None) -> None:
    con.execute("INSERT INTO trace (attempt_id, created, origin, suspects, ai, confirmed) VALUES (?,?,?,?,?,?)",
                (attempt_id, 0, "t:B", "[]", db.jdump(ai) if ai else "", confirmed))
    con.commit()


def _props(con, now: float = NOW) -> dict:
    return climb.track_view(con, "t", now)["props"]


def _prop(con, q: str, now: float) -> dict:
    return _props(con, now)[f"t:{q}"]


def _rung(con, q: str, now: float) -> int:
    return _prop(con, q, now)["rung"]


def _ladder(con, block: str, q: str, now: float) -> list[dict]:
    return climb.block_view(con, f"t:{block}", now)["props"][f"t:{q}"]["ladder"]


# ───────────────────────── rungs, kept and carried, top ─────────────────────────

def test_each_rung_and_the_solve_that_earns_it(con):
    steps = [("a-prac", "fail", 0, 1), ("a-learn", "hint", 1, 2), ("a-learn", "clean", 2, 3),
             ("a-learn", "clean", 3, 3),            # the same problem a day later: neither kept nor carried
             ("a-prac", "self_fixed", 4, 4),        # a second problem, not plain: carried
             ("a-learn", "clean", 10.9, 4),         # 6.9 days after the solve before it: not kept yet
             ("a-learn", "clean", 17.9, 5)]         # 7 days after the solve before it: kept, so both
    assert _rung(con, "A/p1", T0) == 0
    for slug, grade, day, rung in steps:
        _solve(con, slug, grade, T0 + day * DAY)
        assert _rung(con, "A/p1", T0 + day * DAY + 1) == rung, (slug, grade, day)

    ladder = _ladder(con, "A", "A/p1", T0 + 18 * DAY)
    assert [(r["rung"], r["key"], r["reached"]) for r in ladder] == [
        (1, "met", True), (2, "guided", True), (3, "solo", True), (4, "firm", True), (5, "mastered", True)]
    assert [(r["by"]["slug"], r["by"]["ts"], r["by"]["grade"]) for r in ladder] == [
        ("a-prac", T0, "fail"), ("a-learn", T0 + DAY, "hint"), ("a-learn", T0 + 2 * DAY, "clean"),
        ("a-prac", T0 + 4 * DAY, "self_fixed"), ("a-learn", T0 + 17.9 * DAY, "clean")]
    assert ladder[3]["how"] == "carried" and all("how" not in r for r in ladder if r["rung"] != 4)
    assert ladder[0]["by"] == {"slug": "a-prac", "num": 101, "title": "A-PRAC", "ts": T0, "grade": "fail"}
    assert [r["name"] for r in ladder] == ["Met", "Guided", "Solo", "Firm", "Mastered"]
    assert all(r["test"] for r in ladder)


def test_firm_by_keeping_then_mastered_by_carrying(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-learn", "clean", T0 + 7 * DAY)          # the same problem, a week after: kept
    p = _prop(con, "A/p1", T0 + 7 * DAY + 1)
    assert (p["rung"], p["kept"], p["carried"]) == (4, True, False)
    assert _ladder(con, "A", "A/p1", T0 + 7 * DAY + 1)[3]["how"] == "kept"
    _solve(con, "a-prac", "clean", T0 + 8 * DAY)           # and a second problem, not plain: carried
    p = _prop(con, "A/p1", T0 + 8 * DAY + 1)
    assert (p["rung"], p["kept"], p["carried"]) == (5, True, True)
    ladder = _ladder(con, "A", "A/p1", T0 + 8 * DAY + 1)
    assert (ladder[3]["by"]["ts"], ladder[3]["how"], ladder[4]["by"]["slug"]) == (T0 + 7 * DAY, "kept", "a-prac")


def test_the_gap_counts_from_the_solve_before_it_of_any_grade(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-learn", "fail", T0 + 5 * DAY)
    _solve(con, "a-learn", "clean", T0 + 8 * DAY)          # 8 days after the first solve, 3 after the fail: not kept
    assert (_prop(con, "A/p2", T0 + 9 * DAY)["rung"], _prop(con, "A/p2", T0 + 9 * DAY)["kept"]) == (3, False)
    _solve(con, "a-learn", "clean", T0 + 15 * DAY)
    assert _prop(con, "A/p2", T0 + 15 * DAY + 1)["kept"]

    _solve(con, "a-cold", "fail", T0)                      # a fail, then a first solve on your own a week later:
    _solve(con, "a-cold", "clean", T0 + 7 * DAY)           # that is kept too (the rule counts any earlier solve)
    p = _prop(con, "A/p3", T0 + 7 * DAY + 1)
    assert (p["rung"], p["kept"], p["n_solo"]) == (4, True, 1)


def test_a_first_clean_solve_climbs_three_rungs_at_once_and_a_fail_takes_nothing_back(con):
    _solve(con, "a-learn", "clean", T0)
    ladder = _ladder(con, "A", "A/p1", T0 + 1)
    assert [r["reached"] for r in ladder] == [True, True, True, False, False]
    assert {r["by"]["ts"] for r in ladder[:3]} == {T0} and (ladder[3]["by"], ladder[3]["how"]) == (None, None)
    _solve(con, "a-learn", "fail", T0 + DAY)
    _solve(con, "a-learn", "fail", T0 + 2 * DAY)
    assert _rung(con, "A/p1", T0 + 2 * DAY + 1) == 3


def test_hints_alone_never_reach_solo(con):
    for day in range(10):
        _solve(con, "a-learn", "hint", T0 + day * 7 * DAY)  # spaced, but a hint is not on your own
    p = _prop(con, "A/p2", T0 + 70 * DAY)
    assert (p["rung"], p["n_solo"], p["kept"]) == (2, 0, False)


def test_top_with_no_one_and_several_problems(con):
    props = _props(con)
    assert {q: (props[f"t:{q}"]["top"], props[f"t:{q}"]["n_problems"]) for q in
            ("A/p4", "A/p2", "A/p3", "B/p1", "B/p2", "A/p1", "D/p1")} == {
        "A/p4": (0, 0),                                     # no problem
        "A/p2": (4, 1), "A/p3": (4, 1), "B/p1": (4, 1),     # one problem: it cannot carry over
        "B/p2": (4, 2),                                     # two, both plain
        "A/p1": (5, 4), "D/p1": (5, 2),                     # one of them not plain
    }
    assert props["t:A/p4"] == {"rung": 0, "top": 0, "state": "unseen", "p": NEUTRAL, "kept": False, "carried": False,
                               "flags": [], "n_problems": 0, "n_solo": 0, "next": None, "wait_until": 0.0,
                               "due_at": 0.0}
    assert all(set(p) == PROP_FIELDS for p in props.values())


def test_a_proposition_with_one_problem_is_firm_at_most(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-learn", "clean", T0 + 7 * DAY)
    p = _prop(con, "A/p2", T0 + 8 * DAY)
    assert (p["rung"], p["top"], p["kept"], p["carried"], p["next"], p["wait_until"]) == (4, 4, True, False, None, 0)


def test_carried_needs_two_problems_one_of_them_not_plain(con):
    _solve(con, "b-learn", "clean", T0)
    _solve(con, "b-learn2", "clean", T0 + DAY)              # both plain for B/p2
    p = _prop(con, "B/p2", T0 + 2 * DAY)
    assert (p["rung"], p["n_solo"], p["top"], p["carried"]) == (3, 2, 4, False)

    assert _rung(con, "A/p1", T0 + 2 * DAY) == 3            # b-learn alone: one problem
    _solve(con, "a-learn", "clean", T0 + 2 * DAY)            # plain for A/p1; b-learn is not (another block)
    p = _prop(con, "A/p1", T0 + 2 * DAY + 1)
    assert (p["rung"], p["carried"], p["kept"]) == (4, True, False)


def test_a_hint_on_a_second_problem_does_not_carry_but_a_solve_on_your_own_does(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-cold", "hint", T0 + HOUR * 4)
    assert _rung(con, "A/p1", T0 + DAY) == 3
    _solve(con, "a-cold", "clean", T0 + DAY)
    assert _rung(con, "A/p1", T0 + DAY + 1) == 4


# ───────────────────────── flags ─────────────────────────

def test_slipped_is_cleared_only_by_a_solve_a_day_later_on_the_same_problem(con):
    _solve(con, "a-learn", "clean", T0)
    assert _prop(con, "A/p2", T0 + 1)["flags"] == []
    _solve(con, "a-learn", "hint", T0 + DAY)
    p = _prop(con, "A/p2", T0 + DAY + 1)
    assert (p["rung"], p["flags"]) == (3, ["slipped"])
    assert p["next"] == {"slug": "a-learn", "why": climb.WHY["slipped_later"], "rung": 3, "fresh": False}
    _solve(con, "a-learn", "clean", T0 + DAY + 5 * HOUR)    # the same problem, the same day: not cleared
    assert _prop(con, "A/p2", T0 + DAY + 6 * HOUR)["flags"] == ["slipped"]
    assert _prop(con, "A/p2", T0 + 2 * DAY)["next"] == {"slug": "a-learn", "why": climb.WHY["slipped"], "rung": 3,
                                                        "fresh": False}
    _solve(con, "a-learn", "clean", T0 + 2 * DAY)           # a day after the hint: cleared
    assert _prop(con, "A/p2", T0 + 2 * DAY + 1)["flags"] == []
    _solve(con, "a-learn", "fail", T0 + 3 * DAY)
    assert _prop(con, "A/p2", T0 + 3 * DAY + 1)["flags"] == ["slipped"]


def test_another_problem_clears_a_slip_at_once(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-learn", "fail", T0 + DAY)
    props = _props(con, T0 + DAY + 1)
    assert props["t:A/p1"]["flags"] == props["t:A/p2"]["flags"] == ["slipped"]
    assert props["t:A/p1"]["next"] == {"slug": "b-learn", "why": climb.WHY["slipped_other"], "rung": 3,
                                       "fresh": True}
    _solve(con, "a-prac", "clean", T0 + DAY + 2 * HOUR)
    props = _props(con, T0 + DAY + 3 * HOUR)
    assert (props["t:A/p1"]["flags"], props["t:A/p1"]["rung"]) == ([], 4)
    assert props["t:A/p2"]["flags"] == ["slipped"]           # its record has a-learn only


def test_nothing_slips_below_solo_but_a_same_day_fix_leaves_it_slipped(con):
    _solve(con, "a-cold", "fail", T0)
    assert _prop(con, "A/p3", T0 + 1)["flags"] == []
    _solve(con, "a-cold", "clean", T0 + 5 * HOUR)           # after the sitting, but the same day
    p = _prop(con, "A/p3", T0 + 6 * HOUR)
    assert (p["rung"], p["flags"], p["next"]["why"]) == (3, ["slipped"], climb.WHY["slipped_later"])
    _solve(con, "a-cold", "clean", T0 + DAY + HOUR)
    assert _prop(con, "A/p3", T0 + DAY + 2 * HOUR)["flags"] == []


def test_due_at_starts_at_fourteen_days_and_doubles_with_each_spaced_solve(con):
    _solve(con, "a-cold", "fail", T0)
    assert _prop(con, "A/p3", T0 + 1)["due_at"] == 0.0      # below solo: no review date
    _solve(con, "a-learn", "clean", T0)
    assert _prop(con, "A/p2", T0 + 1)["due_at"] == T0 + 14 * DAY
    assert _prop(con, "A/p2", T0 + 14 * DAY)["flags"] == []
    late = _prop(con, "A/p2", T0 + 14 * DAY + 1)
    assert late["flags"] == ["due"]
    assert late["next"] == {"slug": "a-learn", "why": climb.WHY["keep"], "rung": 4, "fresh": False}
    _solve(con, "a-learn", "clean", T0 + 20 * DAY)          # spaced: 28 days
    assert _prop(con, "A/p2", T0 + 21 * DAY)["due_at"] == T0 + 48 * DAY
    _solve(con, "a-learn", "clean", T0 + 50 * DAY)          # spaced: 56
    assert _prop(con, "A/p2", T0 + 51 * DAY)["due_at"] == T0 + 106 * DAY
    _solve(con, "a-learn", "clean", T0 + 50 * DAY + 4 * HOUR)   # not spaced: the same interval, from this solve
    assert _prop(con, "A/p2", T0 + 51 * DAY)["due_at"] == T0 + 106 * DAY + 4 * HOUR
    _solve(con, "a-learn", "clean", T0 + 110 * DAY)         # spaced: 112
    _solve(con, "a-learn", "clean", T0 + 230 * DAY)         # spaced: 224, at most 180
    assert _prop(con, "A/p2", T0 + 231 * DAY)["due_at"] == T0 + 410 * DAY
    _solve(con, "a-learn", "hint", T0 + 240 * DAY)          # not on your own: the date stays
    p = _prop(con, "A/p2", T0 + 241 * DAY)
    assert (p["due_at"], p["flags"]) == (T0 + 410 * DAY, ["slipped"])


def test_due_at_the_top_offers_the_least_recently_solved_problem(con):
    _solve(con, "b-learn", "clean", T0)
    _solve(con, "b-learn", "clean", T0 + 7 * DAY)          # kept: firm, at the top for both
    props = _props(con, T0 + 8 * DAY)
    assert [(props[q]["rung"], props[q]["top"], props[q]["next"], props[q]["due_at"]) for q in ("t:B/p1", "t:B/p2")] \
        == [(4, 4, None, T0 + 35 * DAY)] * 2
    props = _props(con, T0 + 35 * DAY + 1)
    assert props["t:B/p2"]["next"] == {"slug": "b-learn2", "why": climb.WHY["due"], "rung": 4, "fresh": True}
    assert props["t:B/p1"]["next"] == {"slug": "b-learn", "why": climb.WHY["due"], "rung": 4, "fresh": False}


def test_mastered_has_no_next_step_unless_due(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-prac", "clean", T0 + DAY)
    _solve(con, "a-cold", "clean", T0 + 8 * DAY)
    _solve(con, "b-learn", "clean", T0 + 8 * DAY + 4 * HOUR)
    p = _prop(con, "A/p1", T0 + 9 * DAY)
    assert (p["rung"], p["next"], p["wait_until"], p["n_solo"]) == (5, None, 0.0, 4)
    assert p["due_at"] == T0 + 36 * DAY + 4 * HOUR          # one spaced solve: 28 days after the newest
    due = _prop(con, "A/p1", T0 + 37 * DAY)
    assert due["flags"] == ["due"]
    assert due["next"] == {"slug": "a-learn", "why": climb.WHY["due"], "rung": 5, "fresh": False}


# ───────────────────────── standing ─────────────────────────

def test_standing_orders_the_grades(con):
    _solve(con, "a-learn", "clean", NOW)
    _solve(con, "a-cold", "self_fixed", NOW)
    _solve(con, "d-learn", "hint", NOW)
    props = _props(con)
    assert props["t:A/p2"]["p"] > props["t:A/p3"]["p"] > props["t:D/p1"]["p"] > NEUTRAL
    assert "weak" not in {props[q]["state"] for q in ("t:A/p2", "t:A/p3", "t:D/p1")}


def test_standing_halves_a_pass_through_another_block(con):
    _solve(con, "b-learn", "clean", NOW)
    props = _props(con)
    assert props["t:B/p1"]["p"] > props["t:A/p1"]["p"] > NEUTRAL


def test_hinted_solves_are_not_proof_for_solid(con):
    for k in range(6):
        _solve(con, "a-learn", "hint", NOW - k * 4 * HOUR)
        _solve(con, "d-learn", "clean", NOW - k * 4 * HOUR)
    props = _props(con)
    assert props["t:D/p1"]["state"] == "solid"
    assert props["t:A/p2"]["state"] == "shaky" and props["t:A/p2"]["p"] < props["t:D/p1"]["p"]


def test_a_proposition_is_solid_after_two_independent_solves_and_not_one(con):
    _solve(con, "a-learn", "clean", NOW - 2 * DAY)
    _solve(con, "a-learn", "hint", NOW - DAY)
    props = _props(con)
    assert props["t:A/p2"]["state"] == "shaky"                 # one independent solve and a hinted one: one proof
    _solve(con, "a-learn", "self_fixed", NOW)
    props = _props(con)
    assert props["t:A/p2"]["state"] == "solid"                 # two independent solves: mastery.PROOF_COUNT
    assert _props(con, NOW + 400 * DAY)["t:A/p2"]["state"] == "solid"   # time alone moves no standing ...
    assert "due" in _props(con, NOW + 400 * DAY)["t:A/p2"]["flags"]     # ... it asks for a check instead


def test_a_fail_is_split_equally_among_the_propositions_its_problem_turns_on(con):
    _solve(con, "a-cold", "fail", NOW)                      # A/p1 and A/p3: half each
    _solve(con, "b-learn", "fail", NOW + HOUR)              # B/p1, B/p2, A/p1: a third each
    props = _props(con, NOW + HOUR)
    assert props["t:B/p1"]["p"] == props["t:B/p2"]["p"]
    assert props["t:A/p1"]["p"] < props["t:A/p3"]["p"] < props["t:B/p1"]["p"] < NEUTRAL


def test_a_confirmed_trace_moves_the_fail_onto_that_blocks_propositions(con):
    failed = _solve(con, "b-learn", "fail", NOW)
    _trace(con, failed, "t:B")
    props = _props(con)
    assert props["t:B/p1"]["p"] == props["t:B/p2"]["p"] < NEUTRAL       # B/p1 and B/p2 share it
    assert (props["t:A/p1"]["p"], props["t:A/p1"]["rung"]) == (NEUTRAL, 1)   # in its record, but not to blame


def test_a_confirmed_trace_whose_ai_answer_named_a_proposition_puts_all_of_it_there(con):
    failed = _solve(con, "b-learn", "fail", NOW)
    _trace(con, failed, "t:B", {"block_id": "t:B", "prop_id": "t:B/p2", "summary": "s"})
    props = _props(con)
    assert props["t:B/p2"]["p"] < NEUTRAL and props["t:B/p2"]["state"] == "weak"
    assert props["t:B/p1"]["p"] == props["t:A/p1"]["p"] == NEUTRAL


def test_an_ai_answer_on_a_block_that_was_not_confirmed_does_not_count(con):
    failed = _solve(con, "b-learn", "fail", NOW)
    _trace(con, failed, "t:A", {"block_id": "t:B", "prop_id": "t:B/p2", "summary": "s"})
    props = _props(con)
    assert props["t:A/p1"]["p"] < NEUTRAL                    # the confirmed block's only proposition here
    assert props["t:B/p1"]["p"] == props["t:B/p2"]["p"] == NEUTRAL
    con.execute("UPDATE trace SET confirmed = ''")          # not confirmed: shared equally again
    con.commit()
    props = _props(con)
    assert props["t:B/p2"]["p"] == props["t:B/p1"]["p"] == props["t:A/p1"]["p"] < NEUTRAL


# ───────────────────────── sittings and old rows ─────────────────────────

def test_failures_fixed_in_the_same_sitting_are_part_of_the_solve(con):
    _solve(con, "a-learn", "fail", T0, origin="submit")
    _solve(con, "a-learn", "fail", T0 + 2 * HOUR, origin="submit")
    _solve(con, "a-learn", "self_fixed", T0 + 2.5 * HOUR, origin="submit")
    _solve(con, "a-prac", "fail", T0)                       # more than 3 hours before its accept: its own event
    _solve(con, "a-prac", "clean", T0 + 4 * HOUR)
    recent = climb.journey(con, "t", T0 + DAY)["recent"]
    assert [(r["slug"], r["grade"]) for r in recent] == [("a-prac", "clean"), ("a-learn", "self_fixed"),
                                                         ("a-prac", "fail")]
    record = climb.block_view(con, "t:A", T0 + DAY)["props"]["t:A/p2"]["solves"]
    assert [(s["slug"], s["grade"]) for s in record] == [("a-learn", "self_fixed")]


def test_a_second_accept_in_the_same_sitting_is_not_a_second_solve(con):
    first = _solve(con, "a-learn", "clean", T0, origin="submit")
    _solve(con, "a-learn", "clean", T0 + 12, origin="submit")            # submitted twice, 12 seconds apart
    _solve(con, "a-learn", "fail", T0 + 40 * MINUTE, origin="submit")    # trying something, then right again
    _solve(con, "a-learn", "clean", T0 + HOUR, origin="submit")
    _solve(con, "a-learn", "clean", T0 + 3 * HOUR + 1, origin="submit")  # more than 3 hours after: a new sitting
    j = climb.journey(con, "t", T0 + DAY)
    assert [(r["attempt_id"], r["ts"]) for r in j["recent"]][1] == (first, T0)
    assert [r["ts"] for r in j["recent"]] == [T0 + 3 * HOUR + 1, T0]
    assert j["counts"] == {"clean": 2, "self_fixed": 0, "hint": 0, "fail": 0}


def test_failures_within_thirty_minutes_count_once(con):
    _solve(con, "a-learn", "fail", T0)
    _solve(con, "a-learn", "fail", T0 + 20 * MINUTE)
    _solve(con, "a-learn", "fail", T0 + 40 * MINUTE)       # takes in the one before it, which took in the first
    _solve(con, "a-learn", "fail", T0 + 2 * HOUR)
    j = climb.journey(con, "t", T0 + DAY)
    assert [r["ts"] for r in j["recent"]] == [T0 + 2 * HOUR, T0 + 40 * MINUTE]
    assert j["counts"] == {"clean": 0, "self_fixed": 0, "hint": 0, "fail": 2}


def test_rows_without_a_grade_read_as_the_import_says_or_as_derived(con):
    _solve(con, "a-learn", "", T0, origin="legacy", verdict="accepted", graded=0,
           detail={"result": "hint", "miss": "idea"})
    _solve(con, "a-prac", "", T0 + MINUTE, origin="legacy", verdict="accepted", graded=0, detail={})
    _solve(con, "a-cold", "", T0 + 2 * MINUTE, origin="run_local", verdict="wrong", graded=0)
    _solve(con, "a-cold", "", T0 + 3 * MINUTE, origin="submit", verdict="accepted", graded=0)
    _solve(con, "b-learn", "", T0 + 4 * MINUTE, origin="submit", verdict="wrong", graded=0)
    _solve(con, "b-learn", "", T0 + 5 * MINUTE, origin="submit", verdict="accepted", graded=0)
    _solve(con, "b-learn2", "", T0 + 6 * MINUTE, origin="submit", verdict="accepted", graded=0, help="hint")
    _solve(con, "c-one", "", T0 + 7 * MINUTE, origin="submit", verdict="accepted", graded=0, help="solution")
    _solve(con, "c-two", "", T0 + 8 * MINUTE, origin="run_local", verdict="accepted", counts=0, graded=0)
    recent = climb.journey(con, "t", T0 + DAY)["recent"]
    assert [(r["slug"], r["grade"], r["miss"], r["graded"]) for r in reversed(recent)] == [
        ("a-learn", "hint", "idea", 1),        # from the imported record
        ("a-prac", "clean", "", 0),            # an import that does not say: derived
        ("a-cold", "clean", "", 0),            # a failed local run before it does not make it self_fixed
        ("b-learn", "self_fixed", "", 0),      # a wrong submission before it does
        ("b-learn2", "hint", "", 0),
        ("c-one", "fail", "", 0),              # accepted after reading the solution
    ]


# ───────────────────────── next steps ─────────────────────────

def test_next_step_toward_solo(con):
    props = _props(con, T0)
    assert props["t:A/p1"]["next"] == {"slug": "a-learn", "why": climb.WHY["first"], "rung": 3, "fresh": True}
    assert props["t:B/p2"]["next"]["slug"] == "b-learn"     # both plain and learn: by position

    _solve(con, "a-learn", "fail", T0)                      # rung 1: fresh first, then tier learn before own block
    assert _prop(con, "A/p1", T0 + 1)["next"] == {"slug": "b-learn", "why": climb.WHY["solo"], "rung": 3,
                                                  "fresh": True}
    _solve(con, "a-learn", "hint", T0 + DAY)               # rung 2: the same choice
    p1 = _prop(con, "A/p1", T0 + DAY + 1)
    assert (p1["rung"], p1["next"]["slug"]) == (2, "b-learn")
    assert _prop(con, "A/p2", T0 + DAY + 1)["next"] == {"slug": "a-learn", "why": climb.WHY["solo"], "rung": 3,
                                                        "fresh": False}


def test_next_step_toward_solo_takes_the_least_recently_attempted_when_nothing_is_fresh(con):
    _solve(con, "b-learn2", "fail", T0 + HOUR)
    _solve(con, "b-learn", "fail", T0)
    assert _prop(con, "B/p2", T0 + DAY)["next"] == {"slug": "b-learn", "why": climb.WHY["solo"], "rung": 3,
                                                    "fresh": False}
    _solve(con, "b-learn", "fail", T0 + 2 * HOUR)
    assert _prop(con, "B/p2", T0 + DAY)["next"]["slug"] == "b-learn2"


def test_next_step_at_solo_is_a_problem_that_carries_over(con):
    _solve(con, "a-learn", "clean", T0)                     # plain: the next one must not be
    p = _prop(con, "A/p1", T0 + 1)
    assert p["next"] == {"slug": "b-learn", "why": climb.WHY["carry"], "rung": 4, "fresh": True}
    assert p["wait_until"] == 0.0


def test_next_step_toward_carrying_prefers_a_problem_that_is_not_plain(con):
    _solve(con, "a-prac", "clean", T0)                      # not plain: any other problem carries; not plain first
    assert _prop(con, "A/p1", T0 + 1)["next"] == {"slug": "b-learn", "why": climb.WHY["carry"], "rung": 4,
                                                  "fresh": True}
    _solve(con, "d-prac", "clean", T0)                      # D/p1's only other problem is plain
    assert _prop(con, "D/p1", T0 + 1)["next"] == {"slug": "d-learn", "why": climb.WHY["carry_plain"], "rung": 4,
                                                  "fresh": True}


def test_next_step_at_solo_with_nothing_to_carry_over_to_waits_for_the_gap(con):
    _solve(con, "a-learn", "clean", T0)
    p = _prop(con, "A/p2", T0 + DAY)
    assert (p["next"], p["wait_until"]) == (None, T0 + 7 * DAY)
    assert _prop(con, "A/p2", T0 + 7 * DAY)["next"] == {"slug": "a-learn", "why": climb.WHY["keep"], "rung": 4,
                                                        "fresh": False}
    _solve(con, "a-learn", "clean", T0 + 3 * DAY)           # practice moves the wait
    p = _prop(con, "A/p2", T0 + 7 * DAY)
    assert (p["next"], p["wait_until"]) == (None, T0 + 10 * DAY)


def test_firm_by_keeping_asks_for_a_problem_that_carries_over(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-learn", "clean", T0 + 7 * DAY)
    p = _prop(con, "A/p1", T0 + 8 * DAY)
    assert (p["rung"], p["kept"], p["carried"]) == (4, True, False)
    assert (p["next"], p["wait_until"]) == ({"slug": "b-learn", "why": climb.WHY["carry"], "rung": 5, "fresh": True},
                                            0.0)


def test_firm_by_carrying_waits_for_the_gap_then_asks_to_keep(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-prac", "clean", T0 + DAY)
    early = _prop(con, "A/p1", T0 + 2 * DAY)
    assert (early["rung"], early["carried"], early["next"], early["wait_until"]) == (4, True, None, T0 + 8 * DAY)
    ready = _prop(con, "A/p1", T0 + 8 * DAY)
    assert ready["next"] == {"slug": "b-learn", "why": climb.WHY["keep"], "rung": 5, "fresh": True}
    assert ready["wait_until"] == 0.0
    for slug in ("a-cold", "b-learn"):                     # nothing fresh left
        _solve(con, slug, "hint", T0 + 2 * DAY)
    _solve(con, "a-learn", "hint", T0 + 3 * DAY)
    assert _prop(con, "A/p1", T0 + 8 * DAY)["next"]["slug"] == "a-learn"   # slipped comes first
    _solve(con, "a-learn", "clean", T0 + 4 * DAY + 4 * HOUR)               # a day after the hint: cleared
    p = _prop(con, "A/p1", T0 + 7 * DAY)
    assert (p["rung"], p["flags"], p["next"], p["wait_until"]) == (4, [], None, T0 + 11 * DAY + 4 * HOUR)
    assert _prop(con, "A/p1", T0 + 12 * DAY)["next"]["slug"] == "a-prac"   # the least recently solved


# ───────────────────────── blocks, milestones, track ─────────────────────────

def test_block_dist_rung_floor_and_the_weakest_propositions_next_step(con):
    _solve(con, "a-learn", "clean", T0)
    view = climb.track_view(con, "t", T0 + DAY)
    a = view["blocks"]["t:A"]
    assert (a["dist"], a["testable"], a["rung"], a["floor"]) == ([1, 0, 0, 2, 0, 0], 3, 3, 0)   # A/p4 not testable
    # A/p3 is the weakest, but its only problem is kept unseen for a checkpoint: it is not offered (and so not named)
    # until it has been tried; the block's step is the next proposition's
    assert view["props"]["t:A/p3"]["next"] is None and view["props"]["t:A/p3"]["n_problems"] == 1
    assert (a["next"]["slug"], a["next"]["prop"], a["next"]["rung"]) == ("b-learn", "t:A/p1", 4)
    assert "a-cold" in roadmap.checkpoint_slugs(con, "t")
    assert view["blocks"]["t:C"] == {"dist": [0] * 6, "testable": 0, "rung": None, "floor": None, "next": {
        "slug": "c-one", "why": climb.WHY["block"], "rung": None, "fresh": True, "prop": None}}
    assert climb.block_view(con, "t:A", T0 + DAY)["climb"] == a


def test_a_blocks_rung_is_the_one_at_least_half_its_propositions_reached(con):
    _solve(con, "b-learn", "clean", T0)                     # A/p1 solo; A/p2 and A/p3 unseen: one of three
    a = climb.track_view(con, "t", T0 + DAY)["blocks"]["t:A"]
    assert (a["dist"], a["rung"], a["floor"]) == ([2, 0, 0, 1, 0, 0], 0, 0)
    _solve(con, "a-cold", "clean", T0 + DAY)                # A/p1 carried (firm); A/p3 solo: two of three
    a = climb.track_view(con, "t", T0 + 2 * DAY)["blocks"]["t:A"]
    assert (a["dist"], a["rung"], a["floor"]) == ([1, 0, 0, 1, 1, 0], 3, 0)


def test_a_slipped_propositions_re_solve_comes_first_in_a_block(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "a-learn", "fail", T0 + DAY)               # A/p1 and A/p2 slip; A/p3 is unseen, a lower rung
    a = climb.track_view(con, "t", T0 + 2 * DAY + HOUR)["blocks"]["t:A"]
    assert a["next"] == {"slug": "a-learn", "why": climb.WHY["slipped"], "rung": 3, "fresh": False, "prop": "t:A/p1"}


def test_a_block_whose_propositions_have_no_next_step_offers_its_first_unsolved_problem(con):
    _solve(con, "b-learn", "clean", T0)                     # both of B's propositions wait for the gap
    b = climb.track_view(con, "t", T0 + DAY)["blocks"]["t:B"]
    assert (b["dist"], b["rung"], b["floor"]) == ([0, 0, 0, 2, 0, 0], 3, 3)
    assert b["next"] == {"slug": "b-learn2", "why": climb.WHY["block"], "rung": None, "fresh": True, "prop": None}
    _solve(con, "b-learn2", "fail", T0 + DAY)               # a fail is not solved; it also slips B/p2
    _solve(con, "c-one", "clean", T0 + DAY)
    _solve(con, "c-two", "hint", T0 + DAY)
    blocks = climb.track_view(con, "t", T0 + 2 * DAY)["blocks"]
    assert blocks["t:B"]["next"]["prop"] == "t:B/p2"
    assert blocks["t:C"]["next"] is None


def test_milestones_and_totals_add_up_the_blocks(con):
    _solve(con, "a-learn", "clean", T0)
    _solve(con, "b-learn", "hint", T0)
    view = climb.track_view(con, "t", T0 + DAY)
    assert view["milestones"] == {"m1": {"dist": [1, 0, 0, 2, 0, 0], "testable": 3},
                                  "m2": {"dist": [1, 0, 2, 0, 0, 0], "testable": 3}}
    assert view["totals"] == {"dist": [2, 0, 2, 2, 0, 0], "testable": 6}
    assert view["rungs"] == [dict(r) for r in climb.RUNGS]
    assert [r["key"] for r in view["rungs"]] == ["unseen", "met", "guided", "solo", "firm", "mastered"]
    assert [f["id"] for f in view["flags"]] == ["slipped", "due", "climb"]
    assert set(view) == {"track", "rungs", "flags", "props", "blocks", "milestones", "totals"}
    assert list(view["props"]) == [f"t:A/p{k}" for k in (1, 2, 3, 4)] + ["t:D/p1", "t:B/p1", "t:B/p2"]
    assert set(view["blocks"]) == {"t:A", "t:B", "t:C", "t:D"}


def test_the_views_only_read_and_refuse_what_they_do_not_know(con):
    _solve(con, "a-learn", "fail", T0)
    before = con.total_changes
    climb.track_view(con, "t", NOW)
    climb.block_view(con, "t:B", NOW)
    climb.journey(con, "t", NOW)
    assert con.total_changes == before
    with pytest.raises(engine.NotFound):
        climb.track_view(con, "nope", NOW)
    with pytest.raises(engine.NotFound):
        climb.journey(con, "nope", NOW)
    with pytest.raises(engine.NotFound):
        climb.block_view(con, "t:Z", NOW)


# ───────────────────────── block_view ─────────────────────────

def test_block_view_lists_each_propositions_ladder_and_solves(con):
    _solve(con, "b-learn", "fail", T0, miss="idea")
    _solve(con, "b-learn", "self_fixed", T0 + DAY, miss="boundary")
    for k in range(12):
        _solve(con, "b-learn2", "clean", T0 + (2 + k) * DAY)
    view = climb.block_view(con, "t:B", T0 + 20 * DAY)
    assert set(view) == {"climb", "props"} and set(view["props"]) == {"t:B/p1", "t:B/p2"}
    p1 = view["props"]["t:B/p1"]
    assert set(p1) == PROP_FIELDS | {"ladder", "solves"}
    assert p1["solves"] == [
        {"slug": "b-learn", "num": 103, "title": "B-LEARN", "ts": T0 + DAY, "grade": "self_fixed", "miss": "boundary",
         "home": "B", "tier": "learn", "role": "primary"},
        {"slug": "b-learn", "num": 103, "title": "B-LEARN", "ts": T0, "grade": "fail", "miss": "idea", "home": "B",
         "tier": "learn", "role": "primary"}]
    p2 = view["props"]["t:B/p2"]["solves"]
    assert len(p2) == climb.SOLVES_SHOWN and p2[0]["ts"] == T0 + 13 * DAY and p2[-1]["ts"] == T0 + 2 * DAY

    a = climb.block_view(con, "t:A", T0 + 20 * DAY)["props"]
    assert [(s["slug"], s["home"], s["role"]) for s in a["t:A/p1"]["solves"]] == [
        ("b-learn", "B", "requires"), ("b-learn", "B", "requires")]
    assert a["t:A/p4"]["ladder"][0] | {"test": ""} == {"rung": 1, "key": "met", "name": "Met", "test": "",
                                                       "reached": False, "by": None}
    assert a["t:A/p4"]["ladder"][3]["how"] is None and a["t:A/p4"]["solves"] == []


# ───────────────────────── the journey ─────────────────────────

def test_journey_counts_weeks_and_recent(con):
    _solve(con, "a-learn", "clean", NOW - 2 * HOUR)
    _solve(con, "a-prac", "hint", NOW - 7 * DAY)
    _solve(con, "a-cold", "fail", NOW - 3 * 7 * DAY, miss="code")
    _solve(con, "b-learn", "self_fixed", NOW - 20 * 7 * DAY)   # before the 12 weeks: counted, not in a week
    j = climb.journey(con, "t", NOW)
    assert set(j) == {"track", "flags", "counts", "weeks", "recent", "again", "climb"}
    assert j["counts"] == {"clean": 1, "self_fixed": 1, "hint": 1, "fail": 1}
    weeks = j["weeks"]
    assert len(weeks) == climb.WEEKS and weeks[-1]["week"] == "2026-W48" and weeks[0]["week"] == "2026-W37"
    assert all(set(w) == {"week", "start", "clean", "self_fixed", "hint", "fail"} for w in weeks)
    assert all(abs(b["start"] - a["start"] - 7 * DAY) <= HOUR for a, b in itertools.pairwise(weeks))
    assert weeks[-1]["start"] <= NOW - 2 * DAY < weeks[-1]["start"] + 7 * DAY      # Monday of NOW's week
    assert [(w["clean"], w["hint"], w["fail"]) for w in weeks[-4:]] == [(0, 0, 1), (0, 0, 0), (0, 1, 0), (1, 0, 0)]
    assert sum(w[g] for w in weeks for g in grades.GRADES) == 3
    assert j["recent"][0] == {"attempt_id": j["recent"][0]["attempt_id"], "slug": "a-learn", "num": 100,
                              "title": "A-LEARN", "diff": "E", "ts": NOW - 2 * HOUR, "grade": "clean", "miss": "",
                              "graded": 1, "block": "A", "minutes": 5}
    assert [r["slug"] for r in j["recent"]] == ["a-learn", "a-prac", "a-cold", "b-learn"]
    assert j["climb"]["totals"]["testable"] == 6
    assert j["climb"]["milestones"] == [{"id": "m1", "name": "Base", "dist": [0, 1, 0, 1, 1, 0], "testable": 3},
                                        {"id": "m2", "name": "Built on it", "dist": [1, 0, 0, 2, 0, 0],
                                         "testable": 3}]


def test_journey_recent_keeps_the_newest_forty(con):
    for k in range(45):
        _solve(con, "c-one", "clean", T0 + k * 4 * HOUR)
    recent = climb.journey(con, "t", NOW)["recent"]
    assert len(recent) == climb.RECENT
    assert (recent[0]["ts"], recent[-1]["ts"]) == (T0 + 44 * 4 * HOUR, T0 + 5 * 4 * HOUR)


def test_journey_again_puts_slipped_first_then_due_then_the_climb_one_row_per_problem(con):
    _solve(con, "b-learn", "clean", NOW - 60 * DAY)         # B/p1 and B/p2 solo, long due
    _solve(con, "a-learn", "clean", NOW - 10 * DAY)         # A/p1 mastered (kept and carried); A/p2 solo
    _solve(con, "a-learn", "hint", NOW - 3 * DAY)          # A/p1 and A/p2 slip on a-learn
    _solve(con, "a-cold", "fail", NOW - 2 * DAY)           # A/p3 met; A/p1 slips again, on a-cold
    again = climb.journey(con, "t", NOW)["again"]
    assert all(set(a) == {"slug", "num", "title", "diff", "block", "prop", "label", "why", "flag", "since_days"}
               for a in again)
    assert [(a["flag"], a["slug"], a["prop"], a["since_days"], a["why"]) for a in again] == [
        ("slipped", "a-cold", "t:A/p1", 2, climb.WHY["slipped"]),      # the latest slip first
        ("slipped", "a-learn", "t:A/p2", 3, climb.WHY["slipped"]),
        ("due", "b-learn", "t:B/p1", 60, climb.WHY["keep"]),          # due: days since the last solve on your own
        ("due", "b-learn2", "t:B/p2", 60, climb.WHY["keep"]),         # its least recently solved problem
    ]                                                       # A/p3 (met) wants a-cold too: one row per problem
    assert again[0] == {"slug": "a-cold", "num": 102, "title": "A-COLD", "diff": "E", "block": "A", "prop": "t:A/p1",
                        "label": "p1", "why": climb.WHY["slipped"], "flag": "slipped", "since_days": 2}


def test_journey_again_lists_started_propositions_by_rung_and_leaves_unseen_ones_out(con):
    _solve(con, "a-cold", "fail", NOW - 5 * DAY)            # A/p1 and A/p3 met
    _solve(con, "b-learn", "hint", NOW - DAY)               # B/p1, B/p2 guided; A/p1 guided
    again = climb.journey(con, "t", NOW)["again"]
    assert [(a["flag"], a["prop"], a["slug"], a["since_days"], a["why"]) for a in again] == [
        ("climb", "t:A/p3", "a-cold", 5, climb.WHY["solo"]),       # rung 1 first
        ("climb", "t:A/p1", "a-learn", 1, climb.WHY["solo"]),      # then rung 2, in map order
        ("climb", "t:B/p1", "b-learn", 1, climb.WHY["solo"]),
        ("climb", "t:B/p2", "b-learn2", 1, climb.WHY["solo"]),
    ]                                                       # A/p2 and D/p1 are unseen: left to the roadmap


def test_journey_again_caps_each_kind_so_none_crowds_out_the_others(con, monkeypatch):
    _solve(con, "b-learn", "clean", NOW - 60 * DAY)         # B/p1, B/p2 due
    _solve(con, "a-learn", "clean", NOW - 30 * DAY)
    _solve(con, "a-cold", "clean", NOW - 30 * DAY + 4 * HOUR)
    _solve(con, "a-learn", "hint", NOW - 5 * DAY)          # A/p2 slips on a-learn
    _solve(con, "a-cold", "fail", NOW - 4 * DAY)           # A/p1 and A/p3 slip on a-cold
    _solve(con, "d-learn", "hint", NOW - DAY)              # D/p1 guided: a climb step
    flags = [a["flag"] for a in climb.journey(con, "t", NOW)["again"]]
    assert flags == ["slipped", "slipped", "due", "due", "climb"]
    monkeypatch.setattr(climb, "AGAIN_SLIPPED", 1)
    monkeypatch.setattr(climb, "AGAIN_DUE", 1)
    monkeypatch.setattr(climb, "AGAIN", 3)
    again = climb.journey(con, "t", NOW)["again"]
    assert [(a["flag"], a["prop"], a["slug"]) for a in again] == [
        ("slipped", "t:A/p1", "a-cold"), ("due", "t:B/p1", "b-learn"), ("climb", "t:D/p1", "d-prac")]


# ───────────────────────── routes ─────────────────────────

@pytest.fixture
def client(con, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "t.db")
    return TestClient(Starlette(routes=climb_api.routes))


def test_get_climb_and_journey(con, client):
    _solve(con, "a-learn", "clean", NOW - DAY)
    climb_body = client.get("/api/climb", params={"track": "t"})
    assert climb_body.status_code == 200
    body = climb_body.json()
    assert set(body) == {"track", "rungs", "flags", "props", "blocks", "milestones", "totals"}
    assert body["track"] == "t" and body["props"]["t:A/p2"]["rung"] == 3
    journey_body = client.get("/api/journey", params={"track": "t"})
    assert journey_body.status_code == 200
    assert journey_body.json()["counts"]["clean"] == 1 and journey_body.json()["track"] == "t"


def test_climb_routes_answer_errors(con, client):
    for path in ("/api/climb", "/api/journey"):
        missing = client.get(path)
        assert missing.status_code == 400 and set(missing.json()) == {"error"} and missing.json()["error"]
        unknown = client.get(path, params={"track": "nope"})
        assert unknown.status_code == 404 and unknown.json() == {"error": "No such track: nope"}
