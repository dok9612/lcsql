"""The importer: the lc app's test bank, solution files and attempt history, and the sync with LeetCode.

Every source is a small fake tree under tmp_path (config.LC_REPO, config.LC_CACHE); the workspace is a temporary
folder too. Problems are named by made-up slugs.
"""
from __future__ import annotations

import datetime as dt
import json
import sqlite3
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # `uv run pytest` does not put the repository on the path

from blocks import config, db, engine, importer, leetcode  # noqa: E402

PROBLEMS = (("q-one", "sql", 11, "Query One"), ("q-two", "sql", 12, "Query Two"),
            ("a-one", "dsa", 21, "Algo One"), ("a-two", "dsa", 22, "Algo Two"))
T0 = dt.datetime(2026, 3, 1, 9).timestamp()
HOUR = 3600.0
BANK_SOURCE = "An open dataset (Apache-2.0)"

LC_ATTEMPTS = """CREATE TABLE attempts (
    id INTEGER PRIMARY KEY AUTOINCREMENT, ts REAL NOT NULL, day TEXT NOT NULL, track TEXT NOT NULL, slug TEXT NOT NULL,
    tech_id TEXT, mode TEXT NOT NULL, result TEXT NOT NULL, miss TEXT NOT NULL DEFAULT '',
    minutes REAL NOT NULL DEFAULT 0, narrated INTEGER NOT NULL DEFAULT 0, code TEXT NOT NULL DEFAULT '',
    note TEXT NOT NULL DEFAULT '', source TEXT NOT NULL DEFAULT 'app')"""
# (ts, track, slug, mode, result, miss, minutes, code, note, source), deliberately not in time order
LC_ROWS = [
    (T0 + 3 * HOUR, "sql", "q-two", "cold", "fail", "idea", 9.0, "select 2", "", "app"),
    (T0, "sql", "q-one", "learn", "clean", "", 4.0, "select 1", "first", "legacy"),
    (T0 + 1 * HOUR, "dsa", "a-one", "resolve", "hint", "", 0.0, "", "review", "anki"),
    (T0 + 2 * HOUR, "sql", "q-one", "resolve", "self_fixed", "code", 2.0, "", "", "app"),
    (T0 + 4 * HOUR, "dsa", "not-stored", "learn", "clean", "", 0.0, "", "", "app"),
]


@pytest.fixture
def con(tmp_path):
    """A database with four problems and a two-block sql curriculum: S2 needs S1; q-one sits in S1, q-two in S2."""
    con = db.connect(tmp_path / "t.db")
    con.executemany("INSERT INTO problem (slug, track, num, title, content) VALUES (?,?,?,?,'<p>x</p>')", PROBLEMS)
    con.execute("INSERT INTO track (id, name) VALUES ('sql', 'SQL')")
    con.executemany("INSERT INTO block (id, track, code, name) VALUES (?, 'sql', ?, ?)",
                    [("sql:S1", "S1", "One"), ("sql:S2", "S2", "Two")])
    con.execute("INSERT INTO edge (src, dst, kind) VALUES ('sql:S1', 'sql:S2', 'needs')")
    con.executemany("INSERT INTO block_problem (block_id, slug, role) VALUES (?, ?, 'primary')",
                    [("sql:S1", "q-one"), ("sql:S2", "q-two")])
    con.commit()
    engine.rebuild(con)
    yield con
    con.close()


@pytest.fixture
def src(tmp_path, monkeypatch):
    """Empty fake sources and workspace; returns their root."""
    for name, folder in (("LC_REPO", "lc"), ("LC_CACHE", "cache"), ("WORKSPACE", "workspace")):
        (tmp_path / folder).mkdir()
        monkeypatch.setattr(config, name, tmp_path / folder)
    return tmp_path


def _snapshot(root: Path) -> dict[str, bytes]:
    """Every file under a folder with its bytes."""
    return {str(f.relative_to(root)): f.read_bytes() for f in sorted(root.rglob("*")) if f.is_file()}


def _dump(con, *tables: str) -> dict[str, list[tuple]]:
    return {t: [tuple(r) for r in con.execute(f"SELECT * FROM {t} ORDER BY 1, 2")] for t in tables}


