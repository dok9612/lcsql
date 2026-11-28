"""blocks/pgrun.py: PostgreSQL code run on a real PostgreSQL, on a cluster of these tests' own.

The cluster is created for this module in a temporary directory, on a free port (never data/pg, and never port 5432,
5441 or 5442), and stopped and removed at the end. Tests that need it are skipped, with the reason, when the
PostgreSQL binaries (config.PG_BIN) are absent; the others (type mapping, comparison, messages) always run. Real
problems are copied from data/blocks.db (their statements never appear in this file) and skipped when it is absent.
No test reaches the network.
"""
from __future__ import annotations

import json
import shutil
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # `uv run pytest` does not put the repository on the path

from blocks import config, db, engine, files, judge, leetcode, pgrun  # noqa: E402

SHARED_DB = Path(__file__).resolve().parent.parent / "data" / "blocks.db"
NOT_OURS = {5432, 5441, 5442}           # the machine's server, the curriculum authors' cluster, the app's own


def table(headers: list, values: list) -> dict:
    return {"headers": headers, "values": values}


def free_port() -> int:
    while True:
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        if port not in NOT_OURS:
            return port


# ───────────────────────── fixtures ─────────────────────────

@pytest.fixture(scope="module")
def cluster(tmp_path_factory):
    """A PostgreSQL cluster for this module: initdb, start, provision through pgrun itself; stopped and removed
    afterwards, whatever the tests did."""
    if not (Path(config.PG_BIN) / "initdb").is_file():
        pytest.skip(f"PostgreSQL is not installed here ({config.PG_BIN} has no initdb); `brew install postgresql@18`")
    base = tmp_path_factory.mktemp("pgrun")
    with pytest.MonkeyPatch.context() as mp:
        mp.setattr(config, "PG_DIR", base / "pg")
        mp.setattr(config, "PG_PORT", free_port())
        assert config.PG_DIR != Path(config.DATA) / "pg" and config.PG_PORT not in NOT_OURS
        try:
            pgrun.ensure_running()
            yield base / "pg"
        finally:
            pgrun.stop()
    shutil.rmtree(base, ignore_errors=True)


@pytest.fixture
def isolated(monkeypatch, tmp_path):
    """No network, a temporary workspace."""
    def no_network(*args, **kwargs):
        raise AssertionError("a test tried to reach the network")
    monkeypatch.setattr(leetcode.requests, "request", no_network)
    monkeypatch.setattr(config, "WORKSPACE", tmp_path / "workspace")


@pytest.fixture
def con(tmp_path, monkeypatch, isolated):
    path = tmp_path / "test.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    con = db.connect(path)
    yield con
    con.close()


@pytest.fixture
def attempts(monkeypatch):
    """engine.record_attempt replaced: the keyword arguments of every call."""
    calls = []

    def fake(con, **kw):
        calls.append(kw)
        return {"attempt_id": 40 + len(calls), "trace_id": None if kw["verdict"] == "accepted" else 13, "mastery": []}
    monkeypatch.setattr(engine, "record_attempt", fake)
    return calls


def copy_real(con, slug: str) -> dict:
    """One real problem and its example inputs from the shared database, as freshly imported (no expected outputs
    yet: the judge parses them from the statement). Skips the test when the shared database is not there."""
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
    return judge.get_problem(con, slug)


def leftover_schemas() -> list[str]:
    with pgrun._connect(pgrun.ROLE, autocommit=True) as conn:
        return [r[0] for r in conn.execute("SELECT nspname FROM pg_namespace WHERE nspname LIKE 'run%'").fetchall()]


SHOP = {"headers": {"Orders": ["id", "customerName", "amount"]},
        "rows": {"Orders": [[1, "Ann", 10], [2, "Bob", 5], [3, "Ann", 7]]}}
SHOP_TYPES = {"orders": {"id": "INT", "customername": "VARCHAR(10)", "amount": "INT"}}


# ───────────────────────── types (no server needed) ─────────────────────────

