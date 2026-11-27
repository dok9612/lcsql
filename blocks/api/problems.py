"""The problem workspace over HTTP: /api/problem, /api/code, /api/run, /api/submit, /api/attempt (CONTRACT section 4).

/api/problem returns the problem's `lang` (its file's SQL dialect, or the default) and `langs` (what LeetCode
offers); /api/code, /api/run and /api/submit take an optional `lang` and record it in the file (section 9).

Judging blocks (a subprocess, or LeetCode's judge over the network), so every handler does its work in Starlette's
threadpool with its own database connection and the event loop stays free.
"""
from __future__ import annotations

import re
import sqlite3
from typing import Callable

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import db, engine, files, importer, judge, leetcode


def _status(e: Exception) -> int:
    """The HTTP status for an error a user can cause, or LeetCode can."""
    if isinstance(e, (judge.JudgeError, leetcode.Refused)):
        return e.status
    return 401 if isinstance(e, leetcode.NotLoggedIn) else 502


def _endpoint(handler: Callable) -> Callable:
    """Wrap a handler so that a JudgeError or a LeetCode error becomes {"error": sentence} with its status."""
    async def wrapped(request: Request) -> JSONResponse:
        try:
            return await handler(request)
        except (judge.JudgeError, leetcode.LeetCodeError) as e:
            return JSONResponse({"error": str(e)}, status_code=_status(e))
    return wrapped


async def _in_thread(work: Callable[[sqlite3.Connection], dict]) -> JSONResponse:
    """Run work(con) in the threadpool on a fresh connection and commit what it wrote."""
    def task() -> dict:
        con = db.connect()
        try:
            result = work(con)
            con.commit()
            return result
        finally:
            con.close()
    return JSONResponse(await run_in_threadpool(task))


async def _body(request: Request, *required: str) -> dict:
    """The JSON object of a request; JudgeError(400) when it is not one or a required text field is missing."""
    try:
        body = await request.json()
    except ValueError:
        body = None
    if not isinstance(body, dict):
        raise judge.JudgeError("The request body must be a JSON object.")
    for name in required:
        if not isinstance(body.get(name), str) or not body[name].strip():
            raise judge.JudgeError(f"'{name}' is required and must be text.")
    return body


def _lang(body: dict) -> str | None:
    """The optional `lang` of a request (a SQL dialect); None when it is not given."""
    lang = body.get("lang")
    if lang is not None and not isinstance(lang, str):
        raise judge.JudgeError("'lang' must be text.")
    return lang or None


def _fetch(con: sqlite3.Connection, slug: str) -> dict:
    """The problem row; a slug the database lacks is fetched from LeetCode once and stored."""
    try:
        return judge.get_problem(con, slug)
    except judge.JudgeError:
        if not re.fullmatch(r"[a-z0-9-]+", slug):
            raise
        question = leetcode.fetch_question(slug)
        if question is None or importer.upsert_question(con, question, "leetcode") is None:
            raise judge.JudgeError(f"LeetCode has no SQL or algorithm problem '{slug}'.", 404) from None
        return judge.get_problem(con, slug)


def _blocks(con: sqlite3.Connection, slug: str) -> dict:
    labelled = db.rows(con, "SELECT b.id, b.code, b.short, b.name, bp.role, bp.tier, bp.cue, bp.trap"
                            " FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                            " WHERE bp.slug = ? ORDER BY bp.pos, b.id", (slug,))
    primary = next(({k: b[k] for k in ("id", "code", "short", "name", "tier", "cue", "trap")}
                    for b in labelled if b["role"] == "primary"), None)
    requires = [{k: b[k] for k in ("id", "code", "short", "name")} for b in labelled if b["role"] == "requires"]
    return {"primary": primary, "requires": requires}


def _problem(con: sqlite3.Connection, slug: str) -> dict:
    login = leetcode.whoami()                                  # asked first: no network while a write is open
    p = _fetch(con, slug)
    code, lang = files.read_code(p), files.lang_of(p)
    attempts = db.rows(con, "SELECT a.id, a.ts, a.origin, a.verdict,"
                            " (SELECT MAX(t.id) FROM trace t WHERE t.attempt_id = a.id) AS trace_id"
                            " FROM attempt a WHERE a.slug = ? ORDER BY a.ts DESC, a.id DESC LIMIT 30", (slug,))
    return {"slug": p["slug"], "num": p["num"], "title": p["title"], "diff": p["diff"], "premium": p["premium"],
            "track": p["track"], "lang": lang, "langs": files.langs(p), "url": files.problem_url(slug),
            "content": p["content"], "code": files.snippet(p, lang) if code is None else code,
            "path": files.relative(files.path_for(p)), "examples": judge.examples(con, p),
            "blocks": _blocks(con, slug), "attempts": attempts, "login": login}


@_endpoint
async def get_problem(request: Request) -> JSONResponse:
    return await _in_thread(lambda con: _problem(con, request.path_params["slug"]))


@_endpoint
async def put_code(request: Request) -> JSONResponse:
    body = await _body(request)
    if not isinstance(body.get("code"), str):
        raise judge.JudgeError("'code' is required and must be text.")

    lang = _lang(body)
    return await _in_thread(lambda con: judge.save(con, request.path_params["slug"], body["code"], lang))


@_endpoint
async def post_run(request: Request) -> JSONResponse:
    body = await _body(request, "slug", "code")
    lang = _lang(body)
    return await _in_thread(lambda con: judge.run(con, body["slug"], body["code"], body.get("where") or "local",
                                                  lang))


@_endpoint
async def post_submit(request: Request) -> JSONResponse:
    body = await _body(request, "slug", "code")
    lang = _lang(body)
    return await _in_thread(lambda con: judge.submit(con, body["slug"], body["code"], lang))


@_endpoint
async def post_attempt(request: Request) -> JSONResponse:
    """A manual log: the learner says how an attempt went."""
    body = await _body(request, "slug")
    minutes = body.get("minutes") or 0
    if body.get("verdict") not in ("accepted", "wrong"):
        raise judge.JudgeError("'verdict' must be 'accepted' or 'wrong'.")
    if isinstance(minutes, bool) or not isinstance(minutes, (int, float)):
        raise judge.JudgeError("'minutes' must be a number.")

    def work(con: sqlite3.Connection) -> dict:
        judge.get_problem(con, body["slug"])
        result = engine.record_attempt(con, slug=body["slug"], origin="manual", verdict=body["verdict"],
                                       minutes=float(minutes), detail={"note": str(body.get("note") or "")})
        return {k: result.get(k) for k in ("attempt_id", "trace_id", "mastery")}
    return await _in_thread(work)


routes = [
    Route("/api/problem/{slug}", get_problem, methods=["GET"]),
    Route("/api/code/{slug}", put_code, methods=["PUT"]),
    Route("/api/run", post_run, methods=["POST"]),
    Route("/api/submit", post_submit, methods=["POST"]),
    Route("/api/attempt", post_attempt, methods=["POST"]),
]
