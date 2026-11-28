"""Judge a solution: run it on a problem's cases (here, or on LeetCode with the user's login) or submit it.

A SQL problem is written in PostgreSQL or in a dialect LeetCode offers for it (CONTRACT section 9, files.local_langs):
PostgreSQL code runs here on the app's own PostgreSQL (pgrun), MySQL code on the SQLite translation (sqlrun), and
LeetCode gets the dialect as `lang`. The dialect is the one asked for, else the workspace file's, else the problem's
default. Run on LeetCode and Submit refuse a dialect LeetCode has no judge for on the problem (files.langs: PostgreSQL
on a problem it offers in MySQL only), before anything is written or sent.

run() and submit() save the code to the workspace file, turn the result into the payloads of CONTRACT section 4,
derive the failure's symptoms (section 6), and record the attempt through engine.record_attempt, whose result
(attempt_id, trace_id, mastery) is merged into the response. A verdict of 'unknown' (nothing could be judged) is
returned without recording an attempt. Nothing here commits; record_attempt does. log() records a sitting the
learner reports by hand (the workspace's grade control and "Log it myself").

Grades (blocks/grades.py, docs/CONTRACT.md): every attempt is recorded with the help used before it (`help`: '' |
hint | solution; the request's, else the workspace file's header) and, for a manual log, the learner's grade and
miss; record_attempt gets them as keyword arguments when it takes them (`_engine_args`), and `detail` keeps help in
any case. The response carries the recorded attempt's stored `grade`, `miss`, `graded`, `counts` and the help that
is now in force: an accepted attempt that counts ends the sitting, so the file's help line is cleared. After such an
accepted attempt the response also names one `next` problem (next_problem).
"""
from __future__ import annotations

import inspect
import json
import re
import sqlite3

from bs4 import BeautifulSoup

from . import engine, files, grades, leetcode, pgrun, pyrun, roadmap, sqlrun
from .db import jdump, jload, one, rows

ONLY_ON_LEETCODE = "This kind of problem only runs on LeetCode."
SEVERAL_ANSWERS = "This problem accepts several answers, so a different one cannot be checked here; run it on LeetCode."
DETAIL_BUDGET = 4000    # characters of JSON kept in attempt.detail
MAX_BANK = 50           # bank cases added to a local Python run
LANG_NAMES = {"postgresql": "PostgreSQL", "mysql": "MySQL", "python3": "Python"}

VERDICTS = {"Accepted": "accepted", "Wrong Answer": "wrong", "Time Limit Exceeded": "tle",
            "Memory Limit Exceeded": "mle", "Runtime Error": "error", "Compile Error": "error",
            "Output Limit Exceeded": "error"}
_STORED = object()      # _case(): show the expected output the database holds
_INVISIBLE = re.compile("[​‌‍⁠﻿]")     # zero-width characters LeetCode's statements carry
_SEVERAL_ANSWERS = re.compile(
    r"\b(?:return\s+any|any\s+of\s+them|any\s+valid|multiple\s+(?:valid\s+)?(?:answers|solutions))\b", re.I)


class JudgeError(Exception):
    """A request that cannot be judged; `status` is the HTTP status the API answers with."""

    def __init__(self, message: str, status: int = 400):
        super().__init__(message)
        self.status = status


def get_problem(con: sqlite3.Connection, slug: str) -> dict:
    """The problem row; JudgeError(404) when the database has none."""
    problem = one(con, "SELECT * FROM problem WHERE slug = ?", (slug,))
    if problem is None:
        raise JudgeError(f"No problem '{slug}' in the database.", 404)
    return problem


# ───────────────────────── the statement's examples ─────────────────────────

def _statement_text(content: str) -> str:
    """The statement as plain text, one block per line, without what follows the examples."""
    soup = BeautifulSoup(content or "", "html.parser")
    for br in soup.find_all("br"):
        br.replace_with("\n")
    for block in soup.find_all(["p", "div", "pre", "li"]):
        block.insert_after("\n")
    text = _INVISIBLE.sub("", soup.get_text().replace("\xa0", " ").replace("\r", ""))
    cut = re.search(r"\n\s*(?:Constraints|Follow[\s-]*up)\b", text)
    return text[:cut.start()] if cut else text