def _lc_db(root: Path, rows=LC_ROWS) -> sqlite3.Connection:
    """A fake lc.db in WAL mode, as the lc app keeps it. The returned connection must stay open for the WAL to
    stay on disk: its rows are then partly in lc.db-wal only."""
    (root / "lc" / "data").mkdir(exist_ok=True)
    lc = sqlite3.connect(root / "lc" / "data" / "lc.db")
    lc.execute("PRAGMA journal_mode = WAL")
    lc.execute(LC_ATTEMPTS)
    _lc_insert(lc, rows)
    return lc


def _lc_insert(lc: sqlite3.Connection, rows) -> None:
    lc.executemany("INSERT INTO attempts (ts, day, track, slug, mode, result, miss, minutes, code, note, source)"
                   " VALUES (?, '', ?, ?, ?, ?, ?, ?, ?, ?, ?)", rows)
    lc.commit()


def _state(root: Path, solved: dict) -> None:
    (root / "cache" / "state.json").write_text(json.dumps({"last_slug": "q-one", "solved": solved}))


def _solution(folder: Path, name: str, slug: str | None, body: str = "select 1") -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    comment = "#" if name.endswith(".py") else "--"
    header = f"{comment} @lc slug={slug}\n" if slug else ""
    f = folder / name
    f.write_text(f"{header}{comment} @lc code=start\n{body}\n{comment} @lc code=end\n")
    return f


def _bank(root: Path, slug: str, cases: list, multi: bool = False) -> None:
    folder = root / "lc" / "data" / "testbank"
    folder.mkdir(parents=True, exist_ok=True)
    (folder / f"{slug}.json").write_text(json.dumps(
        {"slug": slug, "id": "1", "source": BANK_SOURCE, "multi_answer": multi, "cases": cases}))


# ───────────────────────── test bank ─────────────────────────

def test_testbank_loads_cases_of_stored_problems(con, src):
    _bank(src, "a-one", [["[1,2]\n3", "[0,1]"], ["[5]\n5", "[0]"], ["[]\n0", "[]"]])
    _bank(src, "a-two", [["1", "true"]], multi=True)
    _bank(src, "not-stored", [["1", "2"]])
    (src / "lc" / "data" / "testbank" / "_index.json").write_text(json.dumps({"problems": 3}))
    before = _snapshot(src / "lc")

    assert importer.import_testbank(con, limit_per_problem=2) == {"problems": 2, "cases": 3, "not_in_problem": 1}

    rows = [tuple(r) for r in con.execute("SELECT slug, kind, pos, input, expected, source FROM testcase"
                                          " ORDER BY slug, pos")]
    assert rows == [("a-one", "bank", 0, "[1,2]\n3", "[0,1]", BANK_SOURCE),
                    ("a-one", "bank", 1, "[5]\n5", "[0]", BANK_SOURCE),
                    ("a-two", "bank", 0, "1", "true", BANK_SOURCE + "; multi_answer")]
    assert _snapshot(src / "lc") == before
    assert not con.in_transaction


def test_testbank_twice_adds_nothing(con, src):
    _bank(src, "a-one", [["1", "2"], ["3", "4"]])
    importer.import_testbank(con)
    stored = _dump(con, "testcase")

    assert importer.import_testbank(con) == {"problems": 1, "cases": 0, "not_in_problem": 0}
    assert _dump(con, "testcase") == stored


def test_testbank_without_a_bank_is_empty(con, src):
    assert importer.import_testbank(con) == {"problems": 0, "cases": 0, "not_in_problem": 0}


# ───────────────────────── solution files ─────────────────────────