@pytest.mark.parametrize("declared, mapped", [
    ("INT", "integer"), ("int(11)", "integer"), ("INT UNSIGNED", "integer"), ("MEDIUMINT", "integer"),
    ("TINYINT(1)", "smallint"), ("SMALLINT", "smallint"), ("BIGINT", "bigint"), ("YEAR", "integer"),
    ("DECIMAL(5,2)", "numeric(5, 2)"), ("decimal(10, 0)", "numeric(10, 0)"), ("NUMERIC", "numeric"),
    ("DECIMAL", "numeric"), ("FLOAT", "double precision"), ("DOUBLE", "double precision"),
    ("FLOAT(2, 1)", "numeric(2, 1)"), ("VARCHAR(255)", "varchar(255)"), ("CHAR(1)", "char(1)"), ("CHAR", "char(1)"),
    ("TEXT", "text"), ("ENUM('a', 'b')", "text"), ("DATE", "date"), ("DATETIME", "timestamp"),
    ("TIMESTAMP", "timestamp"), ("TIME", "time"), ("BOOLEAN", "boolean"), ("BOOL", "boolean"),
    ("double precision", "double precision"), ("GEOMETRY", None), ("", None), (None, None),
])
def test_mysql_types_map_to_postgresql(declared, mapped):
    assert pgrun.pg_type(declared) == mapped


def test_a_column_without_a_type_gets_one_from_its_values():
    assert [pgrun.infer_type(v) for v in ([1, 2, None], [1, 3_000_000_000], [1, 2.5], ["2020-01-02", None],
                                          ["2020-01-02 10:00:00"], ["10:30"], [True, False], ["a", 1], [None], [])] \
        == ["integer", "bigint", "numeric", "date", "timestamp", "time", "boolean", "text", "text", "text"]


def test_column_types_prefer_leetcodes_own_postgresql_ddl():
    meta = {"database_schema": {"Cinema": {"seat_id": "INT", "free": "BOOLEAN"}, "Movie": {"rating": "FLOAT(2, 1)"}},
            "postgresql": ["Create table If Not Exists Cinema (seat_id int, free int)\n",
                           "Create table If Not Exists Movie (rating NUMERIC(3, 1), status VARCHAR(30) CHECK "
                           "(status IN ('a', 'b')))"]}
    assert pgrun.column_types(meta) == {"cinema": {"seat_id": "integer", "free": "integer"},
                                        "movie": {"rating": "numeric(3, 1)", "status": "varchar(30)"}}
    assert pgrun.column_types({"database_schema": {"T": {"A": "DATE"}}}) == {"t": {"a": "DATE"}}
    assert pgrun.column_types(None) == {} and pgrun.column_types({"postgresql": "not a list"}) == {}


def test_results_compare_like_leetcode():
    expected = table(["Name", "ratio", "day"], [["a", "1.5", "2019-01-01"], ["b", None, "2019-01-02"]])
    assert pgrun.results_match(table(["name", "RATIO", "day"], [["b", None, "2019-01-02"], ["a", "1.50", "2019-01-01"]]),
                               expected)                                   # any order, header case, numeric scale
    assert not pgrun.results_match(table(["name", "ratio", "day"], [["a", "1.50", "2019-01-01"], ["b", None, "2019-01-03"]]),
                                   expected)
    assert not pgrun.results_match(table(["name", "ratio", "day"], [["b", None, "2019-01-02"], ["a", 1.5, "2019-01-01"]]),
                                   expected, ordered=True)
    # PostgreSQL has booleans; the expected tables print them as 1 / 0 or true / false
    assert pgrun.results_match(table(["id", "free"], [[1, True], [2, False]]), table(["id", "free"], [["1", "1"], ["2", "0"]]))
    assert pgrun.results_match(table(["id", "ok"], [[1, True]]), table(["id", "ok"], [["1", "true"]]))
    assert not pgrun.results_match(table(["id", "ok"], [[1, False]]), table(["id", "ok"], [["1", "1"]]))
    assert pgrun.symptoms(table(["id", "ok"], [[1, False]]), table(["id", "ok"], [["1", "1"]])) == ["wrong_values"]


