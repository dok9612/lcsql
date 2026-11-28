"""The Starlette app. Each blocks/api/<area>.py exports `routes: list[starlette.routing.BaseRoute]`; this mounts them."""
from __future__ import annotations

import importlib
import traceback

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Mount, Route
from starlette.staticfiles import StaticFiles

from . import config

API_MODULES = ("graph", "problems", "chat", "climb", "grades", "search")


async def index(request: Request):
    return FileResponse(config.STATIC / "index.html", headers={"Cache-Control": "no-store"})


async def missing_api(request: Request):
    return JSONResponse({"error": f"No such endpoint: {request.url.path}"}, status_code=404)


async def on_error(request: Request, exc: Exception):
    traceback.print_exception(exc)
    return JSONResponse({"error": f"{type(exc).__name__}: {exc}"}, status_code=500)


class NoCacheStatic(StaticFiles):
    """Static files that the browser re-checks every time (this is a local app that changes under you)."""

    async def get_response(self, path, scope):
        r = await super().get_response(path, scope)
        r.headers["Cache-Control"] = "no-cache"
        return r


def refresh_mastery() -> None:
    """Recompute every block's state from its evidence when the app starts, so a change of the rules in
    blocks/mastery.py reaches the stored rows without a command (time itself no longer changes a state)."""
    from . import db, mastery
    con = db.connect()
    try:
        with con:
            mastery.rebuild(con)
    finally:
        con.close()


def build() -> Starlette:
    routes: list = [Route("/", index)]
    problems: dict[str, str] = {}
    try:
        refresh_mastery()
    except Exception as e:
        problems["mastery"] = f"{type(e).__name__}: {e}"
        traceback.print_exc()
    for name in API_MODULES:
        try:
            mod = importlib.import_module(f"blocks.api.{name}")
            routes.extend(mod.routes)
        except Exception as e:                                # an area that is missing or broken must not take the app down
            problems[name] = f"{type(e).__name__}: {e}"
            traceback.print_exc()

    async def health(request: Request):
        return JSONResponse({"ok": not problems, "problems": problems})

    routes.append(Route("/api/health", health))
    routes.append(Route("/api/{rest:path}", missing_api, methods=["GET", "POST", "PUT", "DELETE"]))
    routes.append(Mount("/static", NoCacheStatic(directory=str(config.STATIC)), name="static"))
    return Starlette(routes=routes, exception_handlers={Exception: on_error})


app = build()