def test_solutions_are_copied_unchanged(con, src):
    one = _solution(src / "lc" / "sql", "11. Query One.sql", "q-one", "select 'mine'")
    _solution(src / "lc" / "sql" / "1. a chapter", "12. Query Two.sql", "q-two")
    algo = _solution(src / "lc" / "dsa", "21. Algo One.py", "a-one", "class Solution: pass")
    _solution(src / "lc" / "sql", "99. No Header.sql", None)
    _solution(src / "lc" / "sql", "98. Not Stored.sql", "not-stored")
    _solution(src / "lc" / "sql" / ".attempts", "11. Query One.sql", "q-one", "an old draft")
    before = _snapshot(src / "lc")

    assert importer.import_solutions(con) == {"copied": {"sql": 2, "dsa": 1}, "exists": 0, "no_header": 1,
                                              "not_in_problem": 1}

    assert _snapshot(src / "workspace") == {"sql/11. Query One.sql": one.read_bytes(),
                                            "sql/12. Query Two.sql": before["sql/1. a chapter/12. Query Two.sql"],
                                            "dsa/21. Algo One.py": algo.read_bytes()}
    assert _snapshot(src / "lc") == before


def test_solutions_never_overwrite(con, src):
    _solution(src / "lc" / "sql", "11. Query One.sql", "q-one", "select 'old app'")
    _solution(src / "lc" / "sql", "12. Query Two.sql", "q-two", "select 'old app'")
    _solution(src / "workspace" / "sql", "11. Renamed here.sql", "q-one", "select 'here'")   # same slug, another name
    (src / "workspace" / "sql" / "12. Query Two.sql").write_text("select 'here, no header'")   # same name
    here = _snapshot(src / "workspace")

    assert importer.import_solutions(con) == {"copied": {}, "exists": 2, "no_header": 0, "not_in_problem": 0}
    assert _snapshot(src / "workspace") == here


def test_solutions_twice_copies_nothing(con, src):
    _solution(src / "lc" / "dsa", "21. Algo One.py", "a-one")
    assert importer.import_solutions(con)["copied"] == {"dsa": 1}
    here = _snapshot(src / "workspace")

    assert importer.import_solutions(con) == {"copied": {}, "exists": 1, "no_header": 0, "not_in_problem": 0}
    assert _snapshot(src / "workspace") == here


# ───────────────────────── history ─────────────────────────

@pytest.fixture
def recorded(monkeypatch):
    """The keyword arguments of every engine.record_attempt call, in order; the real one still runs."""
    calls = []
    real = engine.record_attempt

    def spy(con, **kw):
        calls.append(kw)
        return real(con, **kw)

    monkeypatch.setattr(engine, "record_attempt", spy)
    return calls


def test_history_imports_attempts_oldest_first(con, src, recorded):
    lc = _lc_db(src)

    out = importer.import_history(con)

    assert out == {"imported": 4, "by_track": {"sql": {"accepted": 2, "wrong": 1}, "dsa": {"accepted": 1}},
                   "traces": 1, "already": 0, "not_in_problem": 1, "state_only": {"added": 0, "no_time": 0}}
    assert [(c["slug"], c["verdict"], c["ts"]) for c in recorded] == [
        ("q-one", "accepted", T0), ("a-one", "accepted", T0 + HOUR), ("q-one", "accepted", T0 + 2 * HOUR),
        ("q-two", "wrong", T0 + 3 * HOUR)]
    assert all(c["origin"] == "legacy" and "counts" not in c and "symptoms" not in c for c in recorded)
    assert recorded[0]["detail"] == {"legacy": f"lc.db:attempts:q-one@{T0!r}", "result": "clean", "mode": "learn",
                                     "miss": "", "note": "first", "source": "legacy"}
    assert recorded[3]["detail"] | {"legacy": ""} == {"legacy": "", "result": "fail", "mode": "cold", "miss": "idea",
                                                      "note": "", "source": "app"}

    rows = [dict(r) for r in con.execute("SELECT * FROM attempt ORDER BY ts")]
    assert [(r["slug"], r["track"], r["origin"], r["verdict"], r["counts"], r["minutes"], r["code"]) for r in rows] == [
        ("q-one", "sql", "legacy", "accepted", 1, 4.0, "select 1"), ("a-one", "dsa", "legacy", "accepted", 1, 0.0, ""),
        ("q-one", "sql", "legacy", "accepted", 1, 2.0, ""), ("q-two", "sql", "legacy", "wrong", 1, 9.0, "select 2")]
    assert rows[0]["day"] == "2026-03-01" and rows[0]["ts"] == T0
    assert db.jload(rows[2]["detail"], {})["result"] == "self_fixed"
    # mastery moved in order: S1 was proven before the failure on S2 was traced
    assert con.execute("SELECT state FROM mastery WHERE block_id = 'sql:S1'").fetchone()["state"] != "unseen"
    assert con.execute("SELECT origin FROM trace").fetchall()[0]["origin"] == "sql:S2"
    lc.close()