def test_a_message_keeps_its_first_line_its_position_and_its_hint():
    text = ('ERROR:  column "salary" does not exist\nLINE 2:     select distinct salary from employee\n'
            '                            ^\nDETAIL:  There is a column named "salary" in table "e".\n'
            'HINT:  Perhaps you meant "e.salary".\nQUERY:  (\n    select distinct salary from employee\n  )\n'
            'CONTEXT:  PL/pgSQL function nthhighestsalary(integer) line 3 at RETURN QUERY\n')
    assert pgrun._message(text) == ('column "salary" does not exist\nLINE 2:     select distinct salary from employee\n'
                                    '                            ^\nDETAIL:  There is a column named "salary" in table'
                                    ' "e".\nHINT:  Perhaps you meant "e.salary".')
    assert pgrun._message("ERROR:  division by zero\n") == "division by zero"


def test_without_the_binaries_a_run_says_how_to_install_them(monkeypatch, tmp_path):
    monkeypatch.setattr(config, "PG_BIN", tmp_path / "nothing")
    monkeypatch.setattr(config, "PG_DIR", tmp_path / "pg")
    result = pgrun.run("select 1", SHOP, SHOP_TYPES)
    assert result["symptom"] == "unsupported" and "brew install postgresql@18" in result["error"]
    assert not (tmp_path / "pg").exists()


# ───────────────────────── running (the module's cluster) ─────────────────────────

def test_the_cluster_is_private_and_local(cluster):
    assert (cluster / "PG_VERSION").is_file() and pgrun.status()["running"]
    with pgrun._connect(pgrun.ADMIN, "postgres", autocommit=True) as conn:
        settings = dict(conn.execute("SELECT name, setting FROM pg_settings WHERE name IN"
                                     " ('listen_addresses', 'unix_socket_directories', 'port', 'server_encoding')"))
        role = conn.execute("SELECT rolsuper, rolcreatedb, rolcreaterole FROM pg_roles WHERE rolname = %s",
                            (pgrun.ROLE,)).fetchone()
        locale = conn.execute("SELECT datlocprovider, datlocale FROM pg_database WHERE datname = 'template1'").fetchone()
    assert settings == {"listen_addresses": "127.0.0.1", "unix_socket_directories": "", "port": str(config.PG_PORT),
                        "server_encoding": "UTF8"}
    assert role == (False, False, False) and locale == ("i", "en-US")
    with pytest.raises(Exception):                                     # learner code reaches the scratch database only
        pgrun._connect(pgrun.ROLE, "postgres").close()


def test_a_query_runs_on_the_examples_tables(cluster):
    assert pgrun.run("select customerName, sum(amount) as total from Orders group by 1 order by 1", SHOP, SHOP_TYPES) \
        == table(["customername", "total"], [["Ann", 17], ["Bob", 5]])


def test_values_come_back_in_the_shapes_the_comparison_uses(cluster):
    data = {"headers": {"T": ["i", "big", "d", "f", "v", "c", "day", "at", "t", "e", "b", "y", "n"]},
            "rows": {"T": [[1, 9_000_000_000, 1.5, 0.25, "abcd", "x", "4/1/2006", "2020-01-02 03:04:05", "10:00:00",
                            "a", 1, 2020, None]]}}
    types = {"t": {"i": "INT", "big": "INT", "d": "DECIMAL(5,2)", "f": "FLOAT", "v": "VARCHAR(3)", "c": "CHAR(1)",
                   "day": "DATE", "at": "DATETIME", "t": "TIME", "e": "ENUM('a', 'b')", "b": "BOOLEAN", "y": "YEAR",
                   "n": "INT"}}
    got = pgrun.run("select * from t", data, types)
    assert got == table(["i", "big", "d", "f", "v", "c", "day", "at", "t", "e", "b", "y", "n"],
                        [[1, 9_000_000_000, "1.50", 0.25, "abcd", "x", "2006-04-01", "2020-01-02 03:04:05", "10:00:00",
                          "a", True, 2020, None]])        # INT widened for 9e9, VARCHAR(3) for 'abcd', MySQL's 4/1/2006
    kinds = pgrun.run("select pg_typeof(big)::text a, pg_typeof(v)::text b, pg_typeof(at)::text c, pg_typeof(e)::text d"
                      " from t", data, types)
    assert kinds["values"] == [["bigint", "text", "timestamp without time zone", "text"]]
    shapes = pgrun.run("select round(7 / 2.0, 2) as half, 7 / 2 as int_div, 1.0 / 3 as third, count(*) as n,"
                       " avg(amount) as mean, null as nothing from Orders", SHOP, SHOP_TYPES)
    assert shapes["values"] == [["3.50", 3, "0.33333333333333333333", 3, "7.3333333333333333", None]]
    assert pgrun.results_match(shapes, table(["half", "int_div", "third", "n", "mean", "nothing"],
                                             [["3.5", "3", "0.3333", "3", "7.3333", None]]))


