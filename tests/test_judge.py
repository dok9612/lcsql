"""The judge area: the local SQL and Python runners, symptoms, workspace files, the LeetCode client, the API.

No test touches the network or the real login: `requests.request` is replaced, and the login sources are emptied.
Tests on real problems read them from data/blocks.db (statements never appear in this file) and are skipped when
that database is absent. Everything else uses made-up problems.
"""
from __future__ import annotations

import inspect
import json
import sqlite3
import sys
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # `uv run pytest` does not put the repository on the path

from blocks import config, db, engine, files, judge, leetcode, pgrun, pyrun, sqlrun  # noqa: E402
from blocks.api import problems as problems_api  # noqa: E402

SHARED_DB = Path(__file__).resolve().parent.parent / "data" / "blocks.db"
SECRET = "s3cr3t-session-value"

# Made-up problems (not LeetCode's): a SQL one with one example, a Python one with two.
TOY_SQL_STATEMENT = """<p>Table: <code>Sales</code></p><p>Report the total per region, ordered by region.</p>
<p><strong>Example 1:</strong></p><pre><strong>Input:</strong>
Sales table:
+--------+--------+
| region | amount |
+--------+--------+
| north  | 10     |
| south  | 5      |
| north  | 7      |
+--------+--------+
<strong>Output:</strong>
+--------+-------+
| region | total |
+--------+-------+
| north  | 17    |
| south  | 5     |
+--------+-------+
<strong>Explanation:</strong> north has two sales.</pre>"""
TOY_SQL_INPUT = {"headers": {"Sales": ["region", "amount"]}, "rows": {"Sales": [["north", 10], ["south", 5], ["north", 7]]}}
TOY_SQL_EXPECTED = {"headers": ["region", "total"], "values": [["north", "17"], ["south", "5"]]}
TOY_SQL_GOOD = "select region, sum(amount) as total from Sales group by region order by region"

TOY_PY_STATEMENT = """<p>Return the sum of <code>nums</code>.</p>
<p><strong>Example 1:</strong></p><pre><strong>Input:</strong> nums = [1,2,3]
<strong>Output:</strong> 6
</pre><p><strong>Example 2:</strong></p><pre><strong>Input:</strong> nums = []
<strong>Output:</strong> 0
</pre><p><strong>Constraints:</strong></p><ul><li>Output: never read</li></ul>"""
TOY_PY_META = {"name": "addAll", "params": [{"name": "nums", "type": "integer[]"}], "return": {"type": "integer"}}
TOY_PY_GOOD = "class Solution:\n    def addAll(self, nums: List[int]) -> int:\n        return sum(nums)\n"


RECORDED = {"grade", "miss", "graded", "counts", "help", "next"}      # what a recorded attempt's answer adds


def table(headers: list, values: list) -> dict:
    return {"headers": headers, "values": values}


# ───────────────────────── fixtures ─────────────────────────

@pytest.fixture(autouse=True)
def isolated(monkeypatch, tmp_path):
    """No network, no real login, a temporary workspace, and no PostgreSQL: a PostgreSQL run that a test does not
    fake finds no binaries and is 'unsupported' (tests/test_pgrun.py runs the real thing on its own cluster)."""
    def no_network(*args, **kwargs):
        raise AssertionError("a test tried to reach the network")
    monkeypatch.setattr(leetcode.requests, "request", no_network)
    monkeypatch.setattr(leetcode, "COOKIE_FILES", ())
    monkeypatch.setattr(leetcode, "BROWSERS", {})
    monkeypatch.setattr(leetcode, "MIN_GAP", 0.0)
    monkeypatch.delenv("LEETCODE_SESSION", raising=False)
    monkeypatch.delenv("LEETCODE_CSRF", raising=False)
    monkeypatch.setattr(config, "WORKSPACE", tmp_path / "workspace")
    monkeypatch.setattr(config, "PG_BIN", tmp_path / "no-postgresql")
    monkeypatch.setattr(config, "PG_DIR", tmp_path / "pg")
    leetcode._login.clear()
    yield
    leetcode._login.clear()


@pytest.fixture
def con(tmp_path, monkeypatch):
    """A temporary database holding the two made-up problems; also the one the API opens."""
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    con = db.connect(path)
    add_problem(con, "toy-totals", "sql", 9001, "Toy Totals", TOY_SQL_STATEMENT, {},
                [{"langSlug": "mysql", "code": "# Write your MySQL query statement below\n"}], [json.dumps(TOY_SQL_INPUT)])
    add_problem(con, "toy-sum", "dsa", 9002, "Toy: Sum?", TOY_PY_STATEMENT, TOY_PY_META,
                [{"langSlug": "python3", "code": "class Solution:\n    def addAll(self, nums: List[int]) -> int:\n        "}],
                ["[1,2,3]", "[]"])
    con.commit()
    yield con
    con.close()


def add_problem(con, slug, track, num, title, content, meta, snippets, inputs) -> None:
    con.execute("INSERT INTO problem (slug, track, num, qid, title, diff, content, meta, snippets, source)"
                " VALUES (?,?,?,?,?,'E',?,?,?,'test')",
                (slug, track, num, str(num), title, content, json.dumps(meta), json.dumps(snippets)))
    for pos, text in enumerate(inputs):
        con.execute("INSERT INTO testcase (slug, kind, pos, input, source) VALUES (?, 'example', ?, ?, 'test')",
                    (slug, pos, text))


def copy_real(con, slug: str) -> None:
    """Copy one real problem and its example inputs from the shared database, as freshly imported (no expected
    outputs, order not yet decided). Skips the test when the shared database is not there."""
    if not SHARED_DB.is_file():
        pytest.skip("data/blocks.db is not present")
    shared = sqlite3.connect(f"{SHARED_DB.as_uri()}?mode=ro", uri=True)
    shared.row_factory = sqlite3.Row
    try:
        p = shared.execute("SELECT * FROM problem WHERE slug = ?", (slug,)).fetchone()
        cases = shared.execute("SELECT pos, input FROM testcase WHERE slug = ? AND kind = 'example' ORDER BY pos",
                               (slug,)).fetchall()
    finally:
        shared.close()
    if p is None or not cases:
        pytest.skip(f"{slug} is not in data/blocks.db")
    con.execute("INSERT INTO problem (slug, track, num, qid, title, diff, premium, content, meta, snippets, source)"
                " VALUES (?,?,?,?,?,?,?,?,?,?,?)",
                tuple(p[k] for k in ("slug", "track", "num", "qid", "title", "diff", "premium", "content", "meta",
                                     "snippets", "source")))
    con.executemany("INSERT INTO testcase (slug, kind, pos, input, source) VALUES (?, 'example', ?, ?, 'test')",
                    [(slug, c["pos"], c["input"]) for c in cases])
    con.commit()


@pytest.fixture
def attempts(monkeypatch):
    """engine.record_attempt replaced: the keyword arguments of every call."""
    calls = []

    def fake(con, **kw):
        calls.append(kw)
        failed = kw["verdict"] != "accepted"
        return {"attempt_id": 40 + len(calls), "trace_id": 13 if failed else None, "block_id": None,
                "mastery": [{"block_id": "sql:T1", "state": "weak", "p": 0.31, "was": "shaky"}] if failed else []}
    monkeypatch.setattr(engine, "record_attempt", fake)
    return calls


@pytest.fixture
def client(con, attempts, monkeypatch):
    monkeypatch.setattr(leetcode, "whoami", lambda: {"ok": True, "user": "tester", "why": ""})
    return TestClient(Starlette(routes=problems_api.routes))


class Reply:
    """A stand-in for a requests response."""

    def __init__(self, body, status: int = 200):
        self.body, self.status_code = body, status

    def json(self):
        if self.body is None:
            raise ValueError("not JSON")
        return self.body


# ───────────────────────── sqlrun: MySQL on SQLite ─────────────────────────

SHOP = {"headers": {"Orders": ["id", "customer", "day", "amount"], "People": ["name", "city"]},
        "rows": {"Orders": [[1, "Ann", "2024-01-31", 10], [2, "ann", "2024-02-01", 5], [3, "Bob", "2024-02-15", 4]],
                 "People": [["Ann", "Oslo"], ["Bob", None], ["Cy", "Rome"]]}}


@pytest.mark.parametrize("query, expected", [
    ("select 7 / 2 as x", [[3.5]]),                                                   # MySQL divides with decimals
    ("select 7 div 2 as x, 7 mod 2 as y, round(2.5) as z, round(1.005, 2) as w", [[3, 1, 3, 1.01]]),
    ("select if(amount > 4, 'big', 'small') as size from Orders where id = 3", [["small"]]),
    ('select count(*) as n from Orders where customer = "ANN"', [[2]]),               # "..." is a string; no case
    ("select date_add(day, interval 1 month) as d, datediff(day, '2024-01-01') as n, date_format(day, '%Y-%m') as m"
     " from Orders where id = 1", [["2024-02-29", 30, "2024-01"]]),
    ("select day + interval 1 day as d, year(day) as y, left(customer, 1) as c from Orders where id = 1",
     [["2024-02-01", 2024, "A"]]),
    ("select group_concat(distinct customer order by customer desc separator '/') as g from Orders", [["Bob/Ann"]]),
    ("select customer, sum(amount) as amount from Orders group by customer having amount > 4", [["Ann", 15]]),
    ("(select name from People order by name limit 1) union all (select customer from Orders where id = 3)",
     [["Ann"], ["Bob"]]),
    ("select name from People where city regexp '^o' or city is null order by name", [["Ann"], ["Bob"]]),
    ("select count(distinct customer, amount) as n, timestampdiff(day, '2024-01-01', '2024-01-11') as d from Orders",
     [[3, 10]]),
    ("delete o1 from Orders o1, Orders o2 where o1.customer = o2.customer and o1.id > o2.id",
     [[1, "Ann", "2024-01-31", 10], [3, "Bob", "2024-02-15", 4]]),                    # the table after the DELETE
    ("update Orders set amount = if(amount > 4, 0, amount) where id < 3; select sum(amount) as s from Orders", [[4]]),
    ("# a comment\nselect cast('12' as signed) + 1 as n -- trailing\n/* block */", [[13]]),
])
def test_mysql_runs_on_sqlite(query, expected):
    assert sqlrun.run(query, SHOP)["values"] == expected


def test_create_function_is_called_with_the_argument():
    data = {"headers": {"Pay": ["id", "amount"]}, "argument": 2, "rows": {"Pay": [[1, 100], [2, 300], [3, 200]]}}
    query = ("CREATE FUNCTION nthPay(N INT) RETURNS INT\nBEGIN\n  SET N = N - 1;\n  RETURN (\n"
             "    # the query\n    select distinct amount from Pay order by amount desc limit 1 offset N\n  );\nEND")
    assert sqlrun.run(query, data) == table(["nthPay(2)"], [[200]])


