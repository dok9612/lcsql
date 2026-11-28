"""The climb over HTTP: /api/climb (how far you have climbed on every proposition, block and milestone of a track,
and the next step for each) and /api/journey (your solves over time and what to solve again). Both are built in
blocks/climb.py (data/work/briefs/climb-spec.md, section 3). Each request opens its own connection and closes it.
"""
from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import climb, db, engine


def _for_track(request: Request, build, path: str) -> JSONResponse:
    """Call `build(con, track)` on a fresh connection: 400 without a track, 404 for an unknown one."""
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": f"Say which track: {path}?track=sql"}, status_code=400)
    con = db.connect()
    try:
        return JSONResponse(build(con, track))
    except engine.NotFound as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    finally:
        con.close()


async def climb_route(request: Request) -> JSONResponse:
    return _for_track(request, climb.track_view, "/api/climb")


async def journey(request: Request) -> JSONResponse:
    return _for_track(request, climb.journey, "/api/journey")


routes = [
    Route("/api/climb", climb_route),
    Route("/api/journey", journey),
]