def test_identifiers_work_in_any_case_without_quotes(cluster):
    expected = table(["customerName", "Total"], [["Ann", "17"], ["Bob", "5"]])
    for query in ("SELECT CUSTOMERNAME, SUM(Amount) AS Total FROM ORDERS GROUP BY CustomerName",
                  'select customername, sum("amount") as total from "orders" group by 1'):
        assert pgrun.results_match(pgrun.run(query, SHOP, SHOP_TYPES), expected), query
    quoted = pgrun.run('select "customerName" from Orders', SHOP, SHOP_TYPES)    # as on LeetCode: names are folded
    assert quoted["symptom"] == "runtime_error" and 'column "customerName" does not exist' in quoted["error"]


def test_a_table_the_schema_does_not_declare_keeps_its_column_names(cluster):
    """A problem whose columns change from one case to the next declares no schema; its column names are data the
    answer reports, so they keep their case (the table's name is still folded)."""
    shelves = {"headers": {"Shelves": ["item", "Corner_Shop", "bigMart"]},
               "rows": {"Shelves": [[1, 5, None], [2, None, 7]]}}
    unpivot = ("SELECT s.item, j.key AS shop, j.value::int AS price FROM SHELVES s"
               " CROSS JOIN LATERAL jsonb_each_text(to_jsonb(s) - 'item') AS j WHERE j.value IS NOT NULL ORDER BY 1")
    assert pgrun.run(unpivot, shelves, {}) == table(["item", "shop", "price"],
                                                    [[1, "Corner_Shop", 5], [2, "bigMart", 7]])
    catalog = pgrun.run("SELECT column_name FROM information_schema.columns WHERE table_name = 'shelves'"
                        " ORDER BY ordinal_position", shelves, {})
    assert catalog["values"] == [["item"], ["Corner_Shop"], ["bigMart"]]
    declared = pgrun.run("SELECT column_name FROM information_schema.columns WHERE table_name = 'shelves'"
                         " ORDER BY ordinal_position", shelves, {"shelves": {"item": "INT"}})
    assert declared["values"] == [["item"], ["corner_shop"], ["bigmart"]]   # a declared table folds every name


def test_a_syntax_error_shows_where_it_is(cluster):
    result = pgrun.run("select id,\n  from Orders", SHOP, SHOP_TYPES)
    assert result == {"error": 'syntax error at or near "from"\nLINE 2:   from Orders\n          ^',
                      "symptom": "syntax_error"}
    assert pgrun.run("  -- only a comment\n;", SHOP, SHOP_TYPES)["symptom"] == "syntax_error"


@pytest.mark.parametrize("query, words", [
    ("select nope from Orders", 'column "nope" does not exist'),
    ("select * from Missing", 'relation "missing" does not exist'),
    ("select customerName, count(*) from Orders group by id", "must appear in the GROUP BY clause"),
    ("select round(avg(amount)::float, 2) from Orders", "HINT:  No function matches"),
    ("select amount / 0 from Orders", "division by zero"),
    ("select customerName + 1 from Orders", "operator does not exist"),
    ("select (select id from Orders) as one", "more than one row returned by a subquery"),
    ("select generate_series(1, 20000) as n", "more than 10,000 rows"),
])
def test_a_query_that_fails_at_run_time_is_a_runtime_error(cluster, query, words):
    result = pgrun.run(query, SHOP, SHOP_TYPES)
    assert result["symptom"] == "runtime_error" and words in result["error"], result
    assert "run_" not in result["error"]                               # the scratch schema's name is not shown