@pytest.mark.parametrize("query, symptom", [
    ("selec 1", "syntax_error"),
    ("select (1", "syntax_error"),
    ("select nope from Orders", "runtime_error"),
    ("select nofunc(id) from Orders", "runtime_error"),
    ("with recursive c(x) as (select 1 union all select x + 1 from c) select count(*) from c", "time_limit"),
    ("select @n := 1", "unsupported"),
    ("select id from Orders where amount > all (select amount from Orders)", "unsupported"),
])
def test_a_query_that_cannot_run_is_tagged(query, symptom):
    result = sqlrun.run(query, SHOP, timeout=0.3)
    assert result["symptom"] == symptom and result["error"]


def test_a_local_query_cannot_reach_other_files(tmp_path):
    result = sqlrun.run(f"attach database '{tmp_path / 'other.db'}' as other", SHOP)
    assert result["symptom"] == "runtime_error" and not (tmp_path / "other.db").exists()


def test_results_match_like_leetcode():
    expected = table(["Name", "ratio"], [["a", "0.3333"], ["b", None]])
    assert sqlrun.results_match(table(["name", "RATIO"], [["b", None], ["a", 1 / 3]]), expected)        # any order
    assert not sqlrun.results_match(table(["name", "ratio"], [["b", None], ["a", 1 / 3]]), expected, ordered=True)
    assert not sqlrun.results_match(table(["name", "ratio"], [["a", 0.34], ["b", None]]), expected)
    assert not sqlrun.results_match(table(["name", "r"], [["a", 1 / 3], ["b", None]]), expected)


@pytest.mark.parametrize("tag, got, expected, ordered", [
    ("wrong_columns", table(["id", "n"], [[1, 2]]), table(["id", "total"], [["1", "2"]]), False),
    ("empty_result", table(["id"], []), table(["id"], [["1"]]), False),
    ("missing_rows", table(["id", "name"], [[1, "a"]]), table(["id", "name"], [["1", "a"], ["2", "b"]]), False),
    ("extra_rows", table(["id", "name"], [[1, "a"], [2, "b"], [3, "c"]]), table(["id", "name"], [["1", "a"], ["2", "b"]]), False),
    ("duplicate_rows", table(["id", "name"], [[1, "a"], [1, "a"], [2, "b"]]), table(["id", "name"], [["1", "a"], ["2", "b"]]), False),
    ("wrong_order", table(["id"], [[2], [1]]), table(["id"], [["1"], ["2"]]), True),
    ("rounding", table(["k", "avg"], [["a", 0.33]]), table(["k", "avg"], [["a", "0.3333"]]), False),
    ("rounding", table(["k", "avg"], [["a", 2]]), table(["k", "avg"], [["a", "2.5"]]), False),
    ("null_vs_value", table(["k", "n"], [["a", None]]), table(["k", "n"], [["a", "0"]]), False),
    ("inflated_aggregate", table(["k", "n"], [["a", 6], ["b", 1]]), table(["k", "n"], [["a", "3"], ["b", "1"]]), False),
    ("inflated_aggregate", table(["total"], [[17]]), table(["total"], [["12"]]), False),
    ("wrong_values", table(["k", "n"], [["a", 2]]), table(["k", "n"], [["a", "5"]]), False),
    ("wrong_values", table(["k", "city"], [["a", "Oslo"]]), table(["k", "city"], [["a", "Rome"]]), False),
])
def test_each_symptom_is_derived_from_got_and_expected(tag, got, expected, ordered):
    assert not sqlrun.results_match(got, expected, ordered)
    assert sqlrun.symptoms(got, expected, ordered) == [tag]


def test_symptoms_combine_when_rows_differ_both_ways():
    got = table(["id", "name"], [[1, "a"], [1, "a"], [3, "c"]])
    assert sqlrun.symptoms(got, table(["id", "name"], [["1", "a"], ["2", "b"]])) == ["missing_rows", "extra_rows", "duplicate_rows"]


def test_database_messages_are_tagged():
    assert sqlrun.error_symptom("You have an error in your SQL syntax; check the manual") == "syntax_error"
    assert sqlrun.error_symptom("Unknown column 'x' in 'field list'") == "runtime_error"
    assert sqlrun.error_symptom("interrupted") == "time_limit"


# ───────────────────────── real problems from the shared database ─────────────────────────

REAL_SQL = [
    ("combine-two-tables",
     "select firstName, lastName, city, state from Person p left join Address a on a.personId = p.personId",
     "select firstName, lastName, city, state from Person p join Address a on a.personId = p.personId",
     ["missing_rows"]),
    ("rank-scores",
     "select score, dense_rank() over (order by score desc) as `rank` from Scores order by score desc",
     "select score, dense_rank() over (order by score desc) as `rank` from Scores order by score",
     ["wrong_order"]),
    ("monthly-transactions-i",
     "select date_format(trans_date, '%Y-%m') as month, country, count(*) as trans_count,"
     " sum(if(state = 'approved', 1, 0)) as approved_count, sum(amount) as trans_total_amount,"
     " sum(if(state = 'approved', amount, 0)) as approved_total_amount from Transactions group by month, country",
     "select date_format(trans_date, '%Y-%m') as month, country, count(*) as trans_count,"
     " sum(if(state = 'approved', 1, 0)) as approved_count, sum(amount) as trans_total_amount,"
     " sum(amount) as approved_total_amount from Transactions group by month, country",
     ["inflated_aggregate"]),
    ("queries-quality-and-percentage",
     "select query_name, round(avg(rating / position), 2) as quality,"
     " round(avg(rating < 3) * 100, 2) as poor_query_percentage from Queries group by query_name",
     "select query_name, round(avg(rating / position), 1) as quality,"
     " round(avg(rating < 3) * 100, 2) as poor_query_percentage from Queries group by query_name",
     ["rounding"]),
    ("delete-duplicate-emails",
     "delete p1 from Person p1, Person p2 where p1.email = p2.email and p1.id > p2.id",
     "delete from Person where id = 1",
     ["missing_rows", "extra_rows"]),
]


@pytest.mark.parametrize("slug, correct, incorrect, tags", REAL_SQL, ids=[r[0] for r in REAL_SQL])
def test_real_sql_problem_locally(con, attempts, slug, correct, incorrect, tags):
    """MySQL code on real problems (they default to PostgreSQL, so the dialect is named; tests/test_pgrun.py runs
    PostgreSQL code on real problems)."""
    copy_real(con, slug)
    good = judge.run(con, slug, correct, lang="mysql")
    assert good["verdict"] == "accepted" and good["where"] == "local" and good["symptoms"] == []
    assert good["lang"] == "mysql" and files.read_lang(judge.get_problem(con, slug)) == "mysql"
    assert good["cases"] and all(c["pass"] is True and c["error"] == "" for c in good["cases"])
    assert (good["attempt_id"], good["trace_id"], good["mastery"]) == (41, None, [])
    stored = db.rows(con, "SELECT expected FROM testcase WHERE slug = ? AND kind = 'example'", (slug,))
    assert all(json.loads(r["expected"])["headers"] for r in stored)          # parsed from the statement on first use
    bad = judge.run(con, slug, incorrect)                                     # the file now says mysql
    assert bad["verdict"] == "wrong" and bad["symptoms"] == tags and bad["trace_id"] == 13
    assert any(c["pass"] is False and c["got"] and c["expected"] for c in bad["cases"])
    assert "failed" in bad["message"]
    assert [(a["origin"], a["verdict"], a["symptoms"]) for a in attempts] == [("run_local", "accepted", []),
                                                                            ("run_local", "wrong", tags)]
    assert attempts[1]["code"] == incorrect and attempts[1]["detail"]["cases"]


def test_real_sql_problem_fixes_the_order_from_its_statement(con, attempts):
    copy_real(con, "rank-scores")
    copy_real(con, "combine-two-tables")
    judge.run(con, "rank-scores", "select 1")
    judge.run(con, "combine-two-tables", "select 1")
    ordered = dict(con.execute("SELECT slug, ordered FROM problem WHERE source != 'test'").fetchall())
    assert ordered == {"rank-scores": 1, "combine-two-tables": 0}


def test_real_function_problem_locally(con, attempts):
    copy_real(con, "nth-highest-salary")
    correct = ("CREATE FUNCTION getNthHighestSalary(N INT) RETURNS INT\nBEGIN\n  SET N = N - 1;\n  RETURN (\n"
               "      select distinct salary from Employee order by salary desc limit 1 offset N\n  );\nEND")
    assert judge.run(con, "nth-highest-salary", correct, lang="mysql")["verdict"] == "accepted"
    wrong = judge.run(con, "nth-highest-salary", correct.replace("offset N", "offset 0"), lang="mysql")
    assert wrong["verdict"] == "wrong" and "null_vs_value" in wrong["symptoms"]


def test_real_python_problem_locally(con, attempts):
    copy_real(con, "two-sum")
    correct = ("class Solution:\n    def twoSum(self, nums: List[int], target: int) -> List[int]:\n        seen = {}\n"
               "        for i, x in enumerate(nums):\n            if target - x in seen:\n"
               "                return [i, seen[target - x]]\n            seen[x] = i\n")
    good = judge.run(con, "two-sum", correct)                                 # [1,0] for [0,1]: any order is accepted
    assert good["verdict"] == "accepted" and len(good["cases"]) == 3
    assert good["cases"][0]["input"] == ["[2,7,11,15]", "9"] and good["cases"][0]["expected"] == "[0,1]"
    bad = judge.run(con, "two-sum", correct.replace("return [i, seen[target - x]]", "return [0, 0]"))
    assert bad["verdict"] == "wrong" and bad["symptoms"] == ["wrong_answer"]


# ───────────────────────── judge: made-up problems ─────────────────────────

def test_statement_examples_become_expected_outputs(con):
    assert [e["expected"] for e in judge.examples(con, judge.get_problem(con, "toy-totals"))] == [TOY_SQL_EXPECTED]
    toy_sum = judge.examples(con, judge.get_problem(con, "toy-sum"))
    assert [(e["input"], e["expected"]) for e in toy_sum] == [(["[1,2,3]"], "6"), (["[]"], "0")]
    assert con.execute("SELECT ordered FROM problem WHERE slug = 'toy-totals'").fetchone()[0] == 1
    assert sqlrun.is_ordered("<p>Return the rows in <b>any order</b>, not ordered by anything.</p>") is False


def test_a_stored_sql_example_that_is_not_the_statements_gets_no_expected_output(con):
    other = {"headers": {"Sales": ["region", "amount"]}, "rows": {"Sales": [["west", 99], ["east", 98], ["west", 97]]}}
    con.execute("UPDATE testcase SET input = ? WHERE slug = 'toy-totals'", (json.dumps(other),))
    assert [e["expected"] for e in judge.examples(con, judge.get_problem(con, "toy-totals"))] == [None]
    out = judge.run(con, "toy-totals", TOY_SQL_GOOD, lang="mysql")             # it runs, but nothing says what is right
    assert out["verdict"] == "unknown" and out["cases"][0]["pass"] is None and out["cases"][0]["got"]["values"]


