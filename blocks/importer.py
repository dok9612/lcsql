"""Bring LeetCode problems and your own history into the database.

Sources, all read-only (nothing here writes, moves or deletes anything under them):
  ~/.cache/lc2/offline/q/<slug>.json    one LeetCode `question` object each, as the lc app fetched it
  ~/.cache/lc2/state.json               the older workspace's record: {"solved": {day: {track: [slug]}}}
  ~/Projects/lc/data/lc.db              the lc app's `attempts`
  ~/Projects/lc/data/testbank/*.json    open test cases for DSA problems (an Apache-2.0 dataset)
  ~/Projects/lc/sql, ~/Projects/lc/dsa  your solution files
and LeetCode itself, with your own login, for problems that are not stored yet (`sync_track`).
"""
from __future__ import annotations

import contextlib
import datetime as dt
import itertools
import json
import re
import shutil
import sqlite3
import tempfile
import time
from pathlib import Path

from . import config, engine, files, leetcode
from .db import jdump, jload

CATEGORY_TRACK = {"Database": "sql", "Algorithms": "dsa"}
DIFF = {"Easy": "E", "Medium": "M", "Hard": "H"}

LEGACY_VERDICT = {"clean": "accepted", "self_fixed": "accepted", "hint": "accepted", "fail": "wrong"}
BANK_BATCH = 300          # testbank problems per transaction
SLUG_HEADER = re.compile(r"@lc slug=([a-z0-9-]+)")
SYNC_GAP = 1.5            # seconds before each question asked of LeetCode


def _as_json(v, default):
    """The cache stores some fields as JSON text and some as values."""
    if isinstance(v, str):
        try:
            return json.loads(v)
        except ValueError:
            return default
    return default if v is None else v


def upsert_question(con: sqlite3.Connection, q: dict, source: str, fetched_at: float | None = None) -> str | None:
    """Store one LeetCode question object and its example inputs. Returns its track, or None if it is not one we keep."""
    track = CATEGORY_TRACK.get(q.get("categoryTitle") or "")
    slug = q.get("titleSlug")
    if not track or not slug:
        return None
    meta = _as_json(q.get("metaData"), {})
    snippets = _as_json(q.get("codeSnippets"), [])
    paid = q.get("isPaidOnly")
    con.execute(
        "INSERT INTO problem (slug, track, num, qid, title, diff, premium, content, meta, snippets, fetched_at, source)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?)"
        " ON CONFLICT(slug) DO UPDATE SET track=excluded.track, num=excluded.num, qid=excluded.qid, title=excluded.title,"
        " diff=excluded.diff, premium=excluded.premium,"
        " content=CASE WHEN excluded.content != '' THEN excluded.content ELSE problem.content END,"
        " meta=excluded.meta, snippets=excluded.snippets, fetched_at=excluded.fetched_at, source=excluded.source",
        (slug, track, int(q.get("questionFrontendId") or 0), str(q.get("questionId") or ""), q.get("title") or slug,
         DIFF.get(q.get("difficulty") or "", "M"), 1 if paid in (True, "True", "true", 1) else 0,
         q.get("content") or "", jdump(meta), jdump(snippets), fetched_at or time.time(), source))
    cases = _as_json(q.get("exampleTestcaseList"), [])
    for i, c in enumerate(cases if isinstance(cases, list) else []):
        if isinstance(c, str) and c.strip():
            con.execute("INSERT OR IGNORE INTO testcase (slug, kind, pos, input, source) VALUES (?,?,?,?,?)",
                        (slug, "example", i, c, source))
    return track


def import_lc_cache(con: sqlite3.Connection, cache: Path | None = None) -> dict:
    """Every question the lc app has cached. Returns {track: count}."""
    qdir = (cache or config.LC_CACHE) / "offline" / "q"
    counts: dict[str, int] = {}
    if not qdir.is_dir():
        return counts
    with con:
        for f in sorted(qdir.glob("*.json")):
            try:
                q = json.loads(f.read_text())
            except (OSError, ValueError):
                continue
            if not isinstance(q, dict):
                continue
            t = upsert_question(con, q, "lc-cache", f.stat().st_mtime)
            if t:
                counts[t] = counts.get(t, 0) + 1
    return counts


def _tracks(con: sqlite3.Connection) -> dict[str, str]:
    """{slug: track} for every stored problem."""
    return dict(con.execute("SELECT slug, track FROM problem").fetchall())


# ───────────────────────── test bank ─────────────────────────