def test_a_slow_query_hits_the_time_limit(cluster):
    started = time.monotonic()
    assert pgrun.run("select pg_sleep(5)", SHOP, SHOP_TYPES, timeout=0.5) == {
        "error": "Time limit: the query was still running after 0.5 s.", "symptom": "time_limit"}
    assert time.monotonic() - started < 3
    sneaky = pgrun.run("set statement_timeout = 0; select pg_sleep(20)", SHOP, SHOP_TYPES, timeout=0.5)
    assert sneaky["symptom"] == "time_limit" and time.monotonic() - started < 8     # the watchdog stops it


def test_learner_code_reaches_nothing_else(cluster):
    for query in ("create table public.t (x int)", "copy (select 1) to '/tmp/blocks-pgrun-test'",
                  "select pg_read_file('postgresql.conf')", "create role someone", "set role blocks_admin",
                  "select rolpassword from pg_authid", "alter role blocks_admin password 'x'"):
        result = pgrun.run(query, SHOP, SHOP_TYPES)
        refused = ("permission denied", "must be superuser", "must have privileges")
        assert result["symptom"] == "runtime_error" and any(w in result["error"].lower() for w in refused), (query, result)
    assert not Path("/tmp/blocks-pgrun-test").exists()


def test_an_update_or_delete_shows_the_table_afterwards(cluster):
    assert pgrun.run("update Orders set amount = 0 where customerName = 'Bob'", SHOP, SHOP_TYPES)["values"] == \
        [[1, "Ann", 10], [3, "Ann", 7], [2, "Bob", 0]]
    assert pgrun.run("DELETE FROM orders o USING Orders p WHERE o.customerName = p.customerName AND o.id > p.id",
                     SHOP, SHOP_TYPES)["values"] == [[1, "Ann", 10], [2, "Bob", 5]]


def test_a_function_is_called_with_the_examples_arguments(cluster):
    data = {"headers": {"Orders": ["id", "customerName", "amount"]}, "rows": SHOP["rows"],
            "minAmount": 6, "who": "Ann"}
    function = ("CREATE OR REPLACE FUNCTION bigOrders(who VARCHAR, minAmount INT) RETURNS TABLE (n BIGINT) AS $$\n"
                "BEGIN\n  RETURN QUERY (SELECT count(*) FROM Orders o WHERE o.customerName = who AND o.amount >= minAmount);"
                "\nEND;\n$$ LANGUAGE plpgsql;")
    assert pgrun.run(function, data, SHOP_TYPES) == {"headers": ["n"], "values": [[2]], "called": "bigorders(Ann, 6)"}
    scalar = "CREATE FUNCTION total(N INT) RETURNS INT AS $$ SELECT sum(amount)::int + N FROM Orders $$ LANGUAGE sql;"
    assert pgrun.run(scalar, {**SHOP, "argument": 100}, SHOP_TYPES)["values"] == [[122]]
    broken = function.replace("o.amount >= minAmount", "o.amount >= nope")
    result = pgrun.run(broken, data, SHOP_TYPES)
    assert result["symptom"] == "runtime_error" and result["error"].startswith('column "nope" does not exist')
    assert "CONTEXT" not in result["error"] and "QUERY" not in result["error"]
    assert pgrun.run(function, {**SHOP, "argument": 1}, SHOP_TYPES)["error"].startswith("The function takes 2 arguments")


def test_nothing_is_left_behind_and_concurrent_runs_stay_apart(cluster):
    queries = [(f"select customerName, sum(amount) + {k} as total from Orders group by 1 order by 1", k)
               for k in range(16)] + [("select pg_sleep(0.2), nope from Orders", None), ("selec 1", None)]
    results = {}

    def work(query, k):
        results[query] = (k, pgrun.run(query, SHOP, SHOP_TYPES))
    threads = [threading.Thread(target=work, args=q) for q in queries]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert len(results) == len(queries)
    for query, (k, result) in results.items():
        if k is None:
            assert "error" in result
        else:
            assert result == table(["customername", "total"], [["Ann", 17 + k], ["Bob", 5 + k]])
    assert leftover_schemas() == []