def test_python_examples_are_matched_by_their_input_not_their_position(con):
    con.execute("UPDATE testcase SET pos = 1 - pos WHERE slug = 'toy-sum'")   # stored in the other order
    con.execute("INSERT INTO testcase (slug, kind, pos, input) VALUES ('toy-sum', 'example', 2, '[9]')")
    found = {tuple(e["input"]): e["expected"] for e in judge.examples(con, judge.get_problem(con, "toy-sum"))}
    assert found == {("[]",): "0", ("[1,2,3]",): "6", ("[9]",): None}


def test_local_sql_run_reports_cases_and_records_the_attempt(con, attempts):
    out = judge.run(con, "toy-totals", "select region, count(*) as total from Sales group by region order by region",
                    lang="mysql")
    assert set(out) == {"verdict", "where", "lang", "cases", "symptoms", "message", "attempt_id", "trace_id", "mastery",
                        *RECORDED}
    assert (out["verdict"], out["where"], out["lang"], out["message"]) == ("wrong", "local", "mysql", "1 of 1 example failed")
    case = out["cases"][0]
    assert set(case) == {"id", "pass", "input", "got", "expected", "error"}
    assert case["input"] == TOY_SQL_INPUT and case["expected"] == TOY_SQL_EXPECTED
    assert case["got"] == table(["region", "total"], [["north", 2], ["south", 1]]) and case["pass"] is False
    assert out["mastery"] == [{"block_id": "sql:T1", "state": "weak", "p": 0.31, "was": "shaky"}]
    assert attempts[0]["slug"] == "toy-totals" and attempts[0]["origin"] == "run_local"
    assert files.read_code(judge.get_problem(con, "toy-totals")).startswith("select region, count(*)")


def test_local_sql_errors_and_time_limits_become_verdicts(con, attempts, monkeypatch):
    out = judge.run(con, "toy-totals", "select region from Sale", lang="mysql")   # the file says MySQL from now on
    assert out["verdict"] == "error" and out["symptoms"] == ["runtime_error"] and "no such table" in out["message"]
    assert out["cases"][0]["error"] == out["message"] and out["cases"][0]["got"] is None
    assert judge.run(con, "toy-totals", "select region from")["symptoms"] == ["syntax_error"]
    monkeypatch.setattr(sqlrun, "run", lambda code, data: {"error": "Time limit: still running.", "symptom": "time_limit"})
    assert judge.run(con, "toy-totals", "select 1")["verdict"] == "tle"
    assert [a["verdict"] for a in attempts] == ["error", "error", "tle"]


def test_what_cannot_be_judged_locally_is_unknown_and_not_recorded(con, attempts):
    out = judge.run(con, "toy-totals", "select @rank := 1", lang="mysql")
    assert out["verdict"] == "unknown" and "LeetCode" in out["message"]
    con.execute("UPDATE problem SET meta = ? WHERE slug = 'toy-sum'", (json.dumps({"classname": "Cache", "systemdesign": True}),))
    design = judge.run(con, "toy-sum", "class Cache:\n    pass\n")
    assert (design["verdict"], design["message"]) == ("unknown", "This kind of problem only runs on LeetCode.")
    assert (design["attempt_id"], design["trace_id"], design["mastery"]) == (None, None, [])
    assert attempts == []
    with pytest.raises(judge.JudgeError) as e:
        judge.run(con, "toy-sum", "x", where="moon")
    assert e.value.status == 400
    with pytest.raises(judge.JudgeError) as e:
        judge.run(con, "no-such-problem", "x")
    assert e.value.status == 404


@pytest.mark.parametrize("body, verdict, tags", [
    ("return sum(nums)", "accepted", []),
    ("return sum(nums) + 1", "wrong", ["wrong_answer", "edge_empty"]),
    ("return 6", "wrong", ["wrong_answer", "edge_empty"]),                      # fails only on the empty input
    ("return nums[0] + nums[1] + nums[2]", "error", ["index_error", "edge_empty"]),
    ("return sum(nums", "error", ["syntax_error", "edge_empty"]),
])
def test_local_python_run_and_its_symptoms(con, attempts, body, verdict, tags):
    out = judge.run(con, "toy-sum", f"class Solution:\n    def addAll(self, nums):\n        {body}\n")
    assert (out["verdict"], out["symptoms"]) == (verdict, tags)
    assert [c["input"] for c in out["cases"]] == [["[1,2,3]"], ["[]"]]
    assert attempts[0]["origin"] == "run_local" and attempts[0]["symptoms"] == tags


def test_local_python_run_uses_failed_and_bank_cases(con, attempts):
    con.executemany("INSERT INTO testcase (slug, kind, pos, input, expected) VALUES ('toy-sum', ?, ?, ?, ?)",
                    [("failed", 0, "[5,5]", "10")] + [("bank", k, f"[{k},1]", str(k + 1)) for k in range(60)])
    out = judge.run(con, "toy-sum", TOY_PY_GOOD)
    assert out["verdict"] == "accepted" and len(out["cases"]) == 2 + 1 + judge.MAX_BANK
    assert out["message"] == "53 of 53 cases passed"
    assert len(json.dumps(attempts[0]["detail"])) <= judge.DETAIL_BUDGET and attempts[0]["detail"]["trimmed"]


def test_several_right_answers_are_not_called_wrong(con, attempts):
    con.execute("UPDATE problem SET content = content || '<p>If there are multiple answers, return any of them.</p>'"
                " WHERE slug = 'toy-sum'")
    out = judge.run(con, "toy-sum", "class Solution:\n    def addAll(self, nums):\n        return 1\n")
    assert out["verdict"] == "unknown" and attempts == []


# ───────────────────────── pyrun ─────────────────────────

def test_python_runner_builds_lists_and_trees():
    spec, why = pyrun.plan("x", {"name": "flip", "params": [{"type": "TreeNode"}], "return": {"type": "TreeNode"}})
    code = ("class Solution:\n    def flip(self, root: Optional[TreeNode]) -> Optional[TreeNode]:\n        if root:\n"
            "            root.left, root.right = self.flip(root.right), self.flip(root.left)\n        return root\n")
    assert why == "" and [r["out"] for r in pyrun.run(code, spec, ["[4,2,7,1,3]", "[]", "[1,null,2]"])] == \
        ["[4,7,2,null,null,3,1]", "[]", "[1,2]"]
    spec, _ = pyrun.plan("x", {"name": "merge", "params": [{"type": "ListNode[]"}], "return": {"type": "ListNode"}})
    code = ("class Solution:\n    def merge(self, lists):\n        values = []\n        for node in lists:\n"
            "            while node:\n                values.append(node.val)\n                node = node.next\n"
            "        head = tail = ListNode()\n        for v in sorted(values):\n            tail.next = ListNode(v)\n"
            "            tail = tail.next\n        return head.next\n")
    assert [r["out"] for r in pyrun.run(code, spec, ["[[1,4],[2,3]]", "[]"])] == ["[1,2,3,4]", "[]"]


def test_python_runner_reads_a_void_functions_argument_and_captures_prints():
    meta = {"name": "rotate", "params": [{"type": "integer[][]"}], "return": {"type": "void"}, "output": {"paramindex": 0}}
    spec, _ = pyrun.plan("x", meta)
    code = "class Solution:\n    def rotate(self, m):\n        print('seen', len(m))\n        m[:] = [list(r) for r in zip(*m[::-1])]\n"
    assert pyrun.run(code, spec, ["[[1,2],[3,4]]"]) == [{"out": "[[3,1],[4,2]]", "stdout": "seen 2\n"}]


def test_python_runner_stops_a_case_that_does_not_finish():
    spec, _ = pyrun.plan("toy-sum", TOY_PY_META)
    code = "class Solution:\n    def addAll(self, nums):\n        while len(nums) == 2:\n            pass\n        return 0\n"
    results = pyrun.run(code, spec, ["[1]", "[1,2]", "[3]"], case_limit=0.5)
    assert results[0]["out"] == "0" and results[1] == {"tle": True} and results[2] == {"skipped": True}


def test_python_runner_reports_the_line_of_an_error():
    spec, _ = pyrun.plan("toy-sum", TOY_PY_META)
    [crash] = pyrun.run("class Solution:\n    def addAll(self, nums):\n        return nums[3]\n", spec, ["[1]"])
    assert crash["error"] == "IndexError: list index out of range\nLine 3: return nums[3]"
    [missing] = pyrun.run("class Solution:\n    def other(self, nums):\n        return 0\n", spec, ["[1]"])
    assert "no method 'addAll'" in missing["error"]
    [no_class] = pyrun.run("def addAll(nums):\n    return 0\n", spec, ["[1]"])
    assert "no class Solution" in no_class["error"]


@pytest.mark.parametrize("slug, meta, runs", [
    ("toy-sum", TOY_PY_META, True),
    ("number-of-islands", {"name": "f", "params": [{"type": "character[][]"}], "return": {"type": "integer"}, "manual": True}, True),
    ("a-cache", {"classname": "Cache", "systemdesign": True}, False),
    ("a-cycle", {"name": "f", "params": [{"type": "ListNode"}], "return": {"type": "boolean"}, "manual": True}, False),
    ("a-nest", {"name": "f", "params": [{"type": "list<NestedInteger>"}], "return": {"type": "integer"}}, False),
    ("a-forest", {"name": "f", "params": [{"type": "integer"}], "return": {"type": "list<list<TreeNode>>"}}, False),
    ("no-meta", {}, False),
])
def test_plan_says_what_runs_locally(slug, meta, runs):
    spec, why = pyrun.plan(slug, meta)
    assert (spec is not None) == runs and bool(why) != runs


def test_outputs_match_like_leetcode():
    assert pyrun.outputs_match("[1,0]", "[0,1]", unordered=True) and not pyrun.outputs_match("[1,0]", "[0,1]")
    assert pyrun.outputs_match("[[2,1],[3]]", "[[3],[1,2]]", deep=True)
    assert pyrun.outputs_match("2.00000", "2.000001") and not pyrun.outputs_match("2", "3")
    assert pyrun.outputs_match('"ab"', '"ab"') and not pyrun.outputs_match('"a b"', '"ab"')
    assert not pyrun.outputs_match("1", "true") and pyrun.outputs_match("No cycle", "No  cycle")


def test_the_solve_stub_name_is_bound_to_leetcodes_method():
    code = "class Solution:\n    def solve(self, nums):\n        return sum(nums)\n"
    assert pyrun.with_alias(code, "addAll").endswith("\n\nSolution.addAll = Solution.solve\n")
    assert pyrun.with_alias(pyrun.with_alias(code, "addAll"), "addAll").count("Solution.addAll =") == 1
    assert pyrun.with_alias(TOY_PY_GOOD, "addAll") == TOY_PY_GOOD
    notes = '"""\nAnother way:\nclass Solution:\n    def addAll(self, nums): ...\n"""\n' + code     # notes are not code
    assert pyrun.with_alias(notes, "addAll").endswith("Solution.addAll = Solution.solve\n")
    assert pyrun.with_alias("class Solution:\n    def solve(self", "addAll") == "class Solution:\n    def solve(self"
    spec, _ = pyrun.plan("toy-sum", TOY_PY_META)
    assert pyrun.run(pyrun.with_alias(code, "addAll"), spec, ["[1,2]"])[0]["out"] == "3"