def import_testbank(con: sqlite3.Connection, limit_per_problem: int = 200) -> dict:
    """Load the lc app's open DSA test cases as `testcase` rows of kind 'bank', at most `limit_per_problem` per
    problem (0: all), for problems that are stored. Input and expected are the file's strings; `source` is the
    file's, with '; multi_answer' appended where the file says other outputs are valid too. Repeatable: a case
    already stored is left alone. Commits every BANK_BATCH problems.
    Returns {"problems": files loaded, "cases": rows added, "not_in_problem": files skipped}."""
    banks = sorted(f for f in (config.LC_REPO / "data" / "testbank").glob("*.json") if not f.name.startswith("_"))
    known = _tracks(con)
    out = {"problems": 0, "cases": 0, "not_in_problem": 0}
    for batch in itertools.batched(banks, BANK_BATCH):
        with con:
            for f in batch:
                bank = json.loads(f.read_text())
                slug = bank["slug"]
                if slug not in known:
                    out["not_in_problem"] += 1
                    continue
                source = bank["source"] + ("; multi_answer" if bank.get("multi_answer") else "")
                before = con.total_changes
                con.executemany(
                    "INSERT OR IGNORE INTO testcase (slug, kind, pos, input, expected, source) VALUES (?,?,?,?,?,?)",
                    [(slug, "bank", pos, given, expected, source)
                     for pos, (given, expected) in enumerate(bank["cases"][:limit_per_problem or None])])
                out["cases"] += con.total_changes - before
                out["problems"] += 1
    return out


# ───────────────────────── solution files ─────────────────────────

def _solution_files(root: Path, ext: str) -> list[Path]:
    """The solution files under one track's folder, without hidden folders (the lc app's `.attempts` drafts)."""
    if not root.is_dir():
        return []
    return sorted(f for f in root.rglob("*" + ext)
                  if f.is_file() and not any(part.startswith(".") for part in f.relative_to(root).parts))


def import_solutions(con: sqlite3.Connection) -> dict:
    """Copy your solution files from the lc app into the workspace, byte for byte (the workspace keeps the lc
    app's format), for stored problems that have no file here yet: files.path_for says where a problem's file is
    or would be. Never overwrites a file.
    Returns {"copied": {track: n}, "exists": already here, "no_header": files without a slug header,
    "not_in_problem": files for problems that are not stored}."""
    problems = {r[0]: dict(zip(("slug", "track", "num", "title"), r))
                for r in con.execute("SELECT slug, track, num, title FROM problem")}
    out = {"copied": {}, "exists": 0, "no_header": 0, "not_in_problem": 0}
    for track, ext in config.TRACK_EXT.items():
        for src in _solution_files(config.LC_REPO / track, ext):
            content = src.read_bytes()
            header = SLUG_HEADER.search(content.decode("utf-8"))
            problem = problems.get(header.group(1)) if header else None
            if header is None:
                out["no_header"] += 1
            elif problem is None or problem["track"] != track:
                out["not_in_problem"] += 1
            elif (target := files.path_for(problem)).exists():
                out["exists"] += 1
            else:
                target.parent.mkdir(parents=True, exist_ok=True)
                with target.open("xb") as f:                  # "x": fails rather than replace a file
                    f.write(content)
                out["copied"][track] = out["copied"].get(track, 0) + 1
    return out


# ───────────────────────── history ─────────────────────────

@contextlib.contextmanager
def _open_readonly(path: Path):
    """A read-only connection to a private copy of a SQLite file and its -wal. The lc app's database is in WAL
    mode, and even a `mode=ro` connection to such a file rewrites its -shm (and creates it when absent); reading a
    copy leaves the source byte for byte alone and still sees what is only in the WAL so far."""
    with tempfile.TemporaryDirectory() as tmp:
        copy = Path(tmp) / path.name
        shutil.copyfile(path, copy)
        wal = path.with_name(path.name + "-wal")
        if wal.is_file():
            shutil.copyfile(wal, copy.with_name(wal.name))
        con = sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)
        con.row_factory = sqlite3.Row
        try:
            yield con
        finally:
            con.close()


def _lc_attempts() -> list[dict]:
    """The lc app's attempts as record_attempt arguments. A row's identity is its slug and time: the lc app deletes
    and re-inserts its imported rows, so their ids change."""
    path = config.LC_REPO / "data" / "lc.db"
    if not path.is_file():
        return []
    with _open_readonly(path) as lc:
        found = lc.execute("SELECT ts, slug, mode, result, miss, minutes, code, note, source FROM attempts").fetchall()
    return [{"ts": r["ts"], "slug": r["slug"], "verdict": LEGACY_VERDICT[r["result"]], "minutes": r["minutes"],
             "code": r["code"],
             "detail": {"legacy": f"lc.db:attempts:{r['slug']}@{r['ts']!r}", "result": r["result"], "mode": r["mode"],
                        "miss": r["miss"], "note": r["note"], "source": r["source"]}} for r in found]


