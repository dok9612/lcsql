"""A small LeetCode client for the user's own account: who am I, fetch a question, Run, Submit, list slugs.

The login (the LEETCODE_SESSION and csrftoken cookies) is read at run time, from the first of these that LeetCode
still accepts: the environment (LEETCODE_SESSION + LEETCODE_CSRF), `lc login`'s file (~/.config/lc/cookies.json),
the last login the lc app saw (~/.cache/lc2/login-last.json, then ~/.cache/lc/login-last.json), a Chromium
browser's cookie store. It is kept in memory only: never printed, logged, written, stored, or returned.

Requests go out one at a time, at least MIN_GAP seconds apart. HTTP 403 and 429 stop the call (Refused).
"""
from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Iterator

import requests

BASE = "https://leetcode.com"
MIN_GAP = 1.5           # seconds between two requests
JUDGE_WAIT = 90.0       # seconds to wait for a Run or Submit verdict
RECHECK = 900.0         # seconds a checked login is trusted before LeetCode is asked again
USER_AGENT = ("Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 "
              "(KHTML, like Gecko) Chrome/140.0.0.0 Safari/537.36")
HOW_TO_LOG_IN = "Log in to leetcode.com in Chrome, or run `lc login` in ~/Projects/lc, then try again."

COOKIE_FILES = (Path.home() / ".config" / "lc" / "cookies.json",
                Path.home() / ".cache" / "lc2" / "login-last.json",
                Path.home() / ".cache" / "lc" / "login-last.json")
# Chromium browsers on macOS: folder under ~/Library/Application Support, Keychain service name
BROWSERS = {"Chrome": ("Google/Chrome", "Chrome Safe Storage"),
            "Arc": ("Arc/User Data", "Arc Safe Storage"),
            "Brave": ("BraveSoftware/Brave-Browser", "Brave Safe Storage"),
            "Edge": ("Microsoft Edge", "Microsoft Edge Safe Storage"),
            "Chromium": ("Chromium", "Chromium Safe Storage")}
CATEGORIES = {"sql": "database", "dsa": "algorithms"}

QUESTION = """query q($s: String!) { question(titleSlug: $s) { questionId questionFrontendId title titleSlug
  content isPaidOnly difficulty categoryTitle exampleTestcaseList metaData codeSnippets { langSlug code } } }"""


class LeetCodeError(Exception):
    """LeetCode could not be reached or sent something unusable."""


class NotLoggedIn(LeetCodeError):
    """No login was found, or LeetCode no longer accepts it."""


class Refused(LeetCodeError):
    """LeetCode answered 403 (blocked) or 429 (rate limit): stop calling it for now."""

    def __init__(self, status: int):
        what = "is rate-limiting you (429)" if status == 429 else "refused the request (403)"
        super().__init__(f"LeetCode {what}. Nothing more was sent; wait a few minutes before trying again."
                         + ("" if status == 429 else " If it keeps happening, open leetcode.com in your browser once."))
        self.status = status


_gate = threading.Lock()                # one request at a time
_last_request = [0.0]
_login: dict = {}                       # in memory only: {"cookies", "user", "checked"} or {"why", "failed"}


# ───────────────────────── the login ─────────────────────────

def _usable(cookies) -> dict:
    """The two cookies that matter, or {} when there is no session among them."""
    if not isinstance(cookies, dict) or not cookies.get("LEETCODE_SESSION"):
        return {}
    return {"LEETCODE_SESSION": cookies["LEETCODE_SESSION"], "csrftoken": cookies.get("csrftoken", "")}


def _decrypt(value: str, encrypted: bytes, key: bytes, db_version: int) -> str:
    """A Chromium cookie value (AES-128-CBC under the Keychain's Safe Storage key)."""
    if value:
        return value
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    if encrypted[:3] in (b"v10", b"v11"):
        encrypted = encrypted[3:]
    d = Cipher(algorithms.AES(key), modes.CBC(b" " * 16)).decryptor()
    raw = d.update(encrypted) + d.finalize()
    if raw and 1 <= raw[-1] <= 16:
        raw = raw[:-raw[-1]]                                   # PKCS#7 padding
    if db_version >= 24:
        raw = raw[32:]                                         # newer Chrome prefixes a SHA-256 of the domain
    return raw.decode("utf-8", "replace")


