"""Grades over HTTP: GET /api/grades (the words of the grades and misses, from blocks/grades.py, so the screens
never repeat them) and POST /api/attempt/{id}/grade (the learner says how a solve went: engine.set_grade).

POST /api/attempt/{id}/grade  {"grade": "self_fixed", "miss": "boundary"}  ("miss" may be left out or '')
  200 {"attempt": {...}, "mastery": [{"block_id", "state", "p", "was"}]}   engine.set_grade's result
  400 {"error": sentence}   not JSON, an unknown grade or miss, a miss on a clean solve, an attempt that does not count
  404 {"error": sentence}   no such attempt
GET /api/grades -> {"grades": [{"id", "label", "explain", "credit"}], "misses": [{"id", "label", "explain"}]}

Each request opens its own connection and closes it.
"""
from __future__ import annotations

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import db, engine, grades


async def catalog(request: Request) -> JSONResponse:
    return JSONResponse(grades.catalog())


async def set_grade(request: Request) -> JSONResponse:
    try:
        body = await request.json()
    except ValueError:
        return JSONResponse({"error": "The request body must be JSON."}, status_code=400)
    grade = body.get("grade") if isinstance(body, dict) else None
    miss = (body.get("miss") or "") if isinstance(body, dict) else ""
    if not isinstance(grade, str) or not grade or not isinstance(miss, str):
        return JSONResponse({"error": 'The body must say the grade: {"grade": "clean", "miss": ""}'}, status_code=400)
    con = db.connect()
    try:
        return JSONResponse(engine.set_grade(con, request.path_params["id"], grade, miss))
    except engine.NotFound as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    except ValueError as e:
        return JSONResponse({"error": str(e)}, status_code=400)
    finally:
        con.close()


routes = [
    Route("/api/grades", catalog),
    Route("/api/attempt/{id:int}/grade", set_grade, methods=["POST"]),
]