def _statement_examples(content: str) -> list[tuple[str | None, str | None]]:
    """(the text after Input, the text after Output) of each example in the statement; None where it has none."""
    parts = re.split(r"\bExample\s*\d*\s*:", _statement_text(content))
    out = []
    for part in parts[1:] if len(parts) > 1 else parts:
        at_in, at_out = re.search(r"\bInput\b\s*:?", part), re.search(r"\bOutput\b\s*:?", part)
        if not at_out:
            out.append((None, None))
            continue
        rest = part[at_out.end():]
        stop = re.search(r"\n\s*(?:Explan\w*|Input|Note)\b|Explan\w*\s*:", rest)
        given = part[at_in.end():at_out.start()] if at_in and at_in.end() <= at_out.start() else None
        out.append((given, rest[:stop.start()] if stop else rest))
    return out


def _split_arguments(text: str) -> list[str]:
    """LeetCode's display form of an input ("nums = [3,2,4], target = 6") as one value per argument."""
    out, depth, cur, quote = [], 0, "", None
    for ch in " ".join(text.split()):
        if quote:
            quote = None if ch == quote and not cur.endswith("\\") else quote
        elif ch in "\"'":
            quote = ch
        elif ch in "[{(":
            depth += 1
        elif ch in "]})":
            depth -= 1
        elif ch == "," and depth == 0:
            out.append(cur)
            cur = ""
            continue
        cur += ch
    values = []
    for item in out + [cur]:
        m = re.match(r"^\s*[A-Za-z_]\w*\s*=(?!=)\s*(.*)$", item, re.S)
        values.append(_compact(m.group(1) if m else item))
    return [v for v in values if v]


def _compact(value: str) -> str:
    """One value written the same way whatever its spacing ("[2, 7]" and "[2,7]" match)."""
    try:
        return json.dumps(json.loads(value), separators=(",", ":"), ensure_ascii=False)
    except ValueError:
        return value.strip()


def _printed_answer(text: str) -> str:
    """The value after Output: its lines up to the first blank one, joined."""
    lines = []
    for line in text.strip().split("\n"):
        if not line.strip():
            break
        lines.append(line.strip())
    return "".join(lines)


def _shows(statement_input: str, case_input: str) -> bool:
    """Is this stored SQL input the one the example prints? (Most of its cells appear in the statement's tables.)"""
    data = jload(case_input, {})
    cells = [str(v) for table in (data.get("rows") or {}).values() for row in table for v in row if v not in (None, "")]
    printed = " ".join(statement_input.split())
    return sum(cell in printed for cell in cells) >= 0.8 * len(cells)


def _statement_expected(problem: dict, inputs: list[str]) -> list[str]:
    """The expected output of each example input, as stored in testcase.expected; '' where the statement gives none
    that belongs to that input (the stored examples are not always the statement's). SQL: the example at the same
    position, when it prints this input. DSA: the example with the same Input; by position only where the
    statement's Input cannot be read."""
    found = _statement_examples(problem["content"])
    same_count = len(found) == len(inputs)
    if problem["track"] == "sql":
        tables = [sqlrun.parse_table(shown) if shown else None for _, shown in found]
        return [jdump(tables[k]) if same_count and tables[k] and (found[k][0] is None or _shows(found[k][0], text))
                else "" for k, text in enumerate(inputs)]
    answers = [_printed_answer(shown) if shown else "" for _, shown in found]
    example_of = {_spaces("\n".join(_split_arguments(given))): k for k, (given, _) in enumerate(found) if given}
    out = []
    for k, text in enumerate(inputs):
        key = _spaces("\n".join(_compact(line) for line in text.split("\n")))
        if key in example_of:
            out.append(answers[example_of[key]])
        else:
            out.append(answers[k] if same_count and found[k][0] is None else "")
    return out


def _spaces(text: str) -> str:
    """Runs of blanks as one blank: the statement's HTML does not keep them."""
    return re.sub(r"[ \t]+", " ", text)


def fill_expected(con: sqlite3.Connection, problem: dict) -> None:
    """On first use: store each example's expected output, parsed from the statement, into testcase.expected, and
    for SQL whether the statement fixes the row order into problem.ordered (also updated in `problem`)."""
    cases = rows(con, "SELECT id, input, expected FROM testcase WHERE slug = ? AND kind = 'example' ORDER BY pos, id",
                 (problem["slug"],))
    if not cases or all(c["expected"] for c in cases):
        return
    for case, expected in zip(cases, _statement_expected(problem, [c["input"] for c in cases])):
        if expected and not case["expected"]:
            con.execute("UPDATE testcase SET expected = ? WHERE id = ?", (expected, case["id"]))
    ordered = int(problem["track"] == "sql" and sqlrun.is_ordered(problem["content"]))
    if ordered != problem["ordered"]:
        problem["ordered"] = ordered
        con.execute("UPDATE problem SET ordered = ? WHERE slug = ?", (ordered, problem["slug"]))