def test_a_stale_pid_file_does_not_stop_the_server_from_starting(cluster):
    pidfile = cluster / "postmaster.pid"
    # a pid that is alive, mentions postgres, but started long after the time the file records: not ours
    impostor = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)", "postgres"])
    try:
        pgrun.stop()
        pidfile.write_text(f"{impostor.pid}\n{cluster}\n1000000000\n{config.PG_PORT}\n")
        assert pgrun.run("select 1 as x", {}) == table(["x"], [[1]])
    finally:
        impostor.kill()
        impostor.wait()
    gone = subprocess.Popen(["/usr/bin/true"])                          # a pid that no longer exists
    gone.wait()
    pgrun.stop()
    pidfile.write_text(f"{gone.pid}\n{cluster}\n{int(time.time())}\n{config.PG_PORT}\n")
    assert pgrun.run("select 2 as x", {}) == table(["x"], [[2]])
    assert pgrun.status()["running"] and leftover_schemas() == []


# ───────────────────────── real problems through the judge ─────────────────────────

REAL_POSTGRESQL = [
    ("combine-two-tables",
     "SELECT p.firstName, p.lastName, a.city, a.state FROM Person p LEFT JOIN Address a ON a.personId = p.personId",
     "SELECT p.firstName, p.lastName, a.city, a.state FROM Person p JOIN Address a ON a.personId = p.personId",
     ["missing_rows"]),
    ("rank-scores",
     "SELECT score, DENSE_RANK() OVER (ORDER BY score DESC) AS rank FROM Scores ORDER BY score DESC",
     "SELECT score, DENSE_RANK() OVER (ORDER BY score DESC) AS rank FROM Scores ORDER BY score",
     ["wrong_order"]),
    ("monthly-transactions-i",
     "SELECT to_char(trans_date, 'YYYY-MM') AS month, country, COUNT(*) AS trans_count,"
     " COUNT(*) FILTER (WHERE state = 'approved') AS approved_count, SUM(amount) AS trans_total_amount,"
     " COALESCE(SUM(amount) FILTER (WHERE state = 'approved'), 0) AS approved_total_amount"
     " FROM Transactions GROUP BY 1, 2",
     "SELECT to_char(trans_date, 'YYYY-MM') AS month, country, COUNT(*) AS trans_count,"
     " COUNT(*) FILTER (WHERE state = 'approved') AS approved_count, SUM(amount) AS trans_total_amount,"
     " SUM(amount) AS approved_total_amount FROM Transactions GROUP BY 1, 2",
     ["inflated_aggregate"]),
    ("queries-quality-and-percentage",
     "SELECT query_name, ROUND(AVG(rating::numeric / position), 2) AS quality,"
     " ROUND(AVG(CASE WHEN rating < 3 THEN 100.0 ELSE 0 END), 2) AS poor_query_percentage"
     " FROM Queries GROUP BY query_name",
     "SELECT query_name, ROUND(AVG(rating / position), 2) AS quality,"                   # integer division
     " ROUND(AVG(CASE WHEN rating < 3 THEN 100.0 ELSE 0 END), 2) AS poor_query_percentage"
     " FROM Queries GROUP BY query_name",
     ["rounding"]),
    ("delete-duplicate-emails",
     "DELETE FROM Person p1 USING Person p2 WHERE p1.email = p2.email AND p1.id > p2.id",
     "DELETE FROM Person WHERE id = 1",
     ["missing_rows", "extra_rows"]),
]


@pytest.mark.parametrize("slug, correct, incorrect, tags", REAL_POSTGRESQL, ids=[r[0] for r in REAL_POSTGRESQL])
def test_real_problems_in_postgresql(cluster, con, attempts, slug, correct, incorrect, tags):
    problem = copy_real(con, slug)
    assert files.default_lang(problem) == "postgresql"
    good = judge.run(con, slug, correct)
    assert (good["verdict"], good["lang"], good["symptoms"]) == ("accepted", "postgresql", []), good
    assert good["cases"] and all(c["pass"] is True and c["error"] == "" for c in good["cases"])
    bad = judge.run(con, slug, incorrect)
    assert (bad["verdict"], bad["symptoms"]) == ("wrong", tags), bad
    assert files.read_lang(problem) == "postgresql" and [a["origin"] for a in attempts] == ["run_local"] * 2
    assert leftover_schemas() == []