# ───────────────────────── files ─────────────────────────

def test_workspace_file_round_trip(con):
    p = judge.get_problem(con, "toy-sum")
    assert files.read_code(p) is None and files.snippet(p).startswith("class Solution")
    path = files.write_code(p, TOY_PY_GOOD)
    assert files.relative(path) == "workspace/dsa/9002. Toy Sum.py"            # characters a file name cannot hold are dropped
    assert path.read_text() == ("# @lc slug=toy-sum\n# 9002. Toy: Sum? (Easy) · https://leetcode.com/problems/toy-sum/\n\n"
                                "# @lc code=start\n" + TOY_PY_GOOD.rstrip("\n") + "\n# @lc code=end\n")
    assert files.read_code(p) == TOY_PY_GOOD.rstrip("\n")
    path.write_text(path.read_text().replace("\n\n# @lc code=start", "\n# my notes stay\n\n# @lc code=start") + "# after\n")
    files.write_code(p, "class Solution:\n    pass\n")
    assert files.read_code(p) == "class Solution:\n    pass"
    assert "# my notes stay\n" in path.read_text() and path.read_text().endswith("# @lc code=end\n# after\n")


def test_a_file_from_the_lc_app_drops_in(con):
    p = judge.get_problem(con, "toy-totals")
    theirs = config.WORKSPACE / "sql" / "1. joins" / "9001. Toy Totals (mine).sql"
    theirs.parent.mkdir(parents=True)
    theirs.write_text("-- @lc slug=toy-totals\n-- 9001. Toy Totals (Easy) · https://leetcode.com/problems/toy-totals/\n"
                      "-- Solve in the browser workspace\n\n\n-- @lc code=start\n/*\nnotes\n*/\nselect 1\n-- @lc code=end\n")
    archived = config.WORKSPACE / "sql" / ".attempts" / "9001. Toy Totals.sql"
    archived.parent.mkdir()
    archived.write_text("-- an old attempt\n")
    other = config.WORKSPACE / "sql" / "9001. Someone Else.sql"
    other.write_text("-- @lc slug=another-problem\n-- @lc code=start\nselect 2\n-- @lc code=end\n")
    assert files.path_for(p) == theirs and files.read_code(p) == "/*\nnotes\n*/\nselect 1"
    files.write_code(p, TOY_SQL_GOOD)
    assert theirs.read_text().startswith("-- @lc slug=toy-totals\n-- 9001. Toy Totals (Easy)")
    assert theirs.read_text().endswith(f"-- @lc code=start\n{TOY_SQL_GOOD}\n-- @lc code=end\n")
    assert other.read_text().count("select 2") == 1 and archived.read_text() == "-- an old attempt\n"


def test_a_file_without_markers_is_all_code(con):
    p = judge.get_problem(con, "toy-totals")
    bare = config.WORKSPACE / "sql" / "9001. Toy Totals.sql"
    bare.parent.mkdir(parents=True)
    bare.write_text("-- @lc slug=toy-totals\nselect 1")
    assert files.read_code(p) == "select 1"
    files.write_code(p, "select 2")
    assert bare.read_text() == "-- @lc slug=toy-totals\n\n-- @lc code=start\nselect 2\n-- @lc code=end\n"


# ───────────────────────── SQL dialects (CONTRACT section 9) ─────────────────────────

MY_SNIPPET = "# Write your MySQL query statement below\n"
PG_SNIPPET = "-- Write your PostgreSQL query statement below\n"
TOY_SCHEMA = {"database_schema": {"Sales": {"region": "VARCHAR(10)", "amount": "INT"}}}


@pytest.fixture
def both(con):
    """A made-up SQL problem that LeetCode offers in PostgreSQL and in MySQL."""
    add_problem(con, "toy-both", "sql", 9003, "Toy Both", TOY_SQL_STATEMENT, TOY_SCHEMA,
                [{"langSlug": "mysql", "code": MY_SNIPPET}, {"langSlug": "postgresql", "code": PG_SNIPPET}],
                [json.dumps(TOY_SQL_INPUT)])
    con.commit()
    return judge.get_problem(con, "toy-both")


def fake_postgresql(monkeypatch, result: dict) -> list:
    """pgrun.run replaced by one that answers `result`; returns the list its calls are recorded in."""
    calls = []

    def fake(code, case, schema=None, timeout=pgrun.TIME_LIMIT):
        calls.append({"code": code, "case": json.loads(case) if isinstance(case, str) else case, "schema": schema})
        return json.loads(json.dumps(result))
    monkeypatch.setattr(pgrun, "run", fake)
    return calls


def test_a_problem_is_written_in_postgresql_when_leetcode_offers_it(con, both):
    assert config.TRACK_LANG["sql"] == "postgresql"
    assert files.langs(both) == ["postgresql", "mysql"] and files.default_lang(both) == "postgresql"
    assert files.local_langs(both) == ["postgresql", "mysql"]
    assert files.lang_of(both) == "postgresql" and files.read_lang(both) is None          # no file yet
    assert files.snippet(both) == PG_SNIPPET and files.snippet(both, "mysql") == MY_SNIPPET
    dsa = judge.get_problem(con, "toy-sum")
    assert files.langs(dsa) == files.local_langs(dsa) == ["python3"] and files.default_lang(dsa) == "python3"


def test_a_problem_leetcode_offers_in_mysql_only_is_still_written_in_postgresql_here(con):
    mysql_only = judge.get_problem(con, "toy-totals")
    assert files.langs(mysql_only) == ["mysql"]                                # what LeetCode accepts
    assert files.local_langs(mysql_only) == ["postgresql", "mysql"]            # what can be written and run here
    assert files.default_lang(mysql_only) == files.lang_of(mysql_only) == "postgresql"
    assert files.snippet(mysql_only) == PG_SNIPPET                             # LeetCode's usual first line
    assert files.snippet(mysql_only, "mysql") == MY_SNIPPET
    path = files.write_code(mysql_only, "select 1")
    assert "-- @lc lang=postgresql\n" in path.read_text() and files.read_lang(mysql_only) == "postgresql"


def test_a_sql_file_records_its_dialect_in_its_header(con, both):
    path = files.write_code(both, "select 1")
    assert path.read_text().startswith("-- @lc slug=toy-both\n-- @lc lang=postgresql\n-- 9003. Toy Both (Easy) · ")
    assert files.read_lang(both) == "postgresql"
    files.write_code(both, "select 2", "mysql")
    assert path.read_text().count("@lc lang=") == 1 and "-- @lc lang=mysql\n" in path.read_text()
    files.write_code(both, "select 3")                                         # no dialect given: the file keeps its own
    assert (files.read_lang(both), files.read_code(both)) == ("mysql", "select 3")


def test_a_file_without_a_dialect_line_is_mysql(con, both):
    theirs = config.WORKSPACE / "sql" / "9003. Toy Both.sql"                   # as the lc app writes them
    theirs.parent.mkdir(parents=True)
    original = "-- @lc slug=toy-both\n-- 9003. Toy Both (Easy)\n\n-- @lc code=start\nselect 1\n-- @lc code=end\n"
    theirs.write_text(original)
    assert files.read_lang(both) == "mysql" and files.lang_of(both) == "mysql"
    files.write_code(both, "select 1")
    files.write_code(both, "select 1", "mysql")
    assert theirs.read_text() == original                                      # MySQL stays MySQL without a new line
    files.write_code(both, "select 1", "postgresql")
    assert theirs.read_text() == original.replace("\n-- 9003.", "\n-- @lc lang=postgresql\n-- 9003.")


def test_switching_the_dialect_swaps_an_untouched_snippet_and_keeps_written_code(con, both, client):
    swapped = client.put("/api/code/toy-both", json={"code": PG_SNIPPET, "lang": "mysql"})
    assert swapped.json() == {"ok": True, "path": "workspace/sql/9003. Toy Both.sql", "lang": "mysql",
                              "code": MY_SNIPPET, "help": ""}
    body = client.get("/api/problem/toy-both").json()
    assert (body["lang"], body["langs"], body["code"]) == ("mysql", ["postgresql", "mysql"], MY_SNIPPET.rstrip("\n"))
    back = client.put("/api/code/toy-both", json={"code": body["code"] + "\n  ", "lang": "postgresql"}).json()
    assert (back["lang"], back["code"]) == ("postgresql", PG_SNIPPET)          # spaces around a snippet do not count
    written = "select region, sum(amount) as total from Sales group by region"
    kept = client.put("/api/code/toy-both", json={"code": written, "lang": "mysql"}).json()
    assert (kept["lang"], kept["code"]) == ("mysql", written)
    assert (files.read_lang(both), files.read_code(both)) == ("mysql", written)
    same = client.put("/api/code/toy-both", json={"code": MY_SNIPPET}).json()  # no switch: a snippet is just code
    assert (same["lang"], same["code"]) == ("mysql", MY_SNIPPET)
    fresh = client.get("/api/problem/toy-both").json()
    assert fresh["code"] == MY_SNIPPET.rstrip("\n")


def test_a_dialect_that_cannot_be_written_here_is_refused(con, both, client):
    for slug, lang in (("toy-both", "oracle"), ("toy-totals", "mssql"), ("toy-sum", "mysql")):
        for response in (client.put(f"/api/code/{slug}", json={"code": "select 1", "lang": lang}),
                         client.post("/api/run", json={"slug": slug, "code": "select 1", "lang": lang}),
                         client.post("/api/submit", json={"slug": slug, "code": "select 1", "lang": lang})):
            assert response.status_code == 400 and lang in response.json()["error"]
    assert client.put("/api/code/toy-both", json={"code": "select 1", "lang": 5}).status_code == 400
    assert not (config.WORKSPACE / "sql" / "9003. Toy Both.sql").exists()