def _decode(track: str, input_text: str, expected_text: str) -> tuple:
    """A stored case as the API shows it. SQL: (tables, table or None). DSA: (argument strings, string or None)."""
    if track == "sql":
        return jload(input_text, input_text), jload(expected_text, None)
    return input_text.split("\n"), expected_text or None


def examples(con: sqlite3.Connection, problem: dict) -> list[dict]:
    """The problem's examples for /api/problem: [{"id", "input", "expected"}]."""
    fill_expected(con, problem)
    out = []
    for c in rows(con, "SELECT id, input, expected FROM testcase WHERE slug = ? AND kind = 'example' ORDER BY pos, id",
                  (problem["slug"],)):
        given, expected = _decode(problem["track"], c["input"], c["expected"])
        out.append({"id": c["id"], "input": given, "expected": expected})
    return out


def _cases(con: sqlite3.Connection, problem: dict, local: bool) -> list[dict]:
    """The stored cases a run uses: the examples; locally also the cases LeetCode showed on a failed submit and,
    for Python, up to MAX_BANK bank cases that have an expected output."""
    kinds = [("example", 1000)]
    if local:
        kinds += [("failed", 20)] + ([("bank", MAX_BANK)] if problem["track"] == "dsa" else [])
    out = []
    for kind, limit in kinds:
        need = " AND expected != ''" if kind == "bank" else ""
        out += rows(con, f"SELECT id, kind, input, expected FROM testcase WHERE slug = ? AND kind = ?{need}"
                         " ORDER BY pos, id LIMIT ?", (problem["slug"], kind, limit))
    return out


# ───────────────────────── running ─────────────────────────

def _case(problem: dict, stored: dict, passed: bool | None, got=None, error: str = "", expected=_STORED) -> dict:
    """One entry of the response's `cases`; `expected` defaults to the stored expected output."""
    given, known = _decode(problem["track"], stored["input"], stored["expected"])
    return {"id": stored["id"], "pass": passed, "input": given, "got": got,
            "expected": known if expected is _STORED else expected, "error": error}


def _word(stored: list[dict]) -> str:
    return "example" if all(s["kind"] == "example" for s in stored) else "case"


def _unique(tags: list[str]) -> list[str]:
    return list(dict.fromkeys(tags))


def _minimal(input_text: str) -> bool:
    """Is this DSA input an edge case: some argument is an empty or one-element list or string?"""
    values = [pyrun.parse_value(line) for line in input_text.split("\n")]
    return any(isinstance(v, (list, str)) and len(v) <= 1 for v in values)


_ERROR_TAGS = (("recursion_depth", r"\bRecursionError\b|maximum recursion depth"),
               ("index_error", r"\bIndexError\b"),
               ("key_error", r"\bKeyError\b"))


def _dsa_error_tag(message: str) -> str:
    """The symptom of a Python error: syntax_error, recursion_depth, index_error, key_error, else runtime_error."""
    if re.match(r"\s*(SyntaxError|IndentationError|TabError)\b", message):
        return "syntax_error"
    return next((tag for tag, pattern in _ERROR_TAGS if re.search(pattern, message)), "runtime_error")


def _fails_only_large(stored: list[dict], cases: list[dict]) -> bool:
    """Did every failing case have a longer input than every passing one (the small cases pass, the large fail)?"""
    passed = [len(s["input"]) for s, c in zip(stored, cases) if c["pass"] is True]
    failed = [len(s["input"]) for s, c in zip(stored, cases) if c["pass"] is False]
    return bool(passed and failed) and min(failed) > max(passed)


def _summary(cases: list[dict], word: str) -> str:
    failed = sum(c["pass"] is False for c in cases)
    unchecked = sum(c["pass"] is None for c in cases)
    count = f"{failed if failed else len(cases) - unchecked} of {len(cases)} {word}{'' if len(cases) == 1 else 's'}"
    return f"{count} {'failed' if failed else 'passed'}" + (
        f", {unchecked} not checked (no expected output)" if unchecked else "")


def _outcome(cases: list[dict], tags: list[str], word: str, unknown: str = "") -> dict:
    """The verdict of a run from its per-case results and failure tags. `word` names a case in the message."""
    errors = [c["error"] for c in cases if c["pass"] is False and c["error"]]
    if "time_limit" in tags:
        verdict, message = "tle", errors[0] if errors else "Time Limit Exceeded"
    elif errors:
        verdict, message = "error", errors[0]
    elif any(c["pass"] is False for c in cases):
        verdict, message = "wrong", _summary(cases, word)
    elif unknown or not any(c["pass"] for c in cases):
        verdict = "unknown"
        message = unknown or "The statement gives no expected output for these examples; run it on LeetCode."
    else:
        verdict, message = "accepted", _summary(cases, word)
    return {"verdict": verdict, "cases": cases, "symptoms": _unique(tags) if verdict != "unknown" else [],
            "message": message}


