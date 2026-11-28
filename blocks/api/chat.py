"""Ask AI over HTTP: /api/ai (the model picker: GET, PUT), /api/ai/test, /api/ai/status, /api/chat (server-sent
events), /api/chat/{thread}, /api/trace/{id}/explain.

The model sees the tutor's system prompt followed by the packed map (blocks/context.py) and the last messages of
the thread; the map is in the system prompt once, not repeated per message. Each request opens its own connection.
Chat, pinpoint and the test all use the selection of blocks/ai.py: the owner's stored choice, else the environment.
"""
from __future__ import annotations

import asyncio
import importlib
import json
import threading
import time
import traceback
from collections.abc import AsyncIterator

from starlette.concurrency import run_in_threadpool
from starlette.requests import Request
from starlette.responses import JSONResponse, StreamingResponse
from starlette.routing import Route

from .. import ai, db
from ..context import SYSTEM_PROMPT, pack

HISTORY = 12                          # messages of the thread sent to the model, the new one included


def _error(sentence: str, status: int = 400) -> JSONResponse:
    return JSONResponse({"error": sentence}, status_code=status)


def _event(name: str, data: dict) -> str:
    return f"event: {name}\ndata: {json.dumps(data, ensure_ascii=False)}\n\n"


async def ai_status(request: Request) -> JSONResponse:
    return JSONResponse(await run_in_threadpool(ai.status))


async def ai_picker(request: Request) -> JSONResponse:
    """GET: ai.overview(), {"status", "selected", "providers"}. PUT {"provider", "model", "effort"} validates and
    stores the choice ('' model / effort: the default), PUT {"reset": true} forgets it; both answer like GET. A bad
    body or choice is a 400 with {"error": "<a sentence>"}."""
    if request.method == "GET":
        return JSONResponse(await run_in_threadpool(ai.overview))
    try:
        body = await request.json()
    except ValueError:
        return _error("The request body must be JSON.")
    if not isinstance(body, dict):
        return _error("The request body must be a JSON object.")
    if body.get("reset") is True:
        choice = None
    else:
        choice = (body.get("provider"), body.get("model") or "", body.get("effort") or "")
        if not all(isinstance(x, str) for x in choice):
            return _error('The body needs a provider, and optionally a model and an effort, as strings: '
                          '{"provider": "claude-cli", "model": "sonnet", "effort": ""}, or {"reset": true}.')
    try:
        return JSONResponse(await run_in_threadpool(_choose, choice))
    except ValueError as e:
        return _error(str(e))


def _choose(choice: tuple[str, str, str] | None) -> dict:
    con = db.connect()
    try:
        if choice is None:
            ai.reset(con)
        else:
            ai.choose(con, *choice)
        return ai.overview(con)
    finally:
        con.close()


async def ai_test(request: Request) -> JSONResponse:
    """A one-line prompt through the current selection, at most ai.CHECK_TIMEOUT_S seconds, off the event loop:
    {"ok", "model" (the id that answered), "ms", "error"}."""
    return JSONResponse(await run_in_threadpool(ai.check))