def test_postgresql_without_a_leetcode_judge_runs_here_and_never_goes_to_leetcode(con, client, attempts, monkeypatch):
    """toy-totals is offered in MySQL only: PostgreSQL saves and runs locally; Run on LeetCode and Submit refuse it
    with a sentence that says to switch to MySQL, before writing the file or reaching LeetCode; MySQL still goes."""
    sent = []
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: sent.append(lang) or dict(SUBMIT_ACCEPTED))
    monkeypatch.setattr(leetcode, "run", lambda *a: sent.append("run") or {})
    calls = fake_postgresql(monkeypatch, table(["region", "total"], [["north", 17], ["south", 5]]))
    body = client.get("/api/problem/toy-totals").json()
    assert (body["lang"], body["langs"], body["local_langs"]) == ("postgresql", ["mysql"], ["postgresql", "mysql"])
    assert body["code"] == PG_SNIPPET
    for refused in (client.post("/api/submit", json={"slug": "toy-totals", "code": "select 1", "lang": "postgresql"}),
                    client.post("/api/run", json={"slug": "toy-totals", "code": "select 1", "where": "leetcode"})):
        assert refused.status_code == 400
        assert refused.json()["error"].startswith("LeetCode has no PostgreSQL judge for this problem")
        assert "switch to MySQL" in refused.json()["error"]
    assert sent == [] and not (config.WORKSPACE / "sql" / "9001. Toy Totals.sql").exists()
    local = client.post("/api/run", json={"slug": "toy-totals", "code": TOY_SQL_GOOD, "lang": "postgresql"}).json()
    assert (local["verdict"], local["lang"], len(calls)) == ("accepted", "postgresql", 1)
    assert calls[0]["schema"] == {}                                            # no schema: built from the example
    saved = client.put("/api/code/toy-totals", json={"code": PG_SNIPPET, "lang": "mysql"}).json()
    assert (saved["lang"], saved["code"]) == ("mysql", MY_SNIPPET)             # the untouched starting line swaps
    assert client.post("/api/submit", json={"slug": "toy-totals", "code": TOY_SQL_GOOD}).json()["lang"] == "mysql"
    assert sent == ["mysql"]


def test_local_runs_go_to_the_runner_of_the_dialect(con, both, attempts, monkeypatch):
    calls = fake_postgresql(monkeypatch, table(["region", "total"], [["north", 17], ["south", 5]]))
    out = judge.run(con, "toy-both", "select region, sum(amount) as total from Sales group by 1 order by 1")
    assert (out["verdict"], out["lang"], out["message"]) == ("accepted", "postgresql", "1 of 1 example passed")
    assert calls == [{"code": "select region, sum(amount) as total from Sales group by 1 order by 1",
                      "case": TOY_SQL_INPUT, "schema": {"sales": {"region": "VARCHAR(10)", "amount": "INT"}}}]
    mysql = judge.run(con, "toy-both", TOY_SQL_GOOD, lang="mysql")             # the SQLite translation, not pgrun
    assert (mysql["verdict"], mysql["lang"], len(calls)) == ("accepted", "mysql", 1)
    assert files.read_lang(both) == "mysql"
    assert [a["detail"]["lang"] for a in attempts] == ["postgresql", "mysql"]


def test_without_postgresql_a_postgresql_run_is_not_judged(con, both, attempts):
    out = judge.run(con, "toy-both", "select 1")                               # config.PG_BIN points at nothing here
    assert out["verdict"] == "unknown" and out["cases"] == [] and attempts == []
    assert "brew install postgresql@18" in out["message"]


def test_postgresql_failures_become_verdicts_and_symptoms(con, both, attempts, monkeypatch):
    fake_postgresql(monkeypatch, table(["region", "total"], [["north", 17]]))
    assert judge.run(con, "toy-both", "select 1")["symptoms"] == ["missing_rows"]
    fake_postgresql(monkeypatch, table(["region", "total"], [["north", "17.00"], ["south", "5.0"]]))
    assert judge.run(con, "toy-both", "select 1")["verdict"] == "accepted"             # numeric scale does not count
    fake_postgresql(monkeypatch, {"error": 'syntax error at or near "selec"\nLINE 1: selec 1\n        ^',
                                  "symptom": "syntax_error"})
    out = judge.run(con, "toy-both", "selec 1")
    assert (out["verdict"], out["symptoms"]) == ("error", ["syntax_error"]) and "LINE 1" in out["cases"][0]["error"]
    fake_postgresql(monkeypatch, {"error": "Time limit: the query was still running after 5 s.", "symptom": "time_limit"})
    assert judge.run(con, "toy-both", "select pg_sleep(9)")["verdict"] == "tle"


def test_a_function_result_takes_the_expected_header(con, both, attempts, monkeypatch):
    """LeetCode's PostgreSQL judge shows what a function returned under the expected header, whatever the function
    names its column; a plain query keeps its own header."""
    fake_postgresql(monkeypatch, {"headers": ["r", "t"], "values": [["north", 17], ["south", 5]], "called": "f(2)"})
    out = judge.run(con, "toy-both", "create function f(n int) ...")
    assert out["verdict"] == "accepted"
    assert out["cases"][0]["got"] == table(["region", "total"], [["north", 17], ["south", 5]])
    fake_postgresql(monkeypatch, {"headers": ["r", "t"], "values": [["north", 17], ["south", 5]]})
    assert judge.run(con, "toy-both", "select 1")["symptoms"] == ["wrong_columns"]


def test_leetcode_gets_the_dialect_of_the_file(con, both, attempts, monkeypatch, client):
    sent = []
    answer = lc_table(["region", "total"], [["north", 17], ["south", 5]])
    monkeypatch.setattr(leetcode, "run", lambda slug, qid, lang, code, data: sent.append(("run", lang)) or {
        "state": "SUCCESS", "status_msg": "Accepted", "code_answer": [answer], "expected_code_answer": [answer],
        "compare_result": "1"})
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: sent.append(("submit", lang)) or dict(SUBMIT_ACCEPTED))
    assert judge.run(con, "toy-both", "select 1", where="leetcode")["verdict"] == "accepted"
    assert judge.submit(con, "toy-both", "select 1", lang="mysql")["lang"] == "mysql"
    assert judge.submit(con, "toy-both", "select 1")["lang"] == "mysql"       # the file says so now
    con.commit()                                                               # the API opens its own connection
    r = client.post("/api/run", json={"slug": "toy-both", "code": "select 1", "where": "leetcode", "lang": "postgresql"})
    assert r.status_code == 200 and r.json()["lang"] == "postgresql"
    assert client.post("/api/submit", json={"slug": "toy-both", "code": "select 1"}).json()["lang"] == "postgresql"
    assert sent == [("run", "postgresql"), ("submit", "mysql"), ("submit", "mysql"), ("run", "postgresql"),
                    ("submit", "postgresql")]


# ───────────────────────── the LeetCode client ─────────────────────────

def test_login_is_read_in_order_and_never_shown(monkeypatch, tmp_path):
    stale, fresh = tmp_path / "cookies.json", tmp_path / "login-last.json"
    stale.write_text(json.dumps({"LEETCODE_SESSION": "expired-" + SECRET, "csrftoken": "c1"}))
    fresh.write_text(json.dumps({"LEETCODE_SESSION": SECRET, "csrftoken": "c2"}))
    monkeypatch.setattr(leetcode, "COOKIE_FILES", (tmp_path / "absent.json", stale, fresh))
    sent = []

    def fake(method, url, headers, cookies, json, timeout):
        sent.append((cookies["LEETCODE_SESSION"], headers["x-csrftoken"]))
        signed_in = cookies["LEETCODE_SESSION"] == SECRET
        return Reply({"data": {"userStatus": {"isSignedIn": signed_in, "username": "ann" if signed_in else ""}}})
    monkeypatch.setattr(leetcode.requests, "request", fake)
    who = leetcode.whoami()
    assert who == {"ok": True, "user": "ann", "why": ""}
    assert sent == [("expired-" + SECRET, "c1"), (SECRET, "c2")]              # the file first, then the last login seen
    assert leetcode.whoami() == who and len(sent) == 2                         # trusted for a while: not asked again
    leetcode._login.clear()
    monkeypatch.setenv("LEETCODE_SESSION", "env-" + SECRET)
    monkeypatch.setenv("LEETCODE_CSRF", "c0")
    leetcode.whoami()
    assert sent[2] == ("env-" + SECRET, "c0")                                  # the environment comes before the files


def test_a_missing_or_expired_login_says_how_to_fix_it(monkeypatch, tmp_path):
    with pytest.raises(leetcode.NotLoggedIn, match="No LeetCode login found.*Chrome.*lc login"):
        leetcode.run("toy-sum", "1", "python3", "code", "[1]")
    stale = tmp_path / "cookies.json"
    stale.write_text(json.dumps({"LEETCODE_SESSION": SECRET, "csrftoken": "c"}))
    monkeypatch.setattr(leetcode, "COOKIE_FILES", (stale,))
    monkeypatch.setattr(leetcode.requests, "request",
                        lambda *a, **k: Reply({"data": {"userStatus": {"isSignedIn": False, "username": ""}}}))
    who = leetcode.whoami()
    assert who["ok"] is False and who["user"] == "" and "expired" in who["why"] and "lc login" in who["why"]
    assert SECRET not in json.dumps(who) and set(who) == {"ok", "user", "why"}
    with pytest.raises(leetcode.NotLoggedIn) as e:
        leetcode.submit("toy-sum", "1", "python3", "code")
    assert SECRET not in str(e.value) and SECRET not in repr(e.value)


def logged_in(monkeypatch, replies: list) -> list:
    """Give the client a checked login and a queue of replies; returns the list the requests are recorded in."""
    leetcode._login.update(cookies={"LEETCODE_SESSION": SECRET, "csrftoken": "csrf"}, user="ann",
                           checked=leetcode.time.time())
    sent = []

    def fake(method, url, headers, cookies, json, timeout):
        sent.append({"method": method, "url": url, "json": json, "referer": headers["Referer"]})
        return replies.pop(0)
    monkeypatch.setattr(leetcode.requests, "request", fake)
    return sent


def test_run_and_submit_post_then_poll(monkeypatch):
    sent = logged_in(monkeypatch, [Reply({"interpret_id": "runcode_1"}), Reply({"state": "PENDING"}),
                                   Reply({"state": "STARTED"}), Reply({"state": "SUCCESS", "status_msg": "Accepted"})])
    assert leetcode.run("toy-sum", "9002", "python3", "code", "[1]\n[2]")["status_msg"] == "Accepted"
    assert sent[0]["url"].endswith("/problems/toy-sum/interpret_solution/") and sent[0]["method"] == "POST"
    assert sent[0]["json"] == {"lang": "python3", "question_id": "9002", "typed_code": "code", "data_input": "[1]\n[2]"}
    assert sent[0]["referer"].endswith("/problems/toy-sum/")
    assert [s["url"].rsplit("/", 3)[1:3] for s in sent[1:]] == [["runcode_1", "check"]] * 3
    sent = logged_in(monkeypatch, [Reply({"submission_id": 77}), Reply({"state": "SUCCESS", "status_msg": "Wrong Answer"})])
    result = leetcode.submit("toy-sum", "9002", "python3", "code")
    assert result["submission_id"] == "77" and sent[0]["url"].endswith("/problems/toy-sum/submit/")
    assert "data_input" not in sent[0]["json"]


def test_requests_keep_their_distance(monkeypatch):
    logged_in(monkeypatch, [Reply({"interpret_id": "r"}), Reply({"state": "SUCCESS"})])
    monkeypatch.setattr(leetcode, "MIN_GAP", 1.5)
    waits = []
    monkeypatch.setattr(leetcode.time, "sleep", waits.append)
    leetcode._last_request[0] = leetcode.time.monotonic()
    leetcode.run("toy-sum", "1", "python3", "code", "[1]")
    assert len(waits) == 2 and all(1.3 < w <= 1.5 for w in waits)