def language(problem: dict, lang: str | None = None, on_leetcode: bool = False) -> str:
    """The language a request is in: `lang` when given (JudgeError when the problem cannot be written in it here,
    files.local_langs), else the workspace file's, else the problem's default. With `on_leetcode` (Run on LeetCode,
    Submit) also JudgeError when LeetCode does not accept that language for the problem (files.langs)."""
    usable = files.local_langs(problem)
    if lang and lang not in usable:
        raise JudgeError(f"This problem cannot be written in '{lang}' here; it is written in {' or '.join(usable)}.")
    lang = lang or files.lang_of(problem)
    accepted = files.langs(problem)
    if on_leetcode and lang not in accepted:
        name, others = LANG_NAMES.get(lang, lang), " or ".join(LANG_NAMES.get(each, each) for each in accepted)
        raise JudgeError(f"LeetCode has no {name} judge for this problem, so {name} code runs here only; switch to "
                         f"{others} to run it on LeetCode or submit it.")
    return lang


def help_of(problem: dict, help: str | None = None) -> str:
    """The help a request reports: `help` when given (JudgeError when it is not one of grades.HELP), else what the
    workspace file's header records for the sitting."""
    if help is None:
        return files.read_help(problem)
    if help not in grades.HELP:
        raise JudgeError(f"'help' must be one of {', '.join(h for h in grades.HELP if h)}, or empty.")
    return help


def save(con: sqlite3.Connection, slug: str, code: str, lang: str | None = None, help: str | None = None) -> dict:
    """Write `code` to the workspace file; the /api/code payload {"ok", "path", "lang", "code", "help"}. Switching
    the dialect of a problem whose code is still the untouched starting snippet swaps in the other dialect's
    snippet; code the learner has written is kept and only the dialect is recorded. `code` in the reply is the
    solution the editor should now show: the code as sent, or the snippet that replaced it. `help`, when given, is
    recorded in the file's header for the sitting (a hint was opened); `help` in the reply is what the file holds."""
    problem = get_problem(con, slug)
    before, lang = files.lang_of(problem), language(problem, lang)
    help = help_of(problem, help) if help is not None else None
    untouched = {files.snippet(problem, each).strip() for each in files.local_langs(problem)} | {""}
    if lang != before and code.strip() in untouched:
        code = files.snippet(problem, lang)
    path = files.write_code(problem, code, lang)
    if help is not None:
        files.write_help(problem, help)
    return {"ok": True, "path": files.relative(path), "lang": lang, "code": code, "help": files.read_help(problem)}


def _function_result(got: dict, expected: dict | None) -> dict:
    """The result of a function problem as LeetCode shows it. Its PostgreSQL judge calls the learner's function and
    prints the result under the header of the MySQL version (`getNthHighestSalary(2)`), whatever the function or
    its column is called, so a result pgrun got by calling a function takes the expected header when it has as
    many columns."""
    called = got.pop("called", None)
    if called and expected and len(got["headers"]) == len(expected.get("headers") or []):
        got["headers"] = list(expected["headers"])
    return got


def _comparison(lang: str):
    """The module whose results_match / symptoms judge a result in this SQL dialect."""
    return pgrun if lang == "postgresql" else sqlrun


def _run_sql(problem: dict, code: str, stored: list[dict], lang: str = "mysql") -> dict:
    cases, tags = [], []
    postgres = lang == "postgresql"
    compare = _comparison(lang)
    types = pgrun.column_types(jload(problem["meta"], {})) if postgres else {}
    for s in stored:
        got = pgrun.run(code, s["input"], types) if postgres else sqlrun.run(code, s["input"])
        expected = jload(s["expected"], None)
        if postgres and "error" not in got:
            got = _function_result(got, expected)
        if got.get("symptom") == "unsupported":
            return {"verdict": "unknown", "cases": [], "symptoms": [], "message": got["error"]}
        if "error" in got:
            cases.append(_case(problem, s, False, error=got["error"]))
            tags.append(got["symptom"])
        elif expected is None:
            cases.append(_case(problem, s, None, got))
        else:
            ok = compare.results_match(got, expected, bool(problem["ordered"]))
            cases.append(_case(problem, s, ok, got))
            tags += [] if ok else compare.symptoms(got, expected, bool(problem["ordered"]))
    return _outcome(cases, tags, _word(stored))