def test_history_twice_changes_nothing(con, src, recorded):
    lc = _lc_db(src)
    _state(src, {"2026-02-27": {"sql": [], "dsa": ["a-two"]}})
    first = importer.import_history(con)
    stored = _dump(con, "attempt", "evidence", "mastery", "trace")
    del recorded[:]

    again = importer.import_history(con)

    assert first["imported"] == 5 and first["already"] == 0
    assert again == {"imported": 0, "by_track": {}, "traces": 0, "already": 5, "not_in_problem": 1,
                     "state_only": {"added": 0, "no_time": 0}}
    assert recorded == []
    assert _dump(con, "attempt", "evidence", "mastery", "trace") == stored
    lc.close()


def test_history_knows_a_row_the_lc_app_reinserted(con, src):
    """The lc app deletes and re-inserts its imported rows: the same attempts come back under new ids."""
    lc = _lc_db(src)
    importer.import_history(con)
    lc.execute("DELETE FROM attempts")
    _lc_insert(lc, LC_ROWS + [(T0 + 5 * HOUR, "dsa", "a-two", "learn", "clean", "", 1.0, "", "", "app")])

    out = importer.import_history(con)

    assert (out["imported"], out["already"], out["by_track"]) == (1, 4, {"dsa": {"accepted": 1}})
    assert con.execute("SELECT COUNT(*) FROM attempt").fetchone()[0] == 5
    lc.close()


def test_history_adds_what_only_state_json_has(con, src, recorded):
    lc = _lc_db(src)
    _state(src, {"2026-02-27": {"sql": [], "dsa": ["a-two", "not-stored-either"]},
                 "2026-03-05": {"sql": ["q-one"], "dsa": ["a-two"]},       # q-one: the lc app has it; a-two: a repeat
                 "someday": {"sql": ["q-two-b"], "dsa": []}})
    con.execute("INSERT INTO problem (slug, track, num, title) VALUES ('q-two-b', 'sql', 13, 'Query Two B')")
    con.commit()

    out = importer.import_history(con)

    noon = dt.datetime(2026, 2, 27, 12).timestamp()
    assert out["state_only"] == {"added": 1, "no_time": 1}
    assert (out["imported"], out["not_in_problem"], out["by_track"]["dsa"]) == (5, 2, {"accepted": 2})
    assert recorded[0] == {"slug": "a-two", "origin": "legacy", "verdict": "accepted", "code": "", "minutes": 0,
                           "ts": noon, "detail": {"legacy": "state.json:solved:a-two@2026-02-27", "day": "2026-02-27",
                                                  "note": "Solved that day; state.json keeps no time of day."}}
    assert [r["day"] for r in con.execute("SELECT day FROM attempt WHERE slug = 'a-two'")] == ["2026-02-27"]
    assert con.execute("SELECT COUNT(*) FROM attempt WHERE slug = 'q-two-b'").fetchone()[0] == 0
    lc.close()


def test_history_leaves_the_sources_untouched(con, src):
    """lc.db is in WAL mode with rows that are only in its -wal so far: they are read, and no byte of lc.db,
    lc.db-wal or lc.db-shm changes, nor does any file appear beside them."""
    lc = _lc_db(src, LC_ROWS[:2])
    _lc_insert(lc, LC_ROWS[2:])
    _state(src, {"2026-02-27": {"dsa": ["a-two"]}})
    before = _snapshot(src / "lc") | _snapshot(src / "cache")
    assert before.keys() == {"data/lc.db", "data/lc.db-wal", "data/lc.db-shm", "state.json"}
    assert len(before["data/lc.db-wal"]) > 0

    assert importer.import_history(con)["imported"] == 5

    assert _snapshot(src / "lc") | _snapshot(src / "cache") == before
    lc.close()