@pytest.mark.parametrize("reply, error, status", [
    (Reply({}, 429), leetcode.Refused, 429),
    (Reply({}, 403), leetcode.Refused, 403),
    (Reply({}, 401), leetcode.NotLoggedIn, None),
    (Reply({}, 500), leetcode.LeetCodeError, None),
    (Reply(None, 200), leetcode.LeetCodeError, None),                          # a browser-check page, not JSON
    (Reply({"error": "too fast"}), leetcode.LeetCodeError, None),              # no interpret_id
])
def test_leetcode_refusals_stop_the_call(monkeypatch, reply, error, status):
    sent = logged_in(monkeypatch, [reply])
    with pytest.raises(error) as e:
        leetcode.run("toy-sum", "1", "python3", "code", "[1]")
    assert len(sent) == 1 and SECRET not in str(e.value)
    assert status is None or e.value.status == status


def test_fetch_question_and_list_slugs(monkeypatch):
    question = {"titleSlug": "toy-sum", "questionId": "9002"}
    sent = logged_in(monkeypatch, [Reply({"data": {"question": question}}), Reply({"data": {"question": None}}),
                                   Reply({"stat_status_pairs": [
                                       {"stat": {"frontend_question_id": 176, "question__title_slug": "b"}},
                                       {"stat": {"frontend_question_id": 175, "question__title_slug": "a"}}]})])
    assert leetcode.fetch_question("toy-sum") == question and leetcode.fetch_question("nope") is None
    assert sent[0]["json"]["variables"] == {"s": "toy-sum"}
    assert all(f in sent[0]["json"]["query"] for f in ("questionFrontendId", "exampleTestcaseList", "metaData", "codeSnippets"))
    assert leetcode.list_slugs("sql") == ["a", "b"] and sent[2]["url"].endswith("/api/problems/database/")


# ───────────────────────── run on LeetCode, submit (mocked) ─────────────────────────

def lc_table(headers: list, values: list) -> str:
    return json.dumps(table(headers, values))


def test_run_on_leetcode_uses_its_comparison_and_keeps_its_expected(con, attempts, monkeypatch):
    con.execute("UPDATE testcase SET expected = '' WHERE slug = 'toy-totals'")
    monkeypatch.setattr(judge, "_statement_expected", lambda problem, inputs: [""] * len(inputs))
    calls = []
    payload = {"state": "SUCCESS", "status_code": 10, "status_msg": "Accepted", "run_success": True,
               "code_answer": [lc_table(["region", "total"], [["north", 17]]), ""],
               "expected_code_answer": [lc_table(["region", "total"], [["north", 17], ["south", 5]]), ""],
               "compare_result": "0", "correct_answer": False}

    def fake_run(slug, qid, lang, code, data_input):
        calls.append((slug, qid, lang, code, data_input))
        return payload
    monkeypatch.setattr(leetcode, "run", fake_run)
    out = judge.run(con, "toy-totals", "select 1", where="leetcode", lang="mysql")
    assert calls == [("toy-totals", "9001", "mysql", "select 1", json.dumps(TOY_SQL_INPUT))]
    assert (out["verdict"], out["where"], out["symptoms"]) == ("wrong", "leetcode", ["missing_rows"])
    assert out["cases"][0]["expected"] == table(["region", "total"], [["north", 17], ["south", 5]])
    assert attempts[0]["origin"] == "run_leetcode"
    kept = con.execute("SELECT expected FROM testcase WHERE slug = 'toy-totals'").fetchone()[0]
    assert json.loads(kept) == table(["region", "total"], [["north", 17], ["south", 5]])
    payload.update(code_answer=payload["expected_code_answer"], compare_result="1", correct_answer=True)
    assert judge.run(con, "toy-totals", "select 1", where="leetcode")["verdict"] == "accepted"


def test_run_on_leetcode_reports_its_errors(con, attempts, monkeypatch):
    error = "You have an error in your SQL syntax; check the manual near 'selec' at line 1"
    monkeypatch.setattr(leetcode, "run", lambda *a: {"state": "SUCCESS", "status_code": 15, "status_msg": "Runtime Error",
                                                     "run_success": False, "runtime_error": error, "full_runtime_error": error})
    out = judge.run(con, "toy-totals", "selec 1", where="leetcode", lang="mysql")
    assert (out["verdict"], out["symptoms"]) == ("error", ["syntax_error"]) and error in out["message"]
    sent = []
    monkeypatch.setattr(leetcode, "run", lambda slug, qid, lang, code, data: sent.append((code, data)) or {
        "state": "SUCCESS", "status_code": 10, "status_msg": "Accepted", "code_answer": ["6", "1", ""],
        "expected_code_answer": ["6", "0", ""], "compare_result": "10"})
    out = judge.run(con, "toy-sum", "class Solution:\n    def solve(self, nums):\n        return 6\n", where="leetcode")
    assert sent[0][0].endswith("Solution.addAll = Solution.solve\n") and sent[0][1] == "[1,2,3]\n[]"
    assert (out["verdict"], out["symptoms"]) == ("wrong", ["wrong_answer", "edge_empty"])
    assert [(c["pass"], c["got"], c["expected"]) for c in out["cases"]] == [(True, "6", "6"), (False, "1", "0")]


SUBMIT_ACCEPTED = {"state": "SUCCESS", "status_code": 10, "status_msg": "Accepted", "total_correct": 14,
                   "total_testcases": 14, "status_runtime": "312 ms", "status_memory": "0B", "submission_id": "1234567"}


@pytest.mark.parametrize("more, verdict, tags", [
    ({}, "accepted", []),
    ({"status_code": 11, "status_msg": "Wrong Answer", "total_correct": 3}, "wrong", ["wrong_answer"]),
    ({"status_code": 14, "status_msg": "Time Limit Exceeded", "last_testcase": "[1,2]"}, "tle", ["time_limit"]),
    ({"status_code": 12, "status_msg": "Memory Limit Exceeded"}, "mle", ["memory_limit"]),
    ({"status_code": 15, "status_msg": "Runtime Error", "full_runtime_error": "IndexError: list index out of range"},
     "error", ["index_error"]),
    ({"status_code": 20, "status_msg": "Compile Error", "full_compile_error": "SyntaxError: invalid syntax"},
     "error", ["syntax_error"]),
    ({"status_code": 13, "status_msg": "Output Limit Exceeded"}, "error", ["runtime_error"]),
    ({"status_code": 16, "status_msg": "Internal Error"}, "unknown", []),
])
def test_submit_maps_leetcodes_status_to_a_verdict(con, attempts, monkeypatch, more, verdict, tags):
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: {**SUBMIT_ACCEPTED, **more})
    out = judge.submit(con, "toy-sum", TOY_PY_GOOD)
    assert set(out) == {"verdict", "lang", "message", "lc_id", "runtime", "memory", "passed", "total", "failed_case",
                        "symptoms", "attempt_id", "trace_id", "mastery", *RECORDED}
    assert (out["verdict"], out["symptoms"], out["lc_id"], out["lang"]) == (verdict, tags, "1234567", "python3")
    assert out["message"].startswith(more.get("status_msg", "Accepted"))
    if verdict == "unknown":
        assert attempts == [] and out["attempt_id"] is None
    else:
        assert (attempts[0]["origin"], attempts[0]["verdict"], attempts[0]["lc_id"]) == ("submit", verdict, "1234567")
        assert attempts[0]["symptoms"] == tags and attempts[0]["code"] == TOY_PY_GOOD
    if verdict == "accepted":
        assert (out["runtime"], out["memory"], out["passed"], out["total"], out["failed_case"]) == ("312 ms", "0B", 14, 14, None)


def test_submit_keeps_the_failing_case_leetcode_shows(con, attempts, monkeypatch):
    shown = {"headers": {"Sales": ["region", "amount"]}, "rows": {"Sales": [["east", 1], ["east", 2]]}}
    wrong = {**SUBMIT_ACCEPTED, "status_code": 11, "status_msg": "Wrong Answer", "total_correct": 9,
             "last_testcase": json.dumps(shown), "code_output": table(["region", "total"], [["east", 6]]),
             "expected_output": lc_table(["region", "total"], [["east", 3]])}
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: wrong)
    out = judge.submit(con, "toy-totals", TOY_SQL_GOOD, lang="mysql")
    assert (out["verdict"], out["passed"], out["total"], out["symptoms"]) == ("wrong", 9, 14, ["inflated_aggregate"])
    assert out["failed_case"] == {"input": shown, "got": table(["region", "total"], [["east", 6]]),
                                  "expected": table(["region", "total"], [["east", 3]])}
    kept = db.rows(con, "SELECT input, expected, source FROM testcase WHERE slug = 'toy-totals' AND kind = 'failed'")
    assert len(kept) == 1 and json.loads(kept[0]["input"]) == shown
    assert json.loads(kept[0]["expected"]) == table(["region", "total"], [["east", 3]])
    judge.submit(con, "toy-totals", TOY_SQL_GOOD)                              # the same case again is not stored twice
    assert con.execute("SELECT COUNT(*) FROM testcase WHERE kind = 'failed'").fetchone()[0] == 1
    rerun = judge.run(con, "toy-totals", TOY_SQL_GOOD)                         # and a local run now checks it too
    assert rerun["verdict"] == "accepted" and rerun["message"] == "2 of 2 cases passed"
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: {
        **SUBMIT_ACCEPTED, "status_code": 11, "status_msg": "Wrong Answer", "last_testcase": "[]", "code_output": "1",
        "expected_output": "0"})
    dsa = judge.submit(con, "toy-sum", TOY_PY_GOOD)
    assert dsa["failed_case"] == {"input": ["[]"], "got": "1", "expected": "0"}
    assert dsa["symptoms"] == ["wrong_answer", "edge_empty"]


# ───────────────────────── the API ─────────────────────────

