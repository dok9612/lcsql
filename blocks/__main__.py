"""blocks: the command line.

  uv run python -m blocks                 start the app on http://127.0.0.1:8620
  uv run python -m blocks init            import problems from the lc app's cache, load every curriculum, rebuild
  uv run python -m blocks load sql        validate and load curricula/sql/curriculum.json, then rebuild relations and mastery
  uv run python -m blocks validate FILE   check a curriculum file; prints every problem found
  uv run python -m blocks sync sql        ask LeetCode (your login) for problems of the track that are not stored yet
  uv run python -m blocks history         import your past attempts and solution files from the lc app (safe to repeat)
  uv run python -m blocks testbank        load the open DSA test cases from the lc app (--limit N per problem, 0 = all)
  uv run python -m blocks recredit [sql]  replay your attempts against the current curriculum (load does this too)
  uv run python -m blocks regrade [sql]   grade every attempt that has no grade yet (clean, self-fixed, hint, fail), then replay
  uv run python -m blocks roadmap sql     the recommended path to the next goal, with your progress (--goal m4)
  uv run python -m blocks roadmap sql --md   write the generic roadmap to docs/roadmaps/sql.md (--out FILE)
  uv run python -m blocks refresh sql     ask LeetCode again which languages it offers for the stored problems (--dry-run)
  uv run python -m blocks link sql        ask the AI which propositions each problem turns on; writes problems[].props
                                          into the curriculum file (--dry-run, --block S2.1, --jobs 6, --model sonnet)
"""
from __future__ import annotations

import argparse
import json
import sys

from . import config, curriculum, db, importer


def _rebuild(con, track=None) -> None:
    try:
        from . import engine
        print("rebuild:", engine.rebuild(con, track))
        print("history re-graded:", engine.regrade(con, track))
    except ImportError as e:
        print(f"(engine not available, skipped rebuild: {e})")


def cmd_serve(a) -> int:
    import uvicorn
    if a.open:
        import threading
        import webbrowser
        threading.Timer(0.8, lambda: webbrowser.open(f"http://{config.HOST}:{a.port}/")).start()
    uvicorn.run("blocks.web:app", host=config.HOST, port=a.port, reload=a.reload, log_level="warning")
    return 0


def cmd_init(a) -> int:
    con = db.connect()
    print("problems from lc cache:", importer.import_lc_cache(con))
    print("interview asks:", importer.import_asks(con))
    for f in sorted(config.CURRICULA.glob("*/curriculum.json")):
        print("curriculum:", curriculum.load_file(con, f))
    _rebuild(con)
    return 0


def cmd_load(a) -> int:
    con = db.connect()
    print("curriculum:", curriculum.load_file(con, a.file or curriculum.path_for(a.track)))
    _rebuild(con, a.track)
    return 0


def cmd_validate(a) -> int:
    errs = curriculum.validate(json.loads(open(a.file).read()))
    print("\n".join(errs) if errs else "valid")
    return 1 if errs else 0


def cmd_sync(a) -> int:
    con = db.connect()
    print("sync:", importer.sync_track(con, a.track, limit=a.limit))      # owner: importer
    return 0


def cmd_history(a) -> int:
    con = db.connect()
    print("interview asks:", importer.import_asks(con))
    print("solutions:", importer.import_solutions(con))
    print("history:", importer.import_history(con))
    return 0


def cmd_recredit(a) -> int:
    from . import engine
    con = db.connect()
    print("history re-credited:", engine.recredit(con, a.track))
    return 0


def cmd_regrade(a) -> int:
    from . import engine
    print("history re-graded:", engine.regrade(db.connect(), a.track))
    return 0