def test_history_without_sources_is_empty(con, src):
    assert importer.import_history(con) == {"imported": 0, "by_track": {}, "traces": 0, "already": 0,
                                            "not_in_problem": 0, "state_only": {"added": 0, "no_time": 0}}


# ───────────────────────── LeetCode ─────────────────────────

def _question(slug: str, category: str = "Database", content: str = "<p>x</p>") -> dict:
    return {"questionId": "900", "questionFrontendId": "90", "title": slug.title(), "titleSlug": slug,
            "content": content, "isPaidOnly": False, "difficulty": "Easy", "categoryTitle": category,
            "exampleTestcaseList": ["{}"], "metaData": "{}", "codeSnippets": []}


class FakeLeetCode:
    """Stands in for blocks.leetcode: answers from memory and logs every call. `fails` maps a slug (or 'list') to
    the error raised when it is asked for."""

    def __init__(self, slugs, log, login_why="", fails=None, unknown=()):
        self.slugs, self.log, self.login_why, self.fails, self.unknown = slugs, log, login_why, fails or {}, unknown

    def whoami(self) -> dict:
        self.log.append(("whoami",))
        return {"ok": not self.login_why, "user": "" if self.login_why else "me", "why": self.login_why}

    def list_slugs(self, category: str) -> list[str]:
        self.log.append(("list", category))
        if "list" in self.fails:
            raise self.fails["list"]
        return list(self.slugs)

    def fetch_question(self, slug: str) -> dict | None:
        self.log.append(("fetch", slug))
        if slug in self.fails:
            raise self.fails[slug]
        return None if slug in self.unknown else _question(slug)


@pytest.fixture
def log(monkeypatch):
    """Every call to the fake client and every pause, in order."""
    log = []
    monkeypatch.setattr(importer.time, "sleep", lambda seconds: log.append(("sleep", seconds)))
    return log


LISTED = ["q-one", "q-two", "q-new", "q-newer"]


def test_sync_fetches_what_is_not_stored_or_has_no_statement(con, log):
    con.execute("UPDATE problem SET content = '' WHERE slug = 'q-two'")
    con.commit()

    out = importer.sync_track(con, "sql", client=FakeLeetCode(LISTED, log))

    assert out == {"listed": 4, "missing": 3, "fetched": 3, "stopped": ""}
    assert log == [("whoami",), ("list", "database"),                      # the problems never stored go first
                   ("sleep", 1.5), ("fetch", "q-new"), ("sleep", 1.5), ("fetch", "q-newer"),
                   ("sleep", 1.5), ("fetch", "q-two")]
    stored = {r["slug"]: (r["track"], r["content"], r["source"]) for r in con.execute("SELECT * FROM problem")}
    assert stored["q-new"] == stored["q-newer"] == stored["q-two"] == ("sql", "<p>x</p>", "leetcode")
    assert stored["q-one"] == ("sql", "<p>x</p>", "")
    assert not con.in_transaction


def test_sync_twice_asks_for_nothing_more(con, log):
    client = FakeLeetCode(LISTED, log)
    importer.sync_track(con, "sql", client=client)
    stored = _dump(con, "problem", "testcase")
    del log[:]

    assert importer.sync_track(con, "sql", client=client) == {"listed": 4, "missing": 0, "fetched": 0, "stopped": ""}
    assert log == [("whoami",), ("list", "database")]
    assert _dump(con, "problem", "testcase") == stored


def test_sync_fetches_at_most_limit(con, log):
    out = importer.sync_track(con, "sql", limit=1, client=FakeLeetCode(LISTED, log))

    assert out == {"listed": 4, "missing": 2, "fetched": 1, "stopped": ""}
    assert [c for c in log if c[0] == "fetch"] == [("fetch", "q-new")]


def test_sync_asks_the_tracks_category(con, log):
    importer.sync_track(con, "dsa", client=FakeLeetCode(["a-one"], log))
    assert ("list", "algorithms") in log


@pytest.mark.parametrize("error, said", [
    (leetcode.Refused(403), "403"), (leetcode.Refused(429), "429"),
    (leetcode.NotLoggedIn("LeetCode did not accept the login."), "did not accept the login"),
    (leetcode.LeetCodeError("Could not reach LeetCode."), "Could not reach")])