def _any_order(problem: dict) -> bool:
    text = re.sub(r"<[^>]+>", "", problem["content"] or "")
    return bool(re.search(r"\bany\s+order\b", text, re.I)) or problem["slug"] in pyrun.UNORDERED


def _several_answers(problem: dict) -> bool:
    text = re.sub(r"<[^>]+>", "", problem["content"] or "")
    return problem["slug"] in pyrun.MANY_ANSWERS or bool(_SEVERAL_ANSWERS.search(text))


def _answers_match(problem: dict, got: str, expected: str) -> bool:
    return pyrun.outputs_match(got, expected, _any_order(problem), problem["slug"] in pyrun.DEEP_UNORDERED)


def _run_python(problem: dict, code: str, stored: list[dict]) -> dict:
    spec, _ = pyrun.plan(problem["slug"], jload(problem["meta"], {}))
    if spec is None:
        return {"verdict": "unknown", "cases": [], "symptoms": [], "message": ONLY_ON_LEETCODE}
    results = pyrun.run(pyrun.with_alias(code, spec["method"]), spec, [s["input"] for s in stored])
    cases, tags, unknown = [], [], ""
    for s, r in zip(stored, results):
        if "error" in r:
            cases.append(_case(problem, s, False, error=r["error"]))
            tags.append(_dsa_error_tag(r["error"]))
        elif r.get("tle"):
            limit = f"Time Limit Exceeded: still running after {pyrun.CASE_LIMIT:g} s."
            cases.append(_case(problem, s, False, error=limit))
            tags.append("time_limit")
        elif r.get("skipped"):
            cases.append(_case(problem, s, None, error="Not run: an earlier case did not finish."))
        elif not s["expected"]:
            cases.append(_case(problem, s, None, r["out"]))
        elif _answers_match(problem, r["out"], s["expected"]):
            cases.append(_case(problem, s, True, r["out"]))
        elif _several_answers(problem):
            cases.append(_case(problem, s, None, r["out"]))
            unknown = SEVERAL_ANSWERS
        else:
            cases.append(_case(problem, s, False, r["out"]))
            tags.append("wrong_answer")
        if cases[-1]["pass"] is False and _minimal(s["input"]):
            tags.append("edge_empty")
    if _fails_only_large(stored, cases):
        tags.append("wrong_on_large")
    return _outcome(cases, tags, _word(stored), unknown)


def _table(value) -> dict | None:
    """A SQL result as LeetCode sends it (a JSON table, as text or already parsed); None when it is not one."""
    table = jload(value, None) if isinstance(value, str) else value
    return table if isinstance(table, dict) and "headers" in table and "values" in table else None


def _lc_error(payload: dict) -> str:
    """The compile or runtime error text of a LeetCode result ('' when it has none)."""
    return (payload.get("full_compile_error") or payload.get("compile_error")
            or payload.get("full_runtime_error") or payload.get("runtime_error") or "")


def _lc_failure_tags(problem: dict, verdict: str, error: str) -> list[str]:
    """Symptoms of a LeetCode result that is not a plain wrong answer."""
    if verdict == "tle":
        return ["time_limit"]
    if verdict == "mle":
        return ["memory_limit"] if problem["track"] == "dsa" else ["runtime_error"]
    if verdict == "error":
        return [sqlrun.error_symptom(error) if problem["track"] == "sql" else _dsa_error_tag(error)]
    return []


def _to_send(problem: dict, code: str) -> str:
    """The code as LeetCode gets it: Python with lc's `solve` stub name bound to the method LeetCode calls."""
    if problem["track"] == "sql":
        return code
    return pyrun.with_alias(code, jload(problem["meta"], {}).get("name", ""))