def cmd_roadmap(a) -> int:
    from pathlib import Path

    from . import roadmap
    con = db.connect()
    if a.md:
        out = Path(a.out) if a.out else config.ROOT / "docs" / "roadmaps" / f"{a.track}.md"
        out.parent.mkdir(parents=True, exist_ok=True)
        out.write_text(roadmap.to_markdown(con, a.track))
        print(f"wrote {out}")
        return 0
    rm = roadmap.roadmap(con, a.track, a.goal)
    print(f"{rm['track']['name']} roadmap to {rm['goal'] or 'the end'}: {rm['totals']['solid']} of "
          f"{rm['totals']['blocks']} blocks solid, about {rm['totals']['minutes'] // 60} h of work in all")
    marks = {"solid": "ok", "shaky": "~ ", "weak": "! ", "unseen": "  "}
    for s in rm["stages"]:
        m = s["milestone"]
        print(f"\n{m['id']} {m['name']}: {s['solid']}/{s['total']} solid, about {s['minutes'] // 60} h")
        for b in s["blocks"]:
            here = "   <- you are here" if rm["next"] and rm["next"]["block_id"] == b["id"] else ""
            print(f"  {b['step']:3} [{marks[b['state']]}] {b['code']:7} {b['short']}{here}")
        if s["checkpoint"]:
            print("      checkpoint (blind): " + ", ".join(str(p["num"]) for p in s["checkpoint"]))
    return 0


def cmd_link(a) -> int:
    from . import linker
    out = linker.link(a.track, only=a.block or None, workers=a.jobs, provider=a.provider, model=a.model,
                      redo=a.redo, dry_run=a.dry_run, write=not a.no_write)
    unlinked = out.pop("unlinked_traps", [])
    print("link:", out)
    if unlinked:
        print(f"traps no problem springs ({len(unlinked)}): {' '.join(unlinked[:40])}{' ...' if len(unlinked) > 40 else ''}")
    if out.get("written"):
        print(f"next: uv run python -m blocks load {a.track}")
    return 1 if out.get("failed") else 0


def cmd_testbank(a) -> int:
    con = db.connect()
    print("testbank:", importer.import_testbank(con, limit_per_problem=a.limit))
    return 0


def main(argv=None) -> int:
    p = argparse.ArgumentParser(prog="blocks", description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd")
    s = sub.add_parser("serve"); s.set_defaults(fn=cmd_serve)
    for q in (p, s):
        q.add_argument("--port", type=int, default=config.PORT)
        q.add_argument("--reload", action="store_true")
        q.add_argument("--open", action="store_true", help="open the browser")
    sub.add_parser("init").set_defaults(fn=cmd_init)
    s = sub.add_parser("load"); s.add_argument("track"); s.add_argument("--file"); s.set_defaults(fn=cmd_load)
    s = sub.add_parser("validate"); s.add_argument("file"); s.set_defaults(fn=cmd_validate)
    s = sub.add_parser("sync"); s.add_argument("track"); s.add_argument("--limit", type=int, default=0); s.set_defaults(fn=cmd_sync)
    sub.add_parser("history").set_defaults(fn=cmd_history)
    s = sub.add_parser("roadmap"); s.add_argument("track"); s.add_argument("--goal"); s.add_argument("--md", action="store_true")
    s.add_argument("--out"); s.set_defaults(fn=cmd_roadmap)
    s = sub.add_parser("recredit"); s.add_argument("track", nargs="?"); s.set_defaults(fn=cmd_recredit)
    s = sub.add_parser("regrade"); s.add_argument("track", nargs="?"); s.set_defaults(fn=cmd_regrade)
    s = sub.add_parser("testbank"); s.add_argument("--limit", type=int, default=60); s.set_defaults(fn=cmd_testbank)
    s = sub.add_parser("refresh"); s.add_argument("track", nargs="?", default="sql"); s.add_argument("--slug", action="append")
    s.add_argument("--dry-run", action="store_true")
    s.set_defaults(fn=lambda a: print("refresh:", importer.refresh_offers(db.connect(), a.track, slugs=a.slug,
                                                                          dry_run=a.dry_run)) or 0)
    s = sub.add_parser("link"); s.add_argument("track"); s.add_argument("--block", action="append")
    s.add_argument("--jobs", type=int, default=6); s.add_argument("--provider", default="claude-cli")
    s.add_argument("--model", default="sonnet"); s.add_argument("--redo", action="store_true")
    s.add_argument("--dry-run", action="store_true"); s.add_argument("--no-write", action="store_true")
    s.set_defaults(fn=cmd_link)
    a = p.parse_args(argv)
    return (getattr(a, "fn", None) or cmd_serve)(a)


if __name__ == "__main__":
    sys.exit(main())