def test_sync_stops_at_the_first_refusal(con, log, error, said):
    out = importer.sync_track(con, "sql", client=FakeLeetCode(LISTED, log, fails={"q-newer": error}))

    assert (out["listed"], out["missing"], out["fetched"]) == (4, 2, 1)
    assert said in out["stopped"] and out["stopped"] == str(error)
    assert log[-1] == ("fetch", "q-newer")                                 # nothing was sent after it
    stored = con.execute("SELECT COUNT(*) FROM problem WHERE slug = 'q-new'").fetchone()[0]
    assert stored == 1                                                     # what was fetched before it is kept


def test_sync_stops_when_the_list_is_refused(con, log):
    out = importer.sync_track(con, "sql", client=FakeLeetCode(LISTED, log, fails={"list": leetcode.Refused(429)}))

    assert out == {"listed": 0, "missing": 0, "fetched": 0, "stopped": str(leetcode.Refused(429))}
    assert log == [("whoami",), ("list", "database")]


def test_sync_needs_a_login(con, log):
    out = importer.sync_track(con, "sql", client=FakeLeetCode(LISTED, log, login_why="No LeetCode login found."))

    assert out == {"listed": 0, "missing": 0, "fetched": 0, "stopped": "No LeetCode login found."}
    assert log == [("whoami",)]


def test_sync_skips_a_problem_leetcode_does_not_have(con, log):
    out = importer.sync_track(con, "sql", client=FakeLeetCode(LISTED, log, unknown=("q-new",)))

    assert out == {"listed": 4, "missing": 2, "fetched": 1, "stopped": ""}
    assert con.execute("SELECT COUNT(*) FROM problem WHERE slug = 'q-new'").fetchone()[0] == 0


def test_sync_refuses_an_unknown_track(con, log):
    out = importer.sync_track(con, "math", client=FakeLeetCode(LISTED, log))

    assert out["stopped"].startswith("Unknown track 'math'") and log == []


# ───────────────────────── what LeetCode offers ─────────────────────────

MY_ONLY = [{"langSlug": "mysql", "code": "# mine\n"}]
BOTH = [{"langSlug": "mysql", "code": "# mine\n"}, {"langSlug": "postgresql", "code": "-- pg\n"}]


class OfferingLeetCode(FakeLeetCode):
    """Answers each question with the starting code and metadata given for its slug; a slug not given gets none."""

    def __init__(self, log, offers, **kw):
        super().__init__([], log, **kw)
        self.offers = offers

    def fetch_question(self, slug: str) -> dict | None:
        question = super().fetch_question(slug)
        snippets, meta = self.offers.get(slug, (None, None))
        return {**question, "codeSnippets": snippets, "metaData": json.dumps(meta) if meta is not None else None}


@pytest.fixture
def offered(con):
    """q-one and q-two stored with MySQL only (q-two's tables in MySQL DDL), a-one with Python."""
    con.executemany("UPDATE problem SET snippets = ?, meta = ? WHERE slug = ?",
                    [(json.dumps(MY_ONLY), json.dumps({"mysql": ["create table t (a int)"]}), "q-one"),
                     (json.dumps(MY_ONLY), "{}", "q-two"),
                     (json.dumps([{"langSlug": "python3", "code": "class Solution: ..."}]), "{}", "a-one")])
    con.commit()
    return con


def _stored(con, slug: str) -> tuple:
    snippets, meta = con.execute("SELECT snippets, meta FROM problem WHERE slug = ?", (slug,)).fetchone()
    return json.loads(snippets), json.loads(meta)