def _state_solved() -> dict[str, str]:
    """{slug: the first day it was solved} from the older workspace's state.json."""
    path = config.LC_CACHE / "state.json"
    if not path.is_file():
        return {}
    solved = json.loads(path.read_text()).get("solved") or {}
    first: dict[str, str] = {}
    for day in sorted(solved):
        for slugs in (solved[day] or {}).values():
            for slug in slugs or []:
                first.setdefault(slug, day)
    return first


def _noon(day: str) -> float | None:
    """Noon, local time, of a 'YYYY-MM-DD' day (where the lc app puts a solve it knows only the day of); None if
    the text is not a date."""
    try:
        d = dt.date.fromisoformat(day)
    except ValueError:
        return None
    return dt.datetime(d.year, d.month, d.day, 12).timestamp()


def import_history(con: sqlite3.Connection) -> dict:
    """Every past attempt becomes an attempt here, oldest first, through engine.record_attempt(origin='legacy') at
    its original time: the lc app's attempts (clean / self_fixed / hint -> accepted, fail -> wrong; the original
    result, mode, miss, note and source are kept in `detail`), then problems that only state.json records as
    solved, at noon of the day it names (state.json keeps the day, not the time). Only stored problems. Repeatable:
    `detail.legacy` names the source row, and a row already imported is skipped. Commits (record_attempt does).
    Returns {"imported", "by_track": {track: {verdict: n}}, "traces", "already", "not_in_problem",
             "state_only": {"added", "no_time": skipped, the day was not a date}}."""
    known = _tracks(con)
    done = {jload(detail, {}).get("legacy")
            for (detail,) in con.execute("SELECT detail FROM attempt WHERE origin = 'legacy'")}
    out = {"imported": 0, "by_track": {}, "traces": 0, "already": 0, "not_in_problem": 0,
           "state_only": {"added": 0, "no_time": 0}}
    entries = _lc_attempts()
    logged = {e["slug"] for e in entries}
    for slug, day in _state_solved().items():
        if slug in logged:
            continue
        ts = _noon(day)
        if ts is None:
            out["state_only"]["no_time"] += 1
            continue
        entries.append({"ts": ts, "slug": slug, "verdict": "accepted", "minutes": 0, "code": "",
                        "detail": {"legacy": f"state.json:solved:{slug}@{day}", "day": day,
                                   "note": "Solved that day; state.json keeps no time of day."}})
    for e in sorted(entries, key=lambda e: e["ts"]):
        if e["slug"] not in known:
            out["not_in_problem"] += 1
        elif e["detail"]["legacy"] in done:
            out["already"] += 1
        else:
            made = engine.record_attempt(con, slug=e["slug"], origin="legacy", verdict=e["verdict"], code=e["code"],
                                         minutes=e["minutes"], detail=e["detail"], ts=e["ts"])
            done.add(e["detail"]["legacy"])
            by_verdict = out["by_track"].setdefault(known[e["slug"]], {})
            by_verdict[e["verdict"]] = by_verdict.get(e["verdict"], 0) + 1
            out["imported"] += 1
            out["traces"] += made["trace_id"] is not None
            out["state_only"]["added"] += e["detail"]["legacy"].startswith("state.json:")
    return out


# ───────────────────────── LeetCode ─────────────────────────

def sync_track(con: sqlite3.Connection, track: str, limit: int = 0, client=leetcode) -> dict:
    """Ask LeetCode, with your login, which problems the track's category has, and fetch those that are not stored
    (first) or stored without a statement, one at a time, SYNC_GAP seconds before each, at most `limit` when
    limit > 0. Stops at the first thing LeetCode or the login refuses (403, 429, no login, unreachable) and says
    why. Each fetched problem is committed, so a stop keeps what was fetched.
    Returns {"listed", "missing", "fetched", "stopped": why, or ""}."""
    out = {"listed": 0, "missing": 0, "fetched": 0, "stopped": ""}
    if track not in leetcode.CATEGORIES:
        return out | {"stopped": f"Unknown track {track!r}; expected one of {', '.join(leetcode.CATEGORIES)}."}
    login = client.whoami()
    if not login["ok"]:
        return out | {"stopped": login["why"]}
    try:
        listed = client.list_slugs(leetcode.CATEGORIES[track])
    except leetcode.LeetCodeError as e:
        return out | {"stopped": str(e)}
    has_statement = dict(con.execute("SELECT slug, content != '' FROM problem").fetchall())
    missing = sorted((s for s in listed if not has_statement.get(s)), key=lambda s: s in has_statement)
    out |= {"listed": len(listed), "missing": len(missing)}
    for slug in missing[:limit] if limit > 0 else missing:
        time.sleep(SYNC_GAP)
        try:
            question = client.fetch_question(slug)
        except leetcode.LeetCodeError as e:
            out["stopped"] = str(e)
            break
        if question:
            with con:
                out["fetched"] += upsert_question(con, question, "leetcode") is not None
    return out