def test_api_problem_payload(con, client):
    con.execute("INSERT INTO track (id, name) VALUES ('sql', 'SQL')")
    con.executemany("INSERT INTO block (id, track, code, name, short) VALUES (?, 'sql', ?, ?, ?)",
                    [("sql:T1", "T1", "Totals per group", "Totals"), ("sql:T0", "T0", "Rows and columns", "Rows")])
    con.executemany("INSERT INTO block_problem (block_id, slug, role, tier, cue, trap) VALUES (?, 'toy-totals', ?, ?, ?, ?)",
                    [("sql:T1", "primary", "learn", "per region", "count for sum"), ("sql:T0", "requires", "practice", "", "")])
    con.execute("INSERT INTO attempt (id, ts, day, track, slug, origin, verdict, grade, miss, graded, help) VALUES"
                " (40, 5.0, '2026-01-01', 'sql', 'toy-totals', 'submit', 'wrong', 'fail', 'boundary', 1, 'hint')")
    con.execute("INSERT INTO trace (id, attempt_id, created, origin, suspects) VALUES (12, 40, 5.0, 'sql:T1', '[]')")
    con.execute("INSERT INTO prop (id, block_id, pos, kind, text) VALUES ('sql:T1/p2', 'sql:T1', 2, 'trap', 'Sum, not"
                " count.'), ('sql:T0/p1', 'sql:T0', 1, 'axiom', 'A row is a fact.')")
    con.execute("INSERT INTO problem_prop (slug, prop_id, pos) VALUES ('toy-totals', 'sql:T1/p2', 0),"
                " ('toy-totals', 'sql:T0/p1', 1)")
    con.commit()
    body = client.get("/api/problem/toy-totals").json()
    assert set(body) == {"slug", "num", "title", "diff", "premium", "track", "lang", "langs", "local_langs", "url",
                         "content", "code", "path", "examples", "blocks", "attempts", "login", "help", "turns_on",
                         "next"}
    assert (body["help"], body["next"]) == ("", None)                         # no file yet; the last attempt failed
    assert body["turns_on"] == [
        {"id": "sql:T1/p2", "block_id": "sql:T1", "code": "T1", "short": "Totals", "label": "p2", "kind": "trap",
         "text": "Sum, not count.", "href": "#/sql/b/T1/p2"},
        {"id": "sql:T0/p1", "block_id": "sql:T0", "code": "T0", "short": "Rows", "label": "p1", "kind": "axiom",
         "text": "A row is a fact.", "href": "#/sql/b/T0/p1"}]
    assert (body["slug"], body["num"], body["title"], body["diff"], body["premium"]) == ("toy-totals", 9001, "Toy Totals", "E", 0)
    assert (body["track"], body["lang"]) == ("sql", "postgresql")
    assert body["url"] == "https://leetcode.com/problems/toy-totals/"
    assert body["langs"] == ["mysql"]                                          # LeetCode offers it in MySQL only
    assert body["local_langs"] == ["postgresql", "mysql"]                      # PostgreSQL runs here all the same
    assert body["content"] == TOY_SQL_STATEMENT and body["code"] == PG_SNIPPET
    assert body["path"] == "workspace/sql/9001. Toy Totals.sql"
    [example] = body["examples"]
    assert isinstance(example["id"], int) and example["input"] == TOY_SQL_INPUT and example["expected"] == TOY_SQL_EXPECTED
    assert body["blocks"] == {"primary": {"id": "sql:T1", "code": "T1", "short": "Totals", "name": "Totals per group",
                                          "tier": "learn", "cue": "per region", "trap": "count for sum"},
                              "requires": [{"id": "sql:T0", "code": "T0", "short": "Rows", "name": "Rows and columns"}]}
    assert body["attempts"] == [{"id": 40, "ts": 5.0, "origin": "submit", "verdict": "wrong", "trace_id": 12,
                                 "counts": True, "grade": "fail", "miss": "boundary", "graded": True, "help": "hint"}]
    assert body["login"] == {"ok": True, "user": "tester", "why": ""}
    unlabelled = client.get("/api/problem/toy-sum").json()
    assert unlabelled["blocks"] == {"primary": None, "requires": []} and unlabelled["lang"] == "python3"
    assert unlabelled["langs"] == unlabelled["local_langs"] == ["python3"]
    assert [e["input"] for e in unlabelled["examples"]] == [["[1,2,3]"], ["[]"]]
    stored = db.connect(config.DB_PATH)                                        # the first use was committed
    assert stored.execute("SELECT COUNT(*) FROM testcase WHERE expected != ''").fetchone()[0] == 3
    stored.close()


def test_api_code_is_saved_and_served(con, client):
    saved = client.put("/api/code/toy-totals", json={"code": TOY_SQL_GOOD})   # a new file: the default, PostgreSQL
    assert saved.status_code == 200 and saved.json() == {"ok": True, "path": "workspace/sql/9001. Toy Totals.sql",
                                                         "lang": "postgresql", "code": TOY_SQL_GOOD, "help": ""}
    assert client.get("/api/problem/toy-totals").json()["code"] == TOY_SQL_GOOD
    assert client.put("/api/code/toy-totals", json={"code": 5}).status_code == 400
    assert client.put("/api/code/no-such-problem", json={"code": "x"}).status_code == 404


def test_api_run_locally(con, client, attempts):
    r = client.post("/api/run", json={"slug": "toy-totals", "code": "select region, 1 as total from Sales",
                                      "where": "local", "lang": "mysql"})
    body = r.json()
    assert r.status_code == 200 and body["verdict"] == "wrong" and body["where"] == "local"
    assert body["symptoms"] == ["missing_rows", "extra_rows"]                  # no row with north's or south's total
    assert (body["attempt_id"], body["trace_id"]) == (41, 13) and body["mastery"][0]["was"] == "shaky"
    good = client.post("/api/run", json={"slug": "toy-totals", "code": TOY_SQL_GOOD}).json()        # where: local
    assert (good["verdict"], good["trace_id"], good["message"]) == ("accepted", None, "1 of 1 example passed")
    py = client.post("/api/run", json={"slug": "toy-sum", "code": TOY_PY_GOOD, "where": "local"}).json()
    assert py["verdict"] == "accepted" and [c["got"] for c in py["cases"]] == ["6", "0"]
    assert [a["origin"] for a in attempts] == ["run_local"] * 3


def test_api_errors_are_sentences_with_a_status(con, client, monkeypatch):
    def check(response, status):
        assert response.status_code == status and set(response.json()) == {"error"} and response.json()["error"]
    check(client.post("/api/run", json={"slug": "toy-totals"}), 400)
    check(client.post("/api/run", json={"slug": "toy-totals", "code": "select 1", "where": "moon"}), 400)
    check(client.post("/api/run", content=b"not json"), 400)
    check(client.post("/api/run", json={"slug": "no-such-problem", "code": "select 1"}), 404)
    check(client.post("/api/submit", json={"code": "select 1"}), 400)
    check(client.post("/api/submit", json={"slug": "toy-totals", "code": "select 1"}), 400)       # PostgreSQL: no judge
    check(client.post("/api/submit", json={"slug": "toy-totals", "code": "select 1", "lang": "mysql"}), 401)  # no login
    assert "lc login" in client.post("/api/submit", json={"slug": "toy-totals", "code": "select 1"}).json()["error"]
    check(client.post("/api/run", json={"slug": "toy-totals", "code": "select 1", "where": "leetcode"}), 401)

    def refuse(status):
        def raises(*args):
            raise leetcode.Refused(status)
        return raises
    monkeypatch.setattr(leetcode, "submit", refuse(429))
    check(client.post("/api/submit", json={"slug": "toy-totals", "code": "select 1"}), 429)
    monkeypatch.setattr(leetcode, "run", refuse(403))
    check(client.post("/api/run", json={"slug": "toy-totals", "code": "select 1", "where": "leetcode"}), 403)
    asked = []
    monkeypatch.setattr(leetcode, "fetch_question", lambda slug: asked.append(slug))
    check(client.get("/api/problem/no-such-problem"), 404)
    check(client.get("/api/problem/Not%20A%20Slug"), 404)
    assert asked == ["no-such-problem"]                                        # only something slug-shaped is looked up


def test_api_submit(con, client, attempts, monkeypatch):
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: dict(SUBMIT_ACCEPTED))
    r = client.post("/api/submit", json={"slug": "toy-totals", "code": TOY_SQL_GOOD, "lang": "mysql"})
    assert r.status_code == 200
    assert r.json() == {"verdict": "accepted", "lang": "mysql", "message": "Accepted", "lc_id": "1234567",
                        "runtime": "312 ms", "memory": "0B", "passed": 14, "total": 14, "failed_case": None,
                        "symptoms": [], "attempt_id": 41, "trace_id": None, "mastery": [],
                        "grade": "", "miss": "", "graded": False, "counts": True, "help": "", "next": None}
    assert client.get("/api/problem/toy-totals").json()["code"] == TOY_SQL_GOOD


def test_api_fetches_an_unknown_problem_once(con, client, monkeypatch):
    asked = []
    question = {"questionId": "9100", "questionFrontendId": "9100", "title": "Toy Fetched", "titleSlug": "toy-fetched",
                "content": TOY_SQL_STATEMENT, "isPaidOnly": False, "difficulty": "Medium", "categoryTitle": "Database",
                "exampleTestcaseList": [json.dumps(TOY_SQL_INPUT)], "metaData": "{}",
                "codeSnippets": [{"langSlug": "mysql", "code": "# start here\n"}]}
    monkeypatch.setattr(leetcode, "fetch_question", lambda slug: asked.append(slug) or question)
    first = client.get("/api/problem/toy-fetched")
    assert first.status_code == 200 and first.json()["title"] == "Toy Fetched" and first.json()["diff"] == "M"
    assert first.json()["examples"][0]["expected"] == TOY_SQL_EXPECTED and first.json()["code"] == PG_SNIPPET
    assert (first.json()["langs"], first.json()["local_langs"]) == (["mysql"], ["postgresql", "mysql"])
    assert client.get("/api/problem/toy-fetched").status_code == 200 and asked == ["toy-fetched"]
    monkeypatch.setattr(leetcode, "fetch_question", lambda slug: {**question, "titleSlug": "a-shell-one", "categoryTitle": "Shell"})
    assert client.get("/api/problem/a-shell-one").status_code == 404


def test_api_manual_attempt(con, client, attempts):
    r = client.post("/api/attempt", json={"slug": "toy-totals", "verdict": "wrong", "minutes": 12, "note": "forgot the group"})
    assert r.status_code == 200 and set(r.json()) == {"attempt_id", "trace_id", "mastery", *RECORDED}
    assert r.json()["trace_id"] == 13
    assert attempts == [{"slug": "toy-totals", "origin": "manual", "verdict": "wrong", "minutes": 12.0, "code": "",
                         "symptoms": [], "detail": {"note": "forgot the group"}, "lc_id": "", "help": "", "grade": "",
                         "miss": ""}]
    assert client.post("/api/attempt", json={"slug": "toy-totals", "verdict": "tle"}).status_code == 400
    assert client.post("/api/attempt", json={"slug": "toy-totals", "verdict": "wrong", "minutes": "x"}).status_code == 400
    assert client.post("/api/attempt", json={"slug": "no-such-problem", "verdict": "accepted"}).status_code == 404


# ───────────────────────── grades: help, the manual log, the next problem ─────────────────────────

def test_the_sittings_help_is_a_header_line_of_the_file(con, both):
    assert files.read_help(both) == "" and files.write_help(both, "") is None
    assert not files.path_for(both).exists()                                   # nothing is created to record nothing
    files.write_help(both, "hint")                                             # a file is made to record a hint
    text = files.path_for(both).read_text()
    assert text.startswith("-- @lc slug=toy-both\n-- @lc lang=postgresql\n-- @lc help=hint\n-- 9003. Toy Both")
    assert files.read_help(both) == "hint" and files.read_code(both) == PG_SNIPPET.rstrip("\n")
    files.write_code(both, "select 2", "mysql")                                # a save keeps the line
    files.write_help(both, "solution")
    assert files.read_help(both) == "solution" and files.read_lang(both) == "mysql"
    files.write_help(both, "")
    assert "@lc help" not in files.path_for(both).read_text() and files.read_code(both) == "select 2"
    dsa = judge.get_problem(con, "toy-sum")
    files.write_help(dsa, "hint")
    assert "# @lc help=hint\n" in files.path_for(dsa).read_text() and files.read_help(dsa) == "hint"
    with pytest.raises(ValueError):
        files.write_help(dsa, "peeked")