def test_refresh_stores_a_dialect_leetcode_now_offers(offered, log):
    pg_meta = {"mysql": ["create table t (a int)"], "postgresql": ["create table t (a int)"]}
    client = OfferingLeetCode(log, {"q-one": (BOTH, pg_meta), "q-two": (MY_ONLY, {})})

    out = importer.refresh_offers(offered, "sql", client=client)

    assert out == {"asked": 2, "changed": ["q-one"], "stopped": "",
                   "offers": {"q-one": ["mysql", "postgresql"], "q-two": ["mysql"]}}
    assert log == [("whoami",), ("sleep", 1.5), ("fetch", "q-one"), ("sleep", 1.5), ("fetch", "q-two")]
    assert _stored(offered, "q-one") == (BOTH, pg_meta)                    # the workspace now offers PostgreSQL
    assert _stored(offered, "q-two") == (MY_ONLY, {})
    assert offered.execute("SELECT content FROM problem WHERE slug = 'q-one'").fetchone()[0] == "<p>x</p>"
    assert not offered.in_transaction
    del log[:]
    again = importer.refresh_offers(offered, "sql", client=client)        # q-one has PostgreSQL now: not asked
    assert again == {"asked": 1, "changed": [], "offers": {"q-two": ["mysql"]}, "stopped": ""}


def test_refresh_dry_run_and_named_slugs_change_nothing(offered, log):
    before = _dump(offered, "problem", "testcase")
    client = OfferingLeetCode(log, {"q-one": (BOTH, {}), "a-one": (MY_ONLY, {})})

    out = importer.refresh_offers(offered, slugs=["q-one", "a-one", "not-stored"], dry_run=True, client=client)

    assert out["changed"] == ["q-one", "a-one"] and out["asked"] == 2       # only stored problems are asked for
    assert _dump(offered, "problem", "testcase") == before


def test_refresh_keeps_a_row_when_leetcode_sends_no_code(offered, log):
    before = _dump(offered, "problem")
    out = importer.refresh_offers(offered, "sql", client=OfferingLeetCode(log, {"q-two": ([], {})}))

    assert out == {"asked": 2, "changed": [], "offers": {}, "stopped": ""}
    assert _dump(offered, "problem") == before


@pytest.mark.parametrize("error", [leetcode.Refused(403), leetcode.Refused(429)])
def test_refresh_stops_at_the_first_refusal(offered, log, error):
    client = OfferingLeetCode(log, {"q-two": (BOTH, {})}, fails={"q-one": error})

    out = importer.refresh_offers(offered, "sql", client=client)

    assert out == {"asked": 0, "changed": [], "offers": {}, "stopped": str(error)}
    assert log[-1] == ("fetch", "q-one")                                   # nothing was sent after it


def test_refresh_needs_a_login_and_a_known_track(offered, log):
    no_login = OfferingLeetCode(log, {}, login_why="No LeetCode login found.")
    assert importer.refresh_offers(offered, "sql", client=no_login)["stopped"] == "No LeetCode login found."
    assert importer.refresh_offers(offered, "math", client=no_login)["stopped"].startswith("Unknown track 'math'")
    assert log == [("whoami",)]


# ───────────────────────── everything ─────────────────────────

def test_import_all_runs_every_step_and_is_repeatable(con, src):
    (src / "cache" / "offline" / "q").mkdir(parents=True)
    (src / "cache" / "offline" / "q" / "a-cached.json").write_text(json.dumps(_question("a-cached", "Algorithms")))
    _bank(src, "a-cached", [["1", "2"]])                                   # for a problem the first step stores
    _solution(src / "lc" / "sql", "11. Query One.sql", "q-one")
    lc = _lc_db(src)
    _lc_insert(lc, [(T0 + 6 * HOUR, "dsa", "a-cached", "learn", "clean", "", 0.0, "", "", "app")])

    out = importer.import_all(con)

    assert list(out) == ["lc_cache", "asks", "testbank", "solutions", "history"]
    assert out["lc_cache"] == {"dsa": 1}
    assert out["testbank"] == {"problems": 1, "cases": 1, "not_in_problem": 0}
    assert out["solutions"] == {"copied": {"sql": 1}, "exists": 0, "no_header": 0, "not_in_problem": 0}
    assert (out["history"]["imported"], out["history"]["not_in_problem"]) == (5, 1)

    stored = _dump(con, "testcase", "attempt", "evidence", "mastery", "trace")
    here = _snapshot(src / "workspace")
    again = importer.import_all(con)

    assert (again["testbank"]["cases"], again["solutions"]["copied"], again["history"]["imported"]) == (0, {}, 0)
    assert _dump(con, "testcase", "attempt", "evidence", "mastery", "trace") == stored
    assert _snapshot(src / "workspace") == here
    lc.close()