def refresh_offers(con: sqlite3.Connection, track: str = "sql", slugs: list[str] | None = None, limit: int = 0,
                   dry_run: bool = False, client=leetcode) -> dict:
    """Ask LeetCode again what it offers for stored problems, and store it: each problem's starting code per
    language (`snippets`, which decides the dialects LeetCode accepts, files.langs) and its metadata (`meta`, which
    holds each dialect's table DDL). Which problems: `slugs` when given (stored ones only), else the track's problems
    stored without the track's language (config.TRACK_LANG: a SQL problem without PostgreSQL), by number; at most
    `limit` when limit > 0. Needs the login (a Premium problem's code comes only with it). One question at a time,
    SYNC_GAP seconds before each, read-only on LeetCode's side; stops at the first thing LeetCode or the login refuses
    (403, 429, no login, unreachable) and says why. A reply without starting code (a Premium problem asked without a
    Premium login) leaves the row as it is. The statement and the examples are not touched. Each change is
    committed; `dry_run` asks and reports but changes nothing.
    Returns {"asked", "changed": [slugs whose row was (or, dry run, would be) updated], "offers": {slug: [langSlug]},
    "stopped": why, or ""}."""
    out = {"asked": 0, "changed": [], "offers": {}, "stopped": ""}
    if not slugs and track not in config.TRACK_LANG:
        return out | {"stopped": f"Unknown track {track!r}; expected one of {', '.join(config.TRACK_LANG)}."}
    login = client.whoami()
    if not login["ok"]:
        return out | {"stopped": login["why"]}
    if slugs:
        found = con.execute(f"SELECT slug, snippets, meta FROM problem WHERE slug IN ({','.join('?' * len(slugs))})"
                            " ORDER BY num", list(slugs)).fetchall()
    else:
        want = config.TRACK_LANG[track]
        found = [r for r in con.execute("SELECT slug, snippets, meta FROM problem WHERE track = ? ORDER BY num",
                                        (track,)).fetchall()
                 if want not in {s.get("langSlug") for s in jload(r[1], [])}]
    for slug, snippets, meta in found[:limit] if limit > 0 else found:
        time.sleep(SYNC_GAP)
        try:
            question = client.fetch_question(slug)
        except leetcode.LeetCodeError as e:
            out["stopped"] = str(e)
            break
        out["asked"] += 1
        offered = _as_json((question or {}).get("codeSnippets"), None)
        if not isinstance(offered, list) or not offered:
            continue                                           # nothing to compare: keep what is stored
        out["offers"][slug] = [s.get("langSlug") for s in offered if isinstance(s, dict)]
        fresh_meta = _as_json(question.get("metaData"), None)
        fresh_meta = fresh_meta if isinstance(fresh_meta, dict) and fresh_meta else jload(meta, {})
        if jdump(offered) == jdump(jload(snippets, [])) and jdump(fresh_meta) == jdump(jload(meta, {})):
            continue
        out["changed"].append(slug)
        if not dry_run:
            with con:
                con.execute("UPDATE problem SET snippets = ?, meta = ?, fetched_at = ? WHERE slug = ?",
                            (jdump(offered), jdump(fresh_meta), time.time(), slug))
    return out


def import_asks(con: sqlite3.Connection) -> dict:
    """Each stored problem's share of six-month interview asks and whether the owner's study plan lists it, from the
    lc app's database (read through a private copy, so it is left byte for byte alone). Problems the lc app does not
    know keep 0. Repeatable. Returns {track: problems updated}."""
    path = config.LC_REPO / "data" / "lc.db"
    if not path.is_file():
        return {}
    with _open_readonly(path) as lc:
        if not lc.execute("SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'problems'").fetchone():
            return {}                                     # an lc database from before it kept problem asks
        found = lc.execute("SELECT track, slug, w6, in_plan FROM problems WHERE track IN ('sql', 'dsa')").fetchall()
    out: dict[str, int] = {}
    with con:
        for r in found:
            n = con.execute("UPDATE problem SET asks = ?, planned = ? WHERE slug = ? AND track = ?",
                            (float(r["w6"] or 0), int(bool(r["in_plan"])), r["slug"], r["track"])).rowcount
            out[r["track"]] = out.get(r["track"], 0) + n
    return out


def import_all(con: sqlite3.Connection) -> dict:
    """Everything the lc app has, in dependency order: problems from its cache, the test bank, your solution files,
    your history. Each step is repeatable. Returns each step's counts."""
    return {"lc_cache": import_lc_cache(con), "asks": import_asks(con), "testbank": import_testbank(con),
            "solutions": import_solutions(con), "history": import_history(con)}