def _browser_cookies(folder: str, service: str) -> dict:
    """leetcode.com's cookies from a Chromium browser's cookie database on macOS, read in place (read-only). The
    first use shows a Keychain prompt for the browser's Safe Storage key."""
    base = Path.home() / "Library" / "Application Support" / folder
    stores = sorted(base.glob("*/Cookies"), key=lambda p: p.stat().st_mtime, reverse=True)
    key = None
    for store in stores:                                       # every profile, most recently used first
        con = sqlite3.connect(f"{store.as_uri()}?mode=ro&immutable=1", uri=True)
        try:
            version = int((con.execute("SELECT value FROM meta WHERE key = 'version'").fetchone() or [0])[0])
            rows = con.execute("SELECT name, value, encrypted_value FROM cookies WHERE host_key LIKE '%leetcode.com'"
                               " AND name IN ('LEETCODE_SESSION', 'csrftoken')").fetchall()
        finally:
            con.close()
        if "LEETCODE_SESSION" not in {r[0] for r in rows}:
            continue                                           # not logged in with this profile: no Keychain prompt
        if key is None:
            r = subprocess.run(["security", "find-generic-password", "-w", "-s", service], capture_output=True,
                               text=True)
            if not r.stdout.strip():
                return {}
            key = hashlib.pbkdf2_hmac("sha1", r.stdout.strip().encode(), b"saltysalt", 1003, 16)
        found = _usable({name: _decrypt(value, enc, key, version) for name, value, enc in rows})
        if found:
            return found
    return {}


def _sources() -> Iterator[tuple[str, dict]]:
    """(where it came from, cookies) for every place that holds a login, in the order they are tried."""
    env = _usable({"LEETCODE_SESSION": os.environ.get("LEETCODE_SESSION"), "csrftoken": os.environ.get("LEETCODE_CSRF")})
    if env and env["csrftoken"]:
        yield "the LEETCODE_SESSION environment variable", env
    for path in COOKIE_FILES:
        try:
            found = _usable(json.loads(path.read_text()))
        except (OSError, ValueError):
            continue                                           # no such file, or not JSON: not a login source
        if found:
            yield str(path).replace(str(Path.home()), "~", 1), found
    if sys.platform == "darwin":
        for name, (folder, service) in BROWSERS.items():
            try:
                found = _browser_cookies(folder, service)
            except (OSError, sqlite3.Error, ValueError):
                continue                                       # this browser's store cannot be read: try the next
            if found:
                yield f"{name}'s cookies", found


def _cookies() -> dict:
    """The login LeetCode accepts, checked with it at most every RECHECK seconds. Raises NotLoggedIn."""
    if _login.get("cookies") and time.time() - _login["checked"] < RECHECK:
        return _login["cookies"]
    _login.clear()
    expired, seen = [], []
    for where, cookies in _sources():
        if cookies["LEETCODE_SESSION"] in seen:
            continue
        seen.append(cookies["LEETCODE_SESSION"])
        status = _graphql("{ userStatus { isSignedIn username } }", {}, cookies).get("userStatus") or {}
        if status.get("isSignedIn"):
            _login.update(cookies=cookies, user=status.get("username") or "", checked=time.time())
            return cookies
        expired.append(where)
    found = f"The login in {', '.join(expired)} has expired. " if expired else "No LeetCode login found. "
    raise NotLoggedIn(found + HOW_TO_LOG_IN)


def whoami() -> dict:
    """{"ok": bool, "user": str, "why": str}: whether LeetCode accepts the login. A failure is remembered for a
    minute, so a page that asks on every load does not wait on a dead network each time."""
    if _login.get("why") and time.time() - _login["failed"] < 60:
        return {"ok": False, "user": "", "why": _login["why"]}
    try:
        _cookies()
    except LeetCodeError as e:
        _login.update(why=str(e), failed=time.time())
        return {"ok": False, "user": "", "why": str(e)}
    return {"ok": True, "user": _login["user"], "why": ""}


# ───────────────────────── requests ─────────────────────────

