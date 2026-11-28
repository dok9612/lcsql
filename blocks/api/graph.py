"""The map over HTTP: /api/tracks, /api/graph, /api/props, /api/block/{id}, /api/trace/{id} and its confirm, and
/api/roadmap (built in blocks/roadmap.py; docs/CONTRACT.md, section 10).

Payloads are built in blocks/engine.py (docs/CONTRACT.md, section 4 "Graph", and section 8 for the milestone
fields of /api/tracks, /api/graph and /api/block/{id}). Each request opens its own connection and closes it.
"""
from __future__ import annotations

import traceback
from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import db, engine, roadmap

try:                                  # the climb is a read model on top of the engine: the map works without it
    from .. import climb
except Exception:                     # missing, or still being written: the block is served without its climb
    climb = None


def _answer(build: Callable, *args) -> JSONResponse:
    """Call an engine function on a fresh connection; an unknown id is a 404."""
    con = db.connect()
    try:
        return JSONResponse(build(con, *args))
    except engine.NotFound as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    finally:
        con.close()


async def tracks(request: Request) -> JSONResponse:
    return _answer(_tracks)


def _with_done(con, payload: dict, track: str) -> dict:
    """Mark what is done (blocks/roadmap.py `_done`: the one rule for the path, the map and the milestones) on a graph
    payload: each block gets `done` and `open` (not done, and everything it needs is done); each milestone gets
    `done` (how many of its blocks are) and `reached` (every block of it and of the earlier ones is done)."""
    done = roadmap.done_blocks(con, track)
    for b in payload["blocks"]:
        b["done"] = done.get(b["id"], b["state"] == "solid")
    is_done = {b["id"]: b["done"] for b in payload["blocks"]}
    needs: dict[str, list[str]] = {}
    for e in payload["edges"]:
        if e["kind"] == "needs":
            needs.setdefault(e["dst"], []).append(e["src"])
    for b in payload["blocks"]:
        b["open"] = not b["done"] and all(is_done.get(src, False) for src in needs.get(b["id"], []))
    reached = True
    for m in payload["milestones"]:
        mine = [b for b in payload["blocks"] if b["milestone"] == m["id"]]
        m["done"] = sum(b["done"] for b in mine)
        reached = reached and m["done"] == len(mine)
        m["reached"] = reached
    return payload


def _graph(con, track: str) -> dict:
    return _with_done(con, engine.graph(con, track), track)


def _tracks(con) -> list[dict]:
    """engine.tracks with each track's milestone progress by the same rule for done as everywhere else."""
    out = engine.tracks(con)
    for t in out:
        ms = _graph(con, t["id"])["milestones"]
        t["milestone"] = {"reached": next((m["id"] for m in reversed(ms) if m["reached"]), None),
                          "next": next((m["id"] for m in ms if not m["reached"]), None)}
    return out


async def graph(request: Request) -> JSONResponse:
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": "Say which track: /api/graph?track=sql"}, status_code=400)
    return _answer(_graph, track)


async def props(request: Request) -> JSONResponse:
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": "Say which track: /api/props?track=sql"}, status_code=400)
    return _answer(engine.props_graph, track)


def _block(con, block_id: str) -> dict:
    """The block as the engine describes it, with its climb (blocks/climb.py): the block gets `climb` (how far its
    propositions have climbed, and the next step), each of its propositions gets `climb` (its rung, standing, ladder,
    solves and next step)."""
    detail = engine.block_detail(con, block_id)
    view: dict = {}
    if hasattr(climb, "block_view"):
        try:
            view = climb.block_view(con, block_id)
        except engine.NotFound:
            raise
        except Exception:                 # the climb is an addition: a fault in it must not hide the block itself
            traceback.print_exc()
    detail["climb"] = view.get("climb")
    for p in detail["props"]:
        p["climb"] = (view.get("props") or {}).get(p["id"])
    return detail


async def block(request: Request) -> JSONResponse:
    return _answer(_block, request.path_params["id"])


async def trace(request: Request) -> JSONResponse:
    return _answer(engine.get_trace, request.path_params["id"])


async def confirm(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "The request body must be JSON."}, status_code=400)
    block_id = body.get("block_id") if isinstance(body, dict) else None
    if not isinstance(block_id, str) or not block_id:
        return JSONResponse({"error": 'The body must name the block: {"block_id": "sql:S3.2"}'}, status_code=400)
    return _answer(engine.confirm_trace, request.path_params["id"], block_id)


async def roadmap_route(request: Request) -> JSONResponse:
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": "Say which track: /api/roadmap?track=sql&goal=m2"}, status_code=400)
    personal = request.query_params.get("personal", "1") != "0"
    return _answer(roadmap.roadmap, track, request.query_params.get("goal") or None, personal)


routes = [
    Route("/api/tracks", tracks),
    Route("/api/graph", graph),
    Route("/api/props", props),
    Route("/api/roadmap", roadmap_route),
    Route("/api/block/{id}", block),
    Route("/api/trace/{id:int}", trace),
    Route("/api/trace/{id:int}/confirm", confirm, methods=["POST"]),
]