def _run_leetcode(con: sqlite3.Connection, problem: dict, code: str, stored: list[dict], lang: str) -> dict:
    """LeetCode's Run on the examples. Its expected outputs are kept in testcase.expected where there was none."""
    track = problem["track"]
    payload = leetcode.run(problem["slug"], problem["qid"], lang, _to_send(problem, code),
                           "\n".join(s["input"] for s in stored))
    status = payload.get("status_msg") or ""
    error = _lc_error(payload)
    if error or status != "Accepted":                          # on a Run, "Accepted" only means that it ran
        verdict = VERDICTS.get(status, "unknown")
        message = f"{status}: {error}" if error else status or "LeetCode sent no status."
        cases = [_case(problem, s, False if verdict != "unknown" else None, error=message) for s in stored]
        return {"verdict": verdict, "cases": cases, "symptoms": _lc_failure_tags(problem, verdict, error),
                "message": message}
    got_all, expected_all = payload.get("code_answer") or [], payload.get("expected_code_answer") or []
    marks = payload.get("compare_result") or ""
    compare = _comparison(lang)
    cases, tags = [], []
    for k, s in enumerate(stored):
        got = got_all[k] if k < len(got_all) else ""
        expected = expected_all[k] if k < len(expected_all) else ""
        ok = None                                              # None: LeetCode sent nothing to compare
        if track == "sql":
            got, expected = _table(got), _table(expected)
            keep = jdump(expected) if expected else ""
            if got and expected:
                ok = marks[k:k + 1] == "1" or compare.results_match(got, expected, bool(problem["ordered"]))
                tags += [] if ok else compare.symptoms(got, expected, bool(problem["ordered"]))
        else:
            keep = expected
            if expected:
                ok = marks[k:k + 1] == "1" or _answers_match(problem, got, expected)
                tags += [] if ok else ["wrong_answer"] + (["edge_empty"] if _minimal(s["input"]) else [])
        cases.append(_case(problem, s, ok, got, expected=expected or None))
        if keep and not s["expected"]:
            con.execute("UPDATE testcase SET expected = ? WHERE id = ?", (keep, s["id"]))
    return _outcome(cases, tags, _word(stored))


def _shorten(value, max_text: int, max_items: int):
    """A copy of a JSON value with long strings and long lists cut."""
    if isinstance(value, str):
        return value if len(value) <= max_text else value[:max_text] + "…"
    if isinstance(value, list):
        return [_shorten(v, max_text, max_items) for v in value[:max_items]]
    if isinstance(value, dict):
        return {k: _shorten(v, max_text, max_items) for k, v in value.items()}
    return value


def _detail(detail: dict) -> dict:
    """The attempt's detail, cut down until its JSON fits DETAIL_BUDGET."""
    if len(jdump(detail)) <= DETAIL_BUDGET:
        return detail
    for max_text, max_items in ((300, 12), (120, 6), (40, 3)):
        cut = {**_shorten(detail, max_text, max_items), "trimmed": True}
        if len(jdump(cut)) <= DETAIL_BUDGET:
            return cut
    return {"message": str(detail.get("message", ""))[:300], "trimmed": True}


def _engine_args(**given) -> dict:
    """Of `given` (grade, miss, help), the keyword arguments engine.record_attempt takes: the grades work adds them
    to it, and until it has, they are left out (the attempt is then recorded without them)."""
    try:
        params = inspect.signature(engine.record_attempt).parameters
    except (TypeError, ValueError):
        return {}
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return given
    return {k: v for k, v in given.items() if k in params}


def _stored(con: sqlite3.Connection, attempt_id, origin: str, verdict: str) -> dict:
    """{"grade", "miss", "graded", "counts"} of a recorded attempt as its row holds them (grade '' while the engine
    stores none); without a row (nothing recorded) no grade, and `counts` as engine.record_attempt decides it."""
    row = one(con, "SELECT grade, miss, graded, counts FROM attempt WHERE id = ?", (attempt_id,)) if attempt_id else None
    if row:
        return {"grade": row["grade"] or "", "miss": row["miss"] or "", "graded": bool(row["graded"]),
                "counts": bool(row["counts"])}
    counts = attempt_id is not None and (origin not in engine.RUN_ORIGINS or verdict != "accepted")
    return {"grade": "", "miss": "", "graded": False, "counts": counts}


def _record(con: sqlite3.Connection, problem: dict, origin: str, code: str, response: dict, detail: dict,
            lc_id: str = "", help: str = "", grade: str = "", miss: str = "", minutes: float = 0) -> dict:
    """Record the attempt (unless nothing was judged) with the help used before it (and, for a manual log, the
    learner's grade and miss), and merge into the response: attempt_id, trace_id, mastery; the recorded attempt's
    grade, miss, graded, counts; `help`, what the file now records for the sitting (an accepted attempt that counts
    ends it and clears it); `next`, the next problem after such an accept (else None)."""
    recorded = {"attempt_id": None, "trace_id": None, "mastery": []}
    if response["verdict"] != "unknown":
        detail = {**detail, **({"help": help} if help else {})}
        result = engine.record_attempt(con, slug=problem["slug"], origin=origin, verdict=response["verdict"],
                                       code=code, symptoms=response["symptoms"], detail=_detail(detail), lc_id=lc_id,
                                       **({"minutes": minutes} if minutes else {}),
                                       **_engine_args(help=help, grade=grade, miss=miss))
        recorded = {k: result.get(k, v) for k, v in recorded.items()}
    stored = _stored(con, recorded["attempt_id"], origin, response["verdict"])
    ended = stored["counts"] and response["verdict"] == "accepted"
    if ended or help != files.read_help(problem):
        files.write_help(problem, "" if ended else help)
    return {**response, **recorded, **stored, "help": files.read_help(problem),
            "next": next_problem(con, problem) if ended else None}