def _request(method: str, path: str, what: str, cookies: dict | None = None, payload: dict | None = None,
             referer: str = BASE + "/") -> dict:
    """One request to LeetCode, after the minimum gap; its JSON body. `what` names the call in error messages."""
    headers = {"User-Agent": USER_AGENT, "Origin": BASE, "Referer": referer}
    if cookies and cookies.get("csrftoken"):
        headers["x-csrftoken"] = cookies["csrftoken"]
    with _gate:
        time.sleep(max(0.0, _last_request[0] + MIN_GAP - time.monotonic()))
        try:
            r = requests.request(method, BASE + path, headers=headers, cookies=cookies or None, json=payload,
                                 timeout=(6, 25))
        except requests.RequestException as e:
            raise LeetCodeError(f"Could not reach LeetCode for {what} ({type(e).__name__}).") from None
        finally:
            _last_request[0] = time.monotonic()
    if r.status_code == 401:
        _login.clear()
        raise NotLoggedIn(f"LeetCode did not accept the login for {what}. " + HOW_TO_LOG_IN)
    if r.status_code in (403, 429):
        _login.clear()                                         # a 403 can also be a login that just expired
        raise Refused(r.status_code)
    if r.status_code >= 400:
        raise LeetCodeError(f"LeetCode returned {r.status_code} for {what}.")
    try:
        return r.json()
    except ValueError:
        raise LeetCodeError(f"LeetCode sent a page instead of data for {what} (probably a browser check). "
                            "Open leetcode.com in your browser once, then try again.") from None


def _graphql(query: str, variables: dict, cookies: dict | None) -> dict:
    j = _request("POST", "/graphql", "a lookup", cookies, {"query": query, "variables": variables})
    if j.get("errors") or not isinstance(j.get("data"), dict):
        message = j["errors"][0].get("message") if j.get("errors") else "no data in the reply"
        raise LeetCodeError(f"LeetCode GraphQL error: {message}")
    return j["data"]


def _verdict(run_id, cookies: dict, what: str) -> dict:
    """Ask for the result of a Run or Submit until the judge is done."""
    deadline = time.monotonic() + JUDGE_WAIT
    while time.monotonic() < deadline:
        j = _request("GET", f"/submissions/detail/{run_id}/check/", what, cookies)
        if j.get("state") == "SUCCESS":
            return j
    raise LeetCodeError(f"LeetCode did not finish judging {what} within {JUDGE_WAIT:.0f} s. Check the site.")


def fetch_question(slug: str) -> dict | None:
    """LeetCode's question object, with the fields the importer stores; None when there is no such problem. Sent
    with the login when there is one (a Premium statement needs it), without otherwise."""
    try:
        cookies = _cookies()
    except NotLoggedIn:
        cookies = None
    return _graphql(QUESTION, {"s": slug}, cookies).get("question")


def run(slug: str, qid: str, lang: str, code: str, data_input: str) -> dict:
    """LeetCode's Run (interpret_solution) on `data_input`; returns its result payload (code_answer,
    expected_code_answer, compare_result, status_msg, ...). Raises NotLoggedIn / Refused / LeetCodeError."""
    cookies = _cookies()
    j = _request("POST", f"/problems/{slug}/interpret_solution/", "the run", cookies,
                 {"lang": lang, "question_id": qid, "typed_code": code, "data_input": data_input},
                 referer=f"{BASE}/problems/{slug}/")
    if "interpret_id" not in j:
        raise LeetCodeError(f"LeetCode did not accept the run: {str(j)[:200]}")
    return _verdict(j["interpret_id"], cookies, "the run")


def submit(slug: str, qid: str, lang: str, code: str) -> dict:
    """Submit to LeetCode; returns its status payload (status_msg, total_correct, total_testcases, last_testcase,
    code_output, expected_output, status_runtime, status_memory, submission_id, ...)."""
    cookies = _cookies()
    j = _request("POST", f"/problems/{slug}/submit/", "the submission", cookies,
                 {"lang": lang, "question_id": qid, "typed_code": code}, referer=f"{BASE}/problems/{slug}/")
    if "submission_id" not in j:
        raise LeetCodeError(f"LeetCode did not accept the submission: {str(j)[:200]}")
    result = _verdict(j["submission_id"], cookies, "the submission")
    result.setdefault("submission_id", str(j["submission_id"]))
    return result


def list_slugs(category: str) -> list[str]:
    """Every problem slug of a LeetCode category ('database', 'algorithms'; a track id 'sql' / 'dsa' works too),
    by problem number."""
    j = _request("GET", f"/api/problems/{CATEGORIES.get(category, category)}/", "the problem list", _cookies())
    stats = sorted((p["stat"] for p in j.get("stat_status_pairs", [])), key=lambda s: s["frontend_question_id"])
    return [s["question__title_slug"] for s in stats]