def test_a_real_function_problem_in_postgresql(cluster, con, attempts):
    copy_real(con, "nth-highest-salary")
    correct = ("CREATE OR REPLACE FUNCTION NthHighestSalary(N INT) RETURNS TABLE (Salary INT) AS $$\nBEGIN\n"
               "  RETURN QUERY (\n    SELECT (SELECT DISTINCT e.salary FROM Employee e ORDER BY e.salary DESC"
               " LIMIT 1 OFFSET N - 1)\n  );\nEND;\n$$ LANGUAGE plpgsql;")
    good = judge.run(con, "nth-highest-salary", correct)
    assert good["verdict"] == "accepted", good
    shown = good["cases"][0]["got"]
    assert shown["headers"] == good["cases"][0]["expected"]["headers"] and shown["values"] == [[200]]
    wrong = judge.run(con, "nth-highest-salary", correct.replace("OFFSET N - 1", "OFFSET N"))
    assert wrong["verdict"] == "wrong" and wrong["symptoms"] == ["wrong_values"], wrong
    ambiguous = judge.run(con, "nth-highest-salary", correct.replace("e.salary", "salary"))
    assert (ambiguous["verdict"], ambiguous["symptoms"]) == ("error", ["runtime_error"])
    assert 'column reference "salary" is ambiguous' in ambiguous["message"]


def test_a_problem_leetcode_offers_in_mysql_only_runs_in_postgresql_here(cluster, con, attempts):
    """A made-up problem LeetCode offers in MySQL only: its tables are built from the example with the MySQL types
    of its schema, PostgreSQL is the default, and the judge says right or wrong; LeetCode is never asked."""
    statement = ("<p>Total per visitor, by visitor.</p><p><strong>Example 1:</strong></p><pre><strong>Input:</strong>\n"
                 "Visits table:\n+-----+------------+---+\n| who | day        | n |\n+-----+------------+---+\n"
                 "| ann | 2024-01-02 | 2 |\n| bob | 2024-01-03 | 1 |\n| ann | 2024-02-01 | 3 |\n"
                 "+-----+------------+---+\n"
                 "<strong>Output:</strong>\n+-----+-------+\n| who | total |\n+-----+-------+\n| ann | 5     |\n"
                 "| bob | 1     |\n+-----+-------+\n</pre>")
    meta = {"database_schema": {"Visits": {"who": "VARCHAR(5)", "day": "DATE", "n": "INT"}},
            "mysql": ["Create table If Not Exists Visits (who varchar(5), day date, n int)"]}
    example = {"headers": {"Visits": ["who", "day", "n"]},
               "rows": {"Visits": [["ann", "2024-01-02", 2], ["bob", "2024-01-03", 1], ["ann", "2024-02-01", 3]]}}
    con.execute("INSERT INTO problem (slug, track, num, qid, title, diff, content, meta, snippets, source)"
                " VALUES ('toy-visits', 'sql', 9100, '9100', 'Toy Visits', 'E', ?, ?, ?, 'test')",
                (statement, json.dumps(meta), json.dumps([{"langSlug": "mysql", "code": "# MySQL\n"}])))
    con.execute("INSERT INTO testcase (slug, kind, pos, input, source) VALUES ('toy-visits', 'example', 0, ?, 'test')",
                (json.dumps(example),))
    con.commit()
    problem = judge.get_problem(con, "toy-visits")
    assert (files.langs(problem), files.default_lang(problem)) == (["mysql"], "postgresql")
    good = judge.run(con, "toy-visits", "SELECT who, SUM(n) AS total FROM Visits"
                                        " WHERE day >= DATE '2024-01-01' GROUP BY who ORDER BY who")
    assert (good["verdict"], good["lang"]) == ("accepted", "postgresql"), good
    bad = judge.run(con, "toy-visits", "SELECT who, MAX(n) AS total FROM Visits GROUP BY who ORDER BY who")
    assert (bad["verdict"], bad["symptoms"]) == ("wrong", ["wrong_values"]), bad
    with pytest.raises(judge.JudgeError, match="LeetCode has no PostgreSQL judge"):
        judge.submit(con, "toy-visits", "SELECT 1")
    assert leftover_schemas() == []