async def chat(request: Request):
    """Store the learner's message, then stream the answer: `delta` events, then `done` (or `error`). The body is
    {"thread", "message", "track", "block_id", "slug", "trace_id", "prop_id"}, the last four optional (null): the
    focus the map is packed for, stored with both messages. `prop_id` (a proposition's global id, 'sql:S2.1/p7')
    must be in `block_id` when that is given, and decides the focus block when it is not. A bad body, or a focus
    that does not exist, is a 400 with {"error": "<a sentence>"}."""
    try:
        body = await request.json()
    except ValueError:
        return _error("The request body must be JSON.")
    if not isinstance(body, dict):
        return _error("The request body must be a JSON object.")
    thread, message, track = body.get("thread"), body.get("message"), body.get("track")
    if not (isinstance(thread, str) and thread and isinstance(message, str) and message.strip()
            and isinstance(track, str) and track):
        return _error('The body needs a thread, a message and a track: '
                      '{"thread": "t1", "message": "…", "track": "sql"}')
    focus = {"track": track, "block_id": body.get("block_id"), "slug": body.get("slug"),
             "trace_id": body.get("trace_id"), "prop_id": body.get("prop_id")}
    if not (isinstance(focus["block_id"], str | None) and isinstance(focus["slug"], str | None)
            and isinstance(focus["prop_id"], str | None) and isinstance(focus["trace_id"], int | None)):
        return _error("block_id, slug and prop_id must be strings or null, and trace_id a number or null.")
    con = db.connect()
    try:
        try:
            context = pack(con, track, block_id=focus["block_id"], slug=focus["slug"], trace_id=focus["trace_id"],
                           prop_id=focus["prop_id"])
        except ValueError as e:              # a track, block, problem, trace or proposition that does not exist, or
                                             # a proposition outside the block in focus
            return _error(str(e))
        con.execute("INSERT INTO chat (thread, ts, role, content, focus) VALUES (?, ?, 'user', ?, ?)",
                    (thread, time.time(), message, db.jdump(focus)))
        con.commit()
        history = db.rows(con, "SELECT role, content FROM (SELECT id, role, content FROM chat WHERE thread = ?"
                               " ORDER BY id DESC LIMIT ?) ORDER BY id", (thread, HISTORY))
    finally:
        con.close()
    while history[0]["role"] != "user":                   # a conversation sent to a model starts with the learner
        history.pop(0)
    events = _answer(request, thread, focus, f"{SYSTEM_PROMPT}\n\n{context}", history)
    return StreamingResponse(events, media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


async def _answer(request: Request, thread: str, focus: dict, system: str, history: list[dict]) -> AsyncIterator[str]:
    """The answer as server-sent events. The model call blocks, so it runs in a worker thread that hands its
    deltas to this generator through a queue. When the client goes away the worker is told to stop, which kills a
    CLI that is still running, and nothing is stored for an answer nobody received."""
    loop = asyncio.get_running_loop()
    queue: asyncio.Queue[tuple[str, str]] = asyncio.Queue()
    cancel = threading.Event()
    usage: dict = {}

    def produce() -> None:
        try:
            for delta in ai.stream(system, history, usage=usage, cancel=cancel):
                loop.call_soon_threadsafe(queue.put_nowait, ("delta", delta))
            loop.call_soon_threadsafe(queue.put_nowait, ("end", ""))
        except ai.AIUnavailable as e:
            loop.call_soon_threadsafe(queue.put_nowait, ("error", str(e)))
        except Exception as e:                            # a bug in a provider must still end the stream
            traceback.print_exc()
            loop.call_soon_threadsafe(queue.put_nowait, ("error", f"{type(e).__name__}: {e}"))

    loop.run_in_executor(None, produce)
    parts: list[str] = []
    try:
        while True:
            try:
                kind, text = await asyncio.wait_for(queue.get(), timeout=1.0)
            except TimeoutError:
                if await request.is_disconnected():
                    return
                continue
            if kind == "delta":
                parts.append(text)
                yield _event("delta", {"text": text})
            elif kind == "error":
                yield _event("error", {"error": text})
                return
            else:
                break
        con = db.connect()
        try:
            cur = con.execute("INSERT INTO chat (thread, ts, role, content, focus, tokens_in, tokens_out)"
                              " VALUES (?, ?, 'assistant', ?, ?, ?, ?)",
                              (thread, time.time(), "".join(parts), db.jdump(focus), usage.get("tokens_in"),
                               usage.get("tokens_out")))
            con.commit()
        finally:
            con.close()
        yield _event("done", {"id": cur.lastrowid, "tokens_in": usage.get("tokens_in"),
                              "tokens_out": usage.get("tokens_out"), "model": usage.get("model")})
    finally:
        cancel.set()


async def chat_thread(request: Request) -> JSONResponse:
    con = db.connect()
    try:
        messages = db.rows(con, "SELECT id, ts, role, content, focus FROM chat WHERE thread = ? ORDER BY id",
                           (request.path_params["thread"],))
    finally:
        con.close()
    for m in messages:
        m["focus"] = db.jload(m["focus"], {})
    return JSONResponse(messages)


async def explain(request: Request) -> JSONResponse:
    """Run the AI step on a trace and return the trace payload with `ai` filled."""
    try:
        return JSONResponse(await run_in_threadpool(_explain, request.path_params["id"]))
    except ai.NoSuchTrace as e:
        return _error(str(e), 404)
    except ValueError as e:
        return _error(str(e), 400)
    except ai.AIUnavailable as e:
        return _error(str(e), 503)


def _explain(trace_id: int) -> dict:
    con = db.connect()
    try:
        ai.explain_trace(con, trace_id)
        return _trace_payload(con, trace_id)
    finally:
        con.close()


def _trace_payload(con, trace_id: int) -> dict:
    """The /api/trace/{id} payload of the contract: the engine's when the engine is there, else built from rows."""
    try:
        engine = importlib.import_module("blocks.engine")
    except ImportError:
        return _trace_from_rows(con, trace_id)
    return engine.get_trace(con, trace_id)


def _trace_from_rows(con, trace_id: int) -> dict:
    t = db.one(con, """
        SELECT t.id, t.created, t.origin, t.confirmed, t.suspects, t.ai, a.id AS attempt_id, a.slug, a.verdict,
               a.origin AS via, a.symptoms, a.ts, COALESCE(p.title, a.slug) AS title, COALESCE(p.num, 0) AS num
        FROM trace t JOIN attempt a ON a.id = t.attempt_id LEFT JOIN problem p ON p.slug = a.slug
        WHERE t.id = ?""", (trace_id,))
    suspects = []
    for s in db.jload(t["suspects"], []):
        block = db.one(con, "SELECT b.code, b.short, b.name, COALESCE(m.state, 'unseen') AS state FROM block b"
                            " LEFT JOIN mastery m ON m.block_id = b.id WHERE b.id = ?", (s["block_id"],))
        if block:
            suspects.append({"block_id": s["block_id"], **block,
                             **{k: s.get(k) for k in ("score", "relation", "weakness", "symptom", "why", "path")}})
    return {"id": t["id"], "created": t["created"], "origin": t["origin"], "confirmed": t["confirmed"],
            "attempt": {"id": t["attempt_id"], "slug": t["slug"], "title": t["title"], "num": t["num"],
                        "verdict": t["verdict"], "origin": t["via"], "symptoms": db.jload(t["symptoms"], []),
                        "ts": t["ts"]},
            "suspects": suspects, "ai": db.jload(t["ai"], None)}


routes = [
    Route("/api/ai", ai_picker, methods=["GET", "PUT"]),
    Route("/api/ai/test", ai_test, methods=["POST"]),
    Route("/api/ai/status", ai_status),
    Route("/api/chat", chat, methods=["POST"]),
    Route("/api/chat/{thread}", chat_thread),
    Route("/api/trace/{id:int}/explain", explain, methods=["POST"]),
]
