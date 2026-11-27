"""The map over HTTP: /api/tracks, /api/graph, /api/props, /api/block/{id}, /api/trace/{id} and its confirm, and
/api/roadmap (built in blocks/roadmap.py; docs/CONTRACT.md, section 10).

Payloads are built in blocks/engine.py (docs/CONTRACT.md, section 4 "Graph", and section 8 for the milestone
fields of /api/tracks, /api/graph and /api/block/{id}). Each request opens its own connection and closes it.
"""
from __future__ import annotations

from collections.abc import Callable

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import db, engine, roadmap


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
    return _answer(engine.tracks)


async def graph(request: Request) -> JSONResponse:
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": "Say which track: /api/graph?track=sql"}, status_code=400)
    return _answer(engine.graph, track)


async def props(request: Request) -> JSONResponse:
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": "Say which track: /api/props?track=sql"}, status_code=400)
    return _answer(engine.props_graph, track)


async def block(request: Request) -> JSONResponse:
    return _answer(engine.block_detail, request.path_params["id"])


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
