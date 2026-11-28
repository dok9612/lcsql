"""How a solve went: the grades, what each one proves, and how a grade is derived when the learner has not said.

One sitting on one problem ends in one grade:

  clean       solved from scratch, accepted the first time it was submitted, no help
  self_fixed  solved from scratch and without help, but a wrong submission came first and you found and fixed the
              mistake yourself
  hint        accepted after reading a hint: the app's cue or trap, a proposition, LeetCode's own hints, a nudge
              from the AI
  fail        not solved on your own: wrong at the end, given up, or written again from a solution

The words are the ones the owner's earlier app recorded (lc.db attempts.result), so the imported history and new
attempts are graded alike. `clean` and `self_fixed` are independent solves; `hint` is assisted; `fail` proves nothing.
A grade that is not clean can say what was missing (`miss`): the idea, the code, a boundary case, a misread
statement, or time.

The learner can set the grade and the miss of an attempt at any time (attempt.grade, attempt.miss, attempt.graded =
1). Until then the grade is derived by `derive`. This module is pure: no database, no clock.
"""
from __future__ import annotations

GRADES = ("clean", "self_fixed", "hint", "fail")
MISSES = ("idea", "code", "boundary", "misread", "time")
HELP = ("", "hint", "solution")                 # help used before an attempt; '' = none recorded
INDEPENDENT = ("clean", "self_fixed")           # solved without help
SOLVED = INDEPENDENT + ("hint",)                # solved, with or without a hint: a pass; `fail` is a failure

# The share of a pass's signal that a grade earns for the blocks of the problem (engine.PRIMARY_PASS and the
# rest are multiplied by it). A `fail` earns nothing: it is recorded as a failure, whatever the last verdict was.
CREDIT = {"clean": 1.0, "self_fixed": 0.8, "hint": 0.4, "fail": 0.0}

SITTING_S = 3 * 3600      # attempts on one problem this close together are one sitting

LABEL = {"clean": "Clean", "self_fixed": "Self-fixed", "hint": "With a hint", "fail": "Not solved"}
EXPLAIN = {
    "clean": "From scratch, right the first time, no help.",
    "self_fixed": "From scratch and without help; a wrong submission first, which you found and fixed yourself.",
    "hint": "Right after reading a hint.",
    "fail": "Not solved on your own: wrong at the end, given up, or written again from a solution.",
}
MISS_LABEL = {"idea": "The idea", "code": "The code", "boundary": "A boundary case", "misread": "Misread it",
              "time": "Too slow"}
MISS_EXPLAIN = {
    "idea": "You did not see which idea the problem calls for.",
    "code": "You had the idea and could not turn it into correct code.",
    "boundary": "The main case was right; an edge case, a NULL, a tie or an off-by-one was not.",
    "misread": "You solved a different problem from the one stated.",
    "time": "You got there, but not within the time the problem should take.",
}


def derive(verdict: str, help: str = "", wrong_before: int = 0) -> str:
    """The grade of an attempt the learner has not graded. `verdict` is the attempt's; `help` is what was used
    before it ('' | 'hint' | 'solution'); `wrong_before` is how many counted wrong SUBMISSIONS (not local runs) on
    the same problem came after its previous accepted attempt and within SITTING_S before this one."""
    if verdict != "accepted" or help == "solution":
        return "fail"
    if help == "hint":
        return "hint"
    return "self_fixed" if wrong_before > 0 else "clean"


def from_legacy(detail: dict) -> tuple[str, str]:
    """(grade, miss) of an attempt imported from the lc app, from its `detail` ({"result", "miss", ...}); ('', '')
    when the record does not say."""
    grade = str(detail.get("result") or "")
    miss = str(detail.get("miss") or "")
    return (grade if grade in GRADES else "", miss if miss in MISSES else "")


def independent(grade: str) -> bool:
    return grade in INDEPENDENT


def credit(grade: str) -> float:
    """The share of a pass's signal the grade earns; an unknown grade earns a full pass (an old, ungraded accept)."""
    return CREDIT.get(grade, 1.0)


def check(grade: str, miss: str = "", *, optional: bool = False) -> None:
    """Raise ValueError, with a sentence the learner can read, unless `grade` is one of GRADES ('' too when
    `optional`: not graded) and `miss` is '' or one of MISSES that the grade can carry (a clean solve carries none)."""
    if grade not in GRADES and not (optional and grade == ""):
        raise ValueError(f"Unknown grade {grade!r}; expected one of {', '.join(GRADES)}.")
    if miss and miss not in MISSES:
        raise ValueError(f"Unknown miss {miss!r}; expected one of {', '.join(MISSES)}, or nothing.")
    if miss and grade == "clean":
        raise ValueError("A clean solve has nothing missing: leave the miss empty.")


def catalog() -> dict:
    """The words, in order, for GET /api/grades: {"grades": [{"id", "label", "explain", "credit"}],
    "misses": [{"id", "label", "explain"}]}."""
    return {"grades": [{"id": g, "label": LABEL[g], "explain": EXPLAIN[g], "credit": CREDIT[g]} for g in GRADES],
            "misses": [{"id": m, "label": MISS_LABEL[m], "explain": MISS_EXPLAIN[m]} for m in MISSES]}
