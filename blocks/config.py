"""Paths and settings. Everything is local; nothing here is a secret."""
from __future__ import annotations

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent          # the repository
DATA = Path(os.environ.get("BLOCKS_DATA", ROOT / "data"))
DB_PATH = Path(os.environ.get("BLOCKS_DB", DATA / "blocks.db"))
CURRICULA = ROOT / "curricula"                          # curricula/<track>/curriculum.json
WORKSPACE = Path(os.environ.get("BLOCKS_WORKSPACE", ROOT / "workspace"))                          # workspace/<track>/<num>. <title>.<ext>: your solutions
STATIC = Path(__file__).resolve().parent / "static"

HOST = "127.0.0.1"
PORT = int(os.environ.get("BLOCKS_PORT", "8620"))

# Read-only sources from the lc app (never written to).
LC_REPO = Path(os.environ.get("LC_REPO", Path.home() / "Projects" / "lc"))
LC_CACHE = Path(os.environ.get("LC_CACHE", Path.home() / ".cache" / "lc2"))

TRACK_EXT = {"sql": ".sql", "dsa": ".py"}
TRACK_LANG = {"sql": "postgresql", "dsa": "python3"}    # the track's language; a SQL problem LeetCode offers only
SQL_DIALECTS = ("postgresql", "mysql")                  # in MySQL stays mysql (CONTRACT section 9)

# The app's private PostgreSQL for local runs of PostgreSQL code (blocks/pgrun.py): its own cluster under
# data/pg on its own port, loopback only. Never the machine's server on 5432.
PG_BIN = Path(os.environ.get("BLOCKS_PG_BIN", "/opt/homebrew/opt/postgresql@18/bin"))
PG_DIR = Path(os.environ.get("BLOCKS_PG_DIR", DATA / "pg"))
PG_PORT = int(os.environ.get("BLOCKS_PG_PORT", "5442"))