def next_problem(con: sqlite3.Connection, problem: dict) -> dict | None:
    """The one next step once `problem` is solved: {"slug", "num", "title", "diff", "block", "why"} (`block` is a
    block code, `why` one sentence saying which and why), or None. First an unsolved learn or practice problem of the
    problem's own primary block (learn before practice, then the block's order): the block is not done while one is
    left. Else the next problem on the track's path (roadmap.roadmap's `next`), unless that is `problem` itself.
    Solved: the latest counted attempt was accepted; `problem` itself counts as solved."""
    slug = problem["slug"]
    status = engine._latest_counted(con, problem["track"])

    def solved(other: str) -> bool:
        return other == slug or status.get(other, {}).get("verdict") == "accepted"

    def entry(other: str, code: str, why: str) -> dict:
        p = one(con, "SELECT num, title, diff FROM problem WHERE slug = ?", (other,)) or {}
        return {"slug": other, "num": p.get("num") or 0, "title": p.get("title") or other, "diff": p.get("diff") or "",
                "block": code, "why": why}
    home = one(con, "SELECT b.id, b.code, b.short FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                    " WHERE bp.slug = ? AND bp.role = 'primary' ORDER BY b.id LIMIT 1", (slug,))
    if home:
        for p in rows(con, "SELECT slug, tier FROM block_problem WHERE block_id = ? AND role = 'primary'"
                           " AND tier IN ('learn', 'practice') ORDER BY tier != 'learn', pos, slug", (home["id"],)):
            if not solved(p["slug"]):
                return entry(p["slug"], home["code"],
                             f"It is the next {p['tier']} problem of {home['code']} · {home['short']}, this problem's"
                             " block, and you have not solved it yet.")
    try:
        step = roadmap.roadmap(con, problem["track"]).get("next")
    except engine.NotFound:
        step = None
    if step and step.get("slug") and step["slug"] != slug:       # the path may ask for a solved one again: it says why
        return entry(step["slug"], step["code"], f"It is the next step on your path: {step['code']} · {step['short']}. "
                                                 + (step.get("why") or "")).copy()
    return None


def log(con: sqlite3.Connection, slug: str, verdict: str | None = None, minutes: float = 0, note: str = "",
        grade: str = "", miss: str = "", help: str | None = None) -> dict:
    """Record a sitting the learner reports by hand (origin 'manual'); the /api/attempt payload {"attempt_id",
    "trace_id", "mastery", "grade", "miss", "graded", "counts", "help", "next"}. `grade` (grades.GRADES), when given,
    is the learner's word on how it went and decides the verdict when none is given (fail: wrong; the others:
    accepted); `miss` (grades.MISSES) goes with a grade that is not clean; `help` as help_of. JudgeError (400) for
    anything else."""
    problem = get_problem(con, slug)
    try:
        grades.check(grade, miss, optional=True)
    except ValueError as e:
        raise JudgeError(str(e)) from None
    if miss and not grade:
        raise JudgeError("A miss says what was missing from a solve: give the grade with it.")
    if verdict is None and grade:
        verdict = "wrong" if grade == "fail" else "accepted"
    if verdict not in ("accepted", "wrong"):
        raise JudgeError("'verdict' must be 'accepted' or 'wrong'.")
    help = help_of(problem, help)
    detail = {"note": note, **({"grade": grade, "miss": miss} if grade else {})}
    out = _record(con, problem, "manual", "", {"verdict": verdict, "symptoms": []}, detail, help=help, grade=grade,
                  miss=miss, minutes=float(minutes))
    return {k: out[k] for k in ("attempt_id", "trace_id", "mastery", "grade", "miss", "graded", "counts", "help",
                                "next")}


def run(con: sqlite3.Connection, slug: str, code: str, where: str = "local", lang: str | None = None,
        help: str | None = None) -> dict:
    """Run `code` on the problem's cases, here (where='local') or with LeetCode's Run (where='leetcode'); the
    /api/run payload. Saves the code (and, for SQL, its dialect `lang`) to the workspace file and records the
    attempt with the help used before it (`help`, else the file's; see _record for what the response adds)."""
    if where not in ("local", "leetcode"):
        raise JudgeError("'where' must be 'local' or 'leetcode'.")
    problem = get_problem(con, slug)
    lang = language(problem, lang, on_leetcode=where == "leetcode")
    help = help_of(problem, help)
    files.write_code(problem, code, lang)
    fill_expected(con, problem)
    stored = _cases(con, problem, local=where == "local")
    if not stored:
        outcome = {"verdict": "unknown", "cases": [], "symptoms": [],
                   "message": "This problem has no example cases stored; submit it to LeetCode instead."}
    elif where == "leetcode":
        outcome = _run_leetcode(con, problem, code, stored, lang)
    elif problem["track"] == "sql":
        outcome = _run_sql(problem, code, stored, lang)
    else:
        outcome = _run_python(problem, code, stored)
    response = {"verdict": outcome["verdict"], "where": where, "lang": lang, "cases": outcome["cases"],
                "symptoms": outcome["symptoms"], "message": outcome["message"]}
    detail = {"where": where, "lang": lang, "message": outcome["message"], "cases": outcome["cases"]}
    return _record(con, problem, "run_local" if where == "local" else "run_leetcode", code, response, detail,
                   help=help)


def _failed_case(con: sqlite3.Connection, problem: dict, payload: dict) -> dict | None:
    """The case LeetCode shows for a failed submission, as {"input", "got", "expected"}; it is also stored as a
    testcase of kind 'failed'. None when LeetCode shows no input."""
    raw = payload.get("last_testcase") or payload.get("input") or ""
    if not raw:
        return None
    raw = raw if isinstance(raw, str) else jdump(raw)
    got, expected = payload.get("code_output"), payload.get("expected_output")
    if problem["track"] == "sql":
        got, expected = _table(got), _table(expected)
        keep = jdump(expected) if expected else ""
    else:
        got = "\n".join(got) if isinstance(got, list) else got
        keep = expected if isinstance(expected, str) else ""
    position = con.execute("SELECT COUNT(*) FROM testcase WHERE slug = ? AND kind = 'failed'",
                           (problem["slug"],)).fetchone()[0]
    con.execute("INSERT INTO testcase (slug, kind, pos, input, expected, source) VALUES (?, 'failed', ?, ?, ?, 'leetcode')"
                " ON CONFLICT(slug, kind, input) DO UPDATE SET expected = excluded.expected"
                " WHERE excluded.expected != ''", (problem["slug"], position, raw, keep))
    given, _ = _decode(problem["track"], raw, "")
    return {"input": given, "got": got, "expected": expected}


def submit(con: sqlite3.Connection, slug: str, code: str, lang: str | None = None, help: str | None = None) -> dict:
    """Submit `code` to LeetCode with the user's login; the /api/submit payload. Saves the code (and, for SQL, its
    dialect `lang`) to the workspace file, keeps the failing case LeetCode shows, and records the attempt with the
    help used before it (`help`, else the file's; see _record for what the response adds)."""
    problem = get_problem(con, slug)
    lang = language(problem, lang, on_leetcode=True)
    help = help_of(problem, help)
    files.write_code(problem, code, lang)
    payload = leetcode.submit(slug, problem["qid"], lang, _to_send(problem, code))
    fill_expected(con, problem)                                # after the network call: also decides problem.ordered
    status = payload.get("status_msg") or ""
    verdict = VERDICTS.get(status, "unknown")
    error = _lc_error(payload)
    failed = _failed_case(con, problem, payload) if verdict not in ("accepted", "unknown") else None
    if verdict == "wrong" and problem["track"] == "sql" and failed and failed["got"] and failed["expected"]:
        tags = _comparison(lang).symptoms(failed["got"], failed["expected"], bool(problem["ordered"]))
    elif verdict == "wrong" and problem["track"] == "sql":
        tags = ["wrong_values"]
    elif verdict == "wrong":
        tags = ["wrong_answer"] + (["edge_empty"] if failed and _minimal("\n".join(failed["input"])) else [])
    else:
        tags = _lc_failure_tags(problem, verdict, error)
    lc_id = str(payload.get("submission_id") or "")
    message = f"{status}: {error}" if error else status or "LeetCode sent no status."
    response = {"verdict": verdict, "lang": lang, "message": message, "lc_id": lc_id,
                "runtime": payload.get("status_runtime") or "",
                "memory": payload.get("status_memory") or "", "passed": payload.get("total_correct"),
                "total": payload.get("total_testcases"), "failed_case": failed, "symptoms": _unique(tags)}
    detail = {k: response[k] for k in ("lang", "message", "runtime", "memory", "passed", "total", "failed_case")}
    return _record(con, problem, "submit", code, response, detail, lc_id, help=help)