def test_help_travels_with_every_attempt_and_an_accepted_solve_ends_the_sitting(con, both, client, attempts,
                                                                               monkeypatch):
    saved = client.put("/api/code/toy-both", json={"code": "select 1", "help": "hint"}).json()  # a hint was opened
    assert saved["help"] == "hint" and client.get("/api/problem/toy-both").json()["help"] == "hint"
    assert client.put("/api/code/toy-both", json={"code": "select 1", "help": "peeked"}).status_code == 400
    run = client.post("/api/run", json={"slug": "toy-both", "code": "selec", "lang": "mysql"}).json()  # no help sent
    assert (run["verdict"], run["help"], run["next"]) == ("error", "hint", None)
    assert attempts[-1]["help"] == "hint" and attempts[-1]["detail"]["help"] == "hint"
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: dict(SUBMIT_ACCEPTED))
    done = client.post("/api/submit", json={"slug": "toy-both", "code": TOY_SQL_GOOD, "help": "hint"}).json()
    assert (done["verdict"], done["counts"], done["help"]) == ("accepted", True, "")   # the sitting is over
    assert attempts[-1]["help"] == "hint" and files.read_help(both) == ""
    again = client.post("/api/run", json={"slug": "toy-both", "code": TOY_SQL_GOOD, "help": "hint"}).json()
    assert (again["verdict"], again["counts"], again["help"]) == ("accepted", False, "hint")   # a run does not end it


def test_a_manual_log_takes_a_grade_and_derives_the_verdict_from_it(con, client, attempts):
    r = client.post("/api/attempt", json={"slug": "toy-totals", "grade": "fail", "miss": "idea", "minutes": 20})
    assert r.status_code == 200 and r.json()["counts"] is True
    assert (attempts[-1]["verdict"], attempts[-1]["grade"], attempts[-1]["miss"]) == ("wrong", "fail", "idea")
    assert attempts[-1]["detail"] == {"note": "", "grade": "fail", "miss": "idea"}
    client.post("/api/attempt", json={"slug": "toy-totals", "grade": "hint", "help": "hint"})
    assert (attempts[-1]["verdict"], attempts[-1]["grade"], attempts[-1]["help"]) == ("accepted", "hint", "hint")
    for bad in ({"grade": "great"}, {"grade": "clean", "miss": "idea"}, {"grade": "fail", "miss": "luck"},
                {"miss": "idea", "verdict": "wrong"}, {"grade": 3}, {"grade": "hint", "help": "peeked"}, {}):
        response = client.post("/api/attempt", json={"slug": "toy-totals", **bad})
        assert response.status_code == 400 and response.json()["error"], bad


def test_the_engine_gets_grade_and_help_only_when_it_takes_them(con, monkeypatch):
    seen = []

    def older(con, *, slug, origin, verdict, code="", minutes=0, symptoms=None, detail=None, lc_id="", ts=None,
              counts=None):
        seen.append({"verdict": verdict, "detail": detail})
        con.execute("INSERT INTO attempt (ts, day, track, slug, origin, verdict, counts, detail) VALUES"
                    " (1.0, '2026-01-01', 'sql', ?, ?, ?, 1, '{}')", (slug, origin, verdict))
        return {"attempt_id": con.execute("SELECT MAX(id) FROM attempt").fetchone()[0], "trace_id": None, "mastery": []}
    monkeypatch.setattr(engine, "record_attempt", older)
    out = judge.log(con, "toy-totals", grade="hint", help="hint")
    assert seen == [{"verdict": "accepted", "detail": {"note": "", "grade": "hint", "miss": "", "help": "hint"}}]
    assert (out["grade"], out["graded"], out["counts"]) == ("", False, True)   # not stored until the engine can

    def newer(con, **kw):
        seen.append(kw)
        con.execute("INSERT INTO attempt (ts, day, track, slug, origin, verdict, counts, grade, miss, graded, help)"
                    " VALUES (2.0, '2026-01-01', 'sql', ?, ?, ?, 1, ?, ?, 1, ?)",
                    (kw["slug"], kw["origin"], kw["verdict"], kw["grade"], kw["miss"], kw["help"]))
        return {"attempt_id": con.execute("SELECT MAX(id) FROM attempt").fetchone()[0], "trace_id": None, "mastery": []}
    monkeypatch.setattr(engine, "record_attempt", newer)
    out = judge.log(con, "toy-totals", grade="self_fixed", miss="boundary")
    assert (seen[-1]["grade"], seen[-1]["miss"], seen[-1]["help"]) == ("self_fixed", "boundary", "")
    assert (out["grade"], out["miss"], out["graded"]) == ("self_fixed", "boundary", True)   # read back from the row


def _toy_track(con) -> None:
    """A track with two blocks on a roadmap: T1 (learn toy-totals and toy-l2, practice toy-p1, cold toy-c1) is
    needed by T2 (learn toy-n1)."""
    con.execute("INSERT INTO track (id, name) VALUES ('sql', 'SQL')")
    con.executemany("INSERT INTO block (id, track, code, name, short, level, pos) VALUES (?, 'sql', ?, ?, ?, ?, ?)",
                    [("sql:T1", "T1", "Totals", "Totals", 0, 1), ("sql:T2", "T2", "Next", "Next one", 1, 2)])
    con.execute("INSERT INTO edge (src, dst, kind) VALUES ('sql:T1', 'sql:T2', 'needs')")
    for slug, block, tier, pos in (("toy-totals", "sql:T1", "learn", 0), ("toy-l2", "sql:T1", "learn", 1),
                                   ("toy-p1", "sql:T1", "practice", 2), ("toy-c1", "sql:T1", "cold", 3),
                                   ("toy-n1", "sql:T2", "learn", 0)):
        if slug != "toy-totals":
            add_problem(con, slug, "sql", 9100 + pos, slug.title(), "", {}, [], [])
        con.execute("INSERT INTO block_problem (block_id, slug, role, tier, pos) VALUES (?, ?, 'primary', ?, ?)",
                    (block, slug, tier, pos))
    con.commit()


def _solved(con, *slugs: str) -> None:
    for k, slug in enumerate(slugs):
        con.execute("INSERT INTO attempt (ts, day, track, slug, origin, verdict, counts) VALUES (?, '2026-01-01', 'sql',"
                    " ?, 'submit', 'accepted', 1)", (10.0 + k, slug))
    con.commit()


def test_the_next_problem_is_the_blocks_next_one_then_the_roadmaps(con):
    _toy_track(con)
    _solved(con, "toy-totals")                                                 # as after its accepted attempt
    p = judge.get_problem(con, "toy-totals")
    first = judge.next_problem(con, p)
    assert (first["slug"], first["block"]) == ("toy-l2", "T1") and "next learn problem of T1" in first["why"]
    _solved(con, "toy-l2")
    assert judge.next_problem(con, p)["slug"] == "toy-p1"                      # learn first, then practice; never cold
    _solved(con, "toy-p1")
    road = judge.next_problem(con, p)
    assert (road["slug"], road["block"], road["num"]) == ("toy-n1", "T2", 9100)
    assert road["why"].startswith("It is the next step on your path: T2")
    _solved(con, "toy-n1")
    assert judge.next_problem(con, p) is None


def test_grades_end_to_end_with_the_engine(con, monkeypatch):
    """No stub: the engine stores the grade, the help and whether it was the learner's; the grade route changes it."""
    if "grade" not in inspect.signature(engine.record_attempt).parameters:
        pytest.skip("engine.record_attempt does not take grades yet")
    from blocks.api import grades as grades_api
    _toy_track(con)
    monkeypatch.setattr(leetcode, "whoami", lambda: {"ok": True, "user": "tester", "why": ""})
    app = TestClient(Starlette(routes=problems_api.routes + grades_api.routes))
    wrong = app.post("/api/run", json={"slug": "toy-totals", "code": "select region from Sales", "lang": "mysql",
                                       "help": "hint"}).json()
    assert (wrong["verdict"], wrong["counts"], wrong["grade"], wrong["graded"], wrong["help"]) == \
        ("wrong", True, "fail", False, "hint")                                # derived: the app's reading
    latest = app.get("/api/problem/toy-totals").json()["attempts"][0]
    assert (latest["grade"], latest["graded"], latest["help"], latest["counts"]) == ("fail", False, "hint", True)
    changed = app.post(f"/api/attempt/{wrong['attempt_id']}/grade", json={"grade": "fail", "miss": "code"})
    assert changed.status_code == 200 and changed.json()["attempt"]["miss"] == "code"
    logged = app.post("/api/attempt", json={"slug": "toy-totals", "grade": "hint", "help": "hint", "minutes": 9}).json()
    assert (logged["grade"], logged["graded"], logged["counts"], logged["help"]) == ("hint", True, True, "")
    assert logged["next"]["slug"] == "toy-l2"
    stored = con.execute("SELECT verdict, grade, help, graded FROM attempt WHERE id = ?", (logged["attempt_id"],))
    assert tuple(stored.fetchone()) == ("accepted", "hint", "hint", 1)


def test_an_accepted_solve_names_the_next_problem(con, client, attempts, monkeypatch):
    _toy_track(con)
    monkeypatch.setattr(leetcode, "submit", lambda slug, qid, lang, code: dict(SUBMIT_ACCEPTED))
    done = client.post("/api/submit", json={"slug": "toy-totals", "code": TOY_SQL_GOOD, "lang": "mysql"}).json()
    assert done["next"]["slug"] == "toy-l2"
    logged = client.post("/api/attempt", json={"slug": "toy-totals", "grade": "fail"}).json()
    assert logged["next"] is None                                              # not solved: no next step
    _solved(con, "toy-totals")
    assert client.get("/api/problem/toy-totals").json()["next"]["slug"] == "toy-l2"


@pytest.mark.parametrize("message, tag", [
    ("IndexError: list index out of range", "index_error"),
    ("Traceback (most recent call last):\nKeyError: 3", "key_error"),
    ("RecursionError: maximum recursion depth exceeded in comparison", "recursion_depth"),
    ("SyntaxError: invalid syntax", "syntax_error"),
    ("ZeroDivisionError: division by zero", "runtime_error"),
])
def test_python_errors_name_their_symptom(message, tag):
    assert judge._dsa_error_tag(message) == tag


def test_wrong_on_large_needs_small_passes_and_only_larger_failures():
    stored = [{"input": "[1]"}, {"input": "[1,2,3,4,5,6]"}]
    assert judge._fails_only_large(stored, [{"pass": True}, {"pass": False}])
    assert not judge._fails_only_large(stored, [{"pass": False}, {"pass": True}])
    assert not judge._fails_only_large(stored, [{"pass": False}, {"pass": False}])
