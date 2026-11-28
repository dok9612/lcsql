"""Run a PostgreSQL query locally, on a real PostgreSQL, against one example's tables (CONTRACT section 9).

The app owns a private cluster: binaries from config.PG_BIN, data directory config.PG_DIR (data/pg), port
config.PG_PORT (5442), listening on 127.0.0.1 only, no unix socket. It is initialised on first use, started when it
is not accepting connections, and left running between requests. It is never the machine's own server.

    ensure_running()                     initdb on first use, start the server when it is down
    stop()                               stop the server (tests, the CLI)
    run(query, case, schema, timeout)    -> {"headers": [...], "values": [[...]]} or {"error": str, "symptom": tag}
    column_types(meta)                   -> {table: {column: type}} for run(), from a problem's metadata
    results_match / symptoms             sqlrun's comparison, with PostgreSQL's booleans made comparable

Two roles. `blocks_admin`, the cluster's superuser, creates the role and the database below and nothing else; it
logs in with a password kept in <data dir>/blocks.secret (the data directory is readable by its owner only).
`learner` runs every query: no superuser, no createdb, no createrole, and it may connect only to the scratch
database `blocks` (trusted on 127.0.0.1: it can do nothing there that a learner's query cannot).

A run connects as `learner`, creates a schema with a random name, builds the example's tables in it (identifiers
folded to lower case, as PostgreSQL folds the unquoted names LeetCode creates, except the columns of a table the
schema does not declare; columns in the order the problem's schema declares them; for a problem LeetCode offers in
MySQL only, the MySQL types of its schema mapped to PostgreSQL's), points search_path at that schema only, sets a
statement timeout, runs the learner's script
and drops the schema whatever happened. The script's results are received in chunks, so a runaway query stops at
MAX_ROWS rows instead of filling memory. A script that only defines a function (LeetCode's function problems) is
called with the example's arguments: `SELECT * FROM f(args)`.

    uv run python -m blocks.pgrun [status | start | stop]
"""
from __future__ import annotations

import fcntl
import glob
import json
import os
import re
import secrets
import select
import shutil
import socket
import subprocess
import sys
import threading
import time
from contextlib import contextmanager
from pathlib import Path

import psycopg
from psycopg import pq, sql

from . import config, sqlrun

ADMIN = "blocks_admin"          # the cluster's superuser: creates the role and the database, nothing else
ROLE = "learner"                # runs every query: no superuser, no createdb, no createrole
DATABASE = "blocks"
TIME_LIMIT = 5.0                # seconds per statement
MAX_ROWS = sqlrun.MAX_ROWS
MAX_CHARS = 4_000_000           # characters of result text one run may return
MAX_RUNS = 8                    # runs at the same time in one process (the server takes 20 connections)
CHUNK = 500                     # rows received at a time
START_WAIT = 30                 # seconds pg_ctl waits for the server
SECRET = "blocks.secret"        # in the data directory: the admin role's password
INSTALL = "Install it with `brew install postgresql@18`, or point BLOCKS_PG_BIN at a PostgreSQL bin directory."

SETTINGS = """
# --- blocks (written by blocks/pgrun.py at initdb) ---
listen_addresses = '127.0.0.1'      # loopback only
unix_socket_directories = ''        # no unix socket
max_connections = 20
shared_buffers = 32MB
synchronous_commit = off            # scratch data only
timezone = 'UTC'
datestyle = 'iso, mdy'              # LeetCode's example data writes some dates as 4/1/2006
log_min_messages = warning
"""

HBA = """# blocks (written by blocks/pgrun.py): TCP on 127.0.0.1 only, no unix socket.
# learner runs the learner's code and reaches only the scratch database; blocks_admin needs the password in blocks.secret.
host    blocks          learner                 127.0.0.1/32            trust
host    all             blocks_admin            127.0.0.1/32            scram-sha-256
"""

# SQLSTATEs that mean "it did not parse": syntax_error and its class's generic code. The rest of class 42 (undefined
# column / table / function, grouping, datatype mismatch, ...) and every other class happen after parsing: run-time.
_SYNTAX_STATES = {"42601", "42000"}
_CANCELED = "57014"             # statement timeout, or the watchdog's cancel
_KEPT_FIELDS = ("LINE ", "DETAIL:", "HINT:")    # what of libpq's message is kept after its first line
_CHANGES = re.compile(r"(UPDATE|DELETE|INSERT|MERGE)\b")

_INT_OIDS = {20, 21, 23, 26}    # int8, int2, int4, oid
_FLOAT_OIDS = {700, 701}
_NUMERIC_OID, _BOOL_OID = 1700, 16
_ROWS = (pq.ExecStatus.SINGLE_TUPLE, pq.ExecStatus.TUPLES_CHUNK)

_lock = threading.Lock()
_ready: set[tuple[str, int]] = set()    # (data directory, port) known to be up and provisioned in this process
_slots = threading.BoundedSemaphore(MAX_RUNS)


class PgUnavailable(Exception):
    """The local PostgreSQL cannot be used (not installed, will not start, the port belongs to something else)."""


# ───────────────────────── the cluster ─────────────────────────

def _bin(name: str) -> str:
    path = Path(config.PG_BIN) / name
    if not path.is_file():
        raise PgUnavailable(f"PostgreSQL was not found ({path} is missing), so PostgreSQL code cannot run here. "
                            + INSTALL)
    return str(path)


def _env() -> dict:
    """The environment of initdb / pg_ctl / postgres. Without a valid locale the postmaster dies on macOS with
    "postmaster became multithreaded during startup"; libpq's PG* variables must not redirect pg_ctl."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
    env.update(LC_ALL="en_US.UTF-8", LANG="en_US.UTF-8")
    return env


def _secret() -> str | None:
    try:
        return (Path(config.PG_DIR) / SECRET).read_text(encoding="utf-8").strip() or None
    except OSError:
        return None


def _write_private(path: Path, text: str) -> None:
    """Write a file only its owner can read."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as handle:
        handle.write(text)
    os.chmod(path, 0o600)


def _connect(user: str, dbname: str = DATABASE, autocommit: bool = False) -> psycopg.Connection:
    password = _secret() if user == ADMIN else None
    return psycopg.connect(host="127.0.0.1", port=int(config.PG_PORT), dbname=dbname, user=user, connect_timeout=5,
                           autocommit=autocommit, client_encoding="utf8", application_name="blocks",
                           sslmode="disable", gssencmode="disable", **({"password": password} if password else {}))


@contextmanager
def _file_lock():
    """One process at a time initialises, secures or starts the cluster."""
    path = Path(config.PG_DIR).with_name(Path(config.PG_DIR).name + ".lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def _port_open() -> bool:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.settimeout(1.0)
        return s.connect_ex(("127.0.0.1", int(config.PG_PORT))) == 0


def _accepting() -> bool:
    """Is OUR server accepting connections on the port? Raises PgUnavailable when something else holds the port, or
    when our server refuses the admin login."""
    deadline = time.monotonic() + 10
    while True:
        try:
            with _connect(ADMIN, "postgres", autocommit=True) as conn:
                where = conn.execute("SHOW data_directory").fetchone()[0]
        except psycopg.OperationalError as e:
            if not _port_open():
                return False
            text = str(e)
            starting = getattr(e, "sqlstate", None) == "57P03" or "starting up" in text or "shutting down" in text
            if starting and time.monotonic() < deadline:
                time.sleep(0.2)
                continue
            running = _postmaster()
            if running and running[1] == int(config.PG_PORT) and re.search(r"password|authentication", text):
                raise PgUnavailable(f"The local PostgreSQL in {config.PG_DIR} refused the app's admin login "
                                    f"({SECRET} is missing or does not match). Stop it with `uv run python -m "
                                    "blocks.pgrun stop`, move the directory away, and it is created again.") from None
            raise PgUnavailable(f"Port {config.PG_PORT} on 127.0.0.1 is held by something that is not this app's "
                                "PostgreSQL. Set BLOCKS_PG_PORT to a free port.") from None
        if os.path.realpath(where) != os.path.realpath(config.PG_DIR):
            raise PgUnavailable(f"Port {config.PG_PORT} belongs to another PostgreSQL (data directory {where}). "
                                "Set BLOCKS_PG_PORT to a free port.")
        return True


def _wrote(pid: int, lines: list[str]) -> bool:
    """Is process `pid` the postmaster that wrote this postmaster.pid? After a crash or a reboot the pid it names is
    gone, or the system has given it to another program, which can be another PostgreSQL's process (this machine
    runs several): its start time then differs from the one the file records (line 3). When it cannot be told,
    the answer is yes: removing a live server's pid file would make it shut down."""
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        pass                                                   # another user's process: ps says what it is
    try:
        r = subprocess.run(["/bin/ps", "-p", str(pid), "-o", "lstart=,command="], capture_output=True, text=True,
                           timeout=10, env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return True
    fields = r.stdout.split(None, 5)                           # Fri Nov 27 11:07:33 2026 /path/postgres -D ...
    if not fields:
        return r.returncode == 0                               # ps knows no such process: it has just exited
    if len(fields) < 6:
        return True
    if "postgres" not in fields[5]:
        return False
    try:
        started = time.mktime(time.strptime(" ".join(fields[:5]), "%a %b %d %H:%M:%S %Y"))
        recorded = int(lines[2])
    except (ValueError, IndexError, OverflowError):
        return True
    gap = abs(started - recorded)
    return gap <= 30 or abs(gap - 3600) <= 30                  # an hour off: a clock change between the two


def _postmaster() -> tuple[int, int] | None:
    """(pid, port) of the live postmaster of the data directory. A postmaster.pid left behind by a crash (its pid
    is gone, or now belongs to another program) is removed: the postmaster would refuse to start beside it."""
    pidfile = Path(config.PG_DIR) / "postmaster.pid"
    try:
        lines = pidfile.read_text().split("\n")
        pid = int(lines[0])
    except (OSError, ValueError, IndexError):
        return None
    if _wrote(pid, lines):
        try:
            return pid, int(lines[3])
        except (ValueError, IndexError):
            return pid, 0                                      # still writing its pid file
    pidfile.unlink(missing_ok=True)
    return None


def _initdb() -> None:
    """Create the cluster: built beside the data directory and renamed into place, so an interrupted initdb never
    leaves half a cluster under the real name. The admin role gets a random password, kept in blocks.secret."""
    target = Path(config.PG_DIR)
    if target.exists() and any(target.iterdir()):
        raise PgUnavailable(f"{target} exists but is not a PostgreSQL data directory. Move it away and try again.")
    target.parent.mkdir(parents=True, exist_ok=True)
    for stale in target.parent.glob(glob.escape(target.name) + ".init-*"):
        shutil.rmtree(stale, ignore_errors=True)
    building = target.with_name(f"{target.name}.init-{os.getpid()}")
    password = secrets.token_urlsafe(24)
    pwfile = target.with_name(f".{target.name}.pw-{os.getpid()}")
    _write_private(pwfile, password + "\n")
    try:
        r = subprocess.run([_bin("initdb"), "-D", str(building), "-U", ADMIN, "--auth=scram-sha-256",
                            f"--pwfile={pwfile}", "--encoding=UTF8", "--locale-provider=icu", "--icu-locale=en-US",
                            "--locale=en_US.UTF-8"], env=_env(), capture_output=True, text=True)
    finally:
        pwfile.unlink(missing_ok=True)
    if r.returncode != 0:
        shutil.rmtree(building, ignore_errors=True)
        raise PgUnavailable("initdb failed: " + (r.stderr.strip() or r.stdout.strip())[-600:])
    with open(building / "postgresql.conf", "a", encoding="utf-8") as conf:
        conf.write(SETTINGS)
    _write_private(building / "pg_hba.conf", HBA)
    _write_private(building / SECRET, password + "\n")
    if target.exists():
        target.rmdir()                                         # an empty directory
    os.rename(building, target)


def _secure() -> None:
    """A cluster from before the admin role had a password (every login trusted on 127.0.0.1): give it one, kept in
    blocks.secret, and the pg_hba.conf above. Nothing to do on a cluster this module created."""
    hba = Path(config.PG_DIR) / "pg_hba.conf"
    try:
        if hba.read_text(encoding="utf-8") == HBA and _secret():
            return
    except OSError:
        pass
    password = _secret() or secrets.token_urlsafe(24)
    _write_private(Path(config.PG_DIR) / SECRET, password + "\n")
    with _connect(ADMIN, "postgres", autocommit=True) as conn:
        verifier = conn.pgconn.encrypt_password(password.encode(), ADMIN.encode(), b"scram-sha-256").decode()
        conn.execute(sql.SQL("ALTER ROLE {} PASSWORD {}").format(sql.Identifier(ADMIN), sql.Literal(verifier)))
        _write_private(hba, HBA)
        conn.execute("SELECT pg_reload_conf()")


def _start() -> None:
    """Start the postmaster on the port, on 127.0.0.1 only and without a unix socket whatever postgresql.conf says.
    The data directory is passed as an absolute path, which its process's command line then shows."""
    where = Path(config.PG_DIR).absolute()
    log = where / "server.log"
    options = f"-p {int(config.PG_PORT)} -c listen_addresses=127.0.0.1 -c unix_socket_directories=''"
    r = subprocess.run([_bin("pg_ctl"), "-D", str(where), "-l", str(log), "-w", "-t", str(START_WAIT),
                        "-o", options, "start"], env=_env(), capture_output=True, text=True)
    if r.returncode != 0:
        try:
            tail = "\n".join(log.read_text(errors="replace").strip().split("\n")[-6:])
        except OSError:
            tail = r.stderr.strip() or r.stdout.strip()
        raise PgUnavailable(f"The local PostgreSQL did not start on port {config.PG_PORT}:\n{tail}")


def _came_up() -> bool:
    """Wait for a postmaster that is starting (or stopping) to accept connections; False when it does not."""
    deadline = time.monotonic() + START_WAIT
    while time.monotonic() < deadline:
        if _accepting():
            return True
        if _postmaster() is None:
            return False
        time.sleep(0.25)
    return False


def _provision() -> None:
    """The role that runs learner code and its database. Safe to repeat."""
    with _connect(ADMIN, "postgres", autocommit=True) as conn:
        role, database = sql.Identifier(ROLE), sql.Identifier(DATABASE)
        if conn.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (ROLE,)).fetchone() is None:
            conn.execute(sql.SQL("CREATE ROLE {} LOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS")
                         .format(role))
        if conn.execute("SELECT 1 FROM pg_database WHERE datname = %s", (DATABASE,)).fetchone() is None:
            conn.execute(sql.SQL("CREATE DATABASE {}").format(database))
        conn.execute(sql.SQL("REVOKE ALL ON DATABASE {} FROM PUBLIC").format(database))
        conn.execute(sql.SQL("GRANT CONNECT, CREATE, TEMPORARY ON DATABASE {} TO {}").format(database, role))
        for other in ("postgres", "template1"):
            conn.execute(sql.SQL("REVOKE CONNECT ON DATABASE {} FROM PUBLIC").format(sql.Identifier(other)))
        # A role may give itself session defaults (ALTER ROLE learner SET ...), and a learner's script runs as that
        # role: forget any it gave itself, then set the one it may not change.
        conn.execute(sql.SQL("ALTER ROLE {} RESET ALL").format(role))
        conn.execute(sql.SQL("ALTER ROLE {} SET temp_file_limit = '256MB'").format(role))   # a runaway sort's disk
    with _connect(ADMIN, autocommit=True) as conn:
        conn.execute("REVOKE CREATE ON SCHEMA public FROM PUBLIC")


def _sweep() -> None:
    """Drop the schemas runs left behind (a run interrupted by a crash, or schemas a learner's script created besides
    its own), but only while no learner session is connected: then no run is in progress anywhere, and a run that
    starts meanwhile creates a new schema, never one of these."""
    with _connect(ADMIN, autocommit=True) as conn:
        if conn.execute("SELECT count(*) FROM pg_stat_activity WHERE usename = %s", (ROLE,)).fetchone()[0]:
            return
        left = conn.execute("SELECT n.nspname FROM pg_namespace n JOIN pg_roles r ON r.oid = n.nspowner"
                            " WHERE r.rolname = %s", (ROLE,)).fetchall()
        for (name,) in left:
            conn.execute(sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(name)))


def ensure_running() -> None:
    """Make the app's PostgreSQL usable: initdb on first use, start it when it is not accepting connections, create
    the learner role and database. Cheap once it has succeeded in this process. Raises PgUnavailable."""
    key = (str(config.PG_DIR), int(config.PG_PORT))
    if key in _ready:
        return
    with _lock, _file_lock():
        if key in _ready:
            return
        for name in ("initdb", "pg_ctl", "postgres"):
            _bin(name)
        if not (Path(config.PG_DIR) / "PG_VERSION").is_file():
            _initdb()
        if not _accepting():
            running = _postmaster()                            # also clears a stale postmaster.pid
            if running and running[1] not in (0, int(config.PG_PORT)):
                _stop()                                        # ours, but started on another port
                running = None
            if running is None or not _came_up():
                _start()
            if not _accepting():
                raise PgUnavailable(f"The local PostgreSQL started but does not answer on port {config.PG_PORT}.")
        _secure()
        _provision()
        _sweep()
        _ready.add(key)


def _stop() -> bool:
    if _postmaster() is None:
        return False
    r = subprocess.run([_bin("pg_ctl"), "-D", str(config.PG_DIR), "-m", "fast", "-w", "-t", str(START_WAIT), "stop"],
                       env=_env(), capture_output=True, text=True)
    return r.returncode == 0


def stop() -> bool:
    """Stop the app's PostgreSQL if it is running; True when it was stopped."""
    with _lock, _file_lock():
        _ready.discard((str(config.PG_DIR), int(config.PG_PORT)))
        if not (Path(config.PG_DIR) / "PG_VERSION").is_file():
            return False
        return _stop()


def status() -> dict:
    initialised = (Path(config.PG_DIR) / "PG_VERSION").is_file()
    running = bool(initialised and _postmaster())
    return {"dir": str(config.PG_DIR), "port": int(config.PG_PORT), "initialised": initialised, "running": running}


# ───────────────────────── types ─────────────────────────

_INT_TYPES = {"int": "integer", "integer": "integer", "mediumint": "integer", "int4": "integer", "serial": "integer",
              "year": "integer", "tinyint": "smallint", "smallint": "smallint", "int2": "smallint",
              "bigint": "bigint", "int8": "bigint", "bigserial": "bigint"}
_FLOAT_TYPES = {"float", "double", "double precision", "real", "float4", "float8"}
_TEXT_TYPES = {"text", "tinytext", "mediumtext", "longtext", "enum", "set"}
_INT_RANGE = {"smallint": 32_767, "integer": 2_147_483_647, "bigint": 9_223_372_036_854_775_807}
_DATE = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}$")
_DATETIME = re.compile(r"^\d{4}-\d{1,2}-\d{1,2}[ T]\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?$")
_TIME = re.compile(r"^\d{1,2}:\d{2}(:\d{2}(\.\d+)?)?$")
_NUMBER = re.compile(r"^\s*[-+]?(\d+(\.\d*)?|\.\d+)([eE][-+]?\d+)?\s*$")


def pg_type(declared: str | None) -> str | None:
    """The PostgreSQL column type for a declared type, MySQL's spelling (LeetCode's database_schema) or
    PostgreSQL's; None when it is not a type this knows (the caller then infers one from the values).
    ENUM becomes text: PostgreSQL has no inline enum, and LeetCode's own PostgreSQL tables use varchar there."""
    if not declared or not isinstance(declared, str):
        return None
    text = re.sub(r"\b(unsigned|signed|zerofill)\b", " ", declared.strip().lower())
    m = re.match(r"^([a-z][a-z0-9 ]*?)\s*(?:\((.*)\))?\s*$", " ".join(text.split()))
    if not m:
        return None
    name, inside = m.group(1).strip(), m.group(2)
    numbers = [int(n) for n in re.findall(r"\d+", inside)] if inside and re.fullmatch(r"[\d\s,]+", inside) else []
    if name in _INT_TYPES:
        return _INT_TYPES[name]
    if name in ("decimal", "numeric", "dec", "fixed") or (name in _FLOAT_TYPES and len(numbers) == 2):
        if numbers and 1 <= numbers[0] <= 1000 and (len(numbers) == 1 or numbers[1] <= numbers[0]):
            return f"numeric({', '.join(str(n) for n in numbers[:2])})"
        return "numeric"
    if name in _FLOAT_TYPES:
        return "double precision"
    if name in ("varchar", "character varying", "nvarchar"):
        return f"varchar({numbers[0]})" if numbers and numbers[0] > 0 else "text"
    if name in ("char", "character", "nchar", "bpchar"):
        return f"char({numbers[0] if numbers and numbers[0] > 0 else 1})"
    if name in _TEXT_TYPES:
        return "text"
    if name == "date":
        return "date"
    if name in ("datetime", "timestamp", "timestamp without time zone"):
        return "timestamp"
    if name in ("time", "time without time zone"):
        return "time"
    if name in ("boolean", "bool"):
        return "boolean"
    return None


def infer_type(values: list) -> str:
    """A column type from the example's values, for a column the schema does not describe."""
    present = [v for v in values if v is not None]
    if not present:
        return "text"
    if all(isinstance(v, bool) for v in present):
        return "boolean"
    if all(isinstance(v, int) and not isinstance(v, bool) for v in present):
        return "bigint" if any(abs(v) > _INT_RANGE["integer"] for v in present) else "integer"
    if all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in present):
        return "numeric"
    if all(isinstance(v, str) for v in present):
        for pattern, name in ((_DATE, "date"), (_DATETIME, "timestamp"), (_TIME, "time")):
            if all(pattern.match(v.strip()) for v in present):
                return name
    return "text"


def _column_type(declared: str | None, values: list) -> str:
    """The declared type, widened where the example's own values would not fit it (LeetCode's MySQL is lenient
    with its example data; PostgreSQL would refuse the row)."""
    kind = pg_type(declared) or infer_type(values)
    present = [v for v in values if v is not None and not isinstance(v, bool)]
    texts = [v.strip() for v in present if isinstance(v, str)]
    if kind == "date" and any(_DATETIME.match(v) and not re.search(r"[ T]0?0:00(:00(\.0+)?)?$", v) for v in texts):
        return "timestamp"                                     # declared DATE, but the values carry a time of day
    if kind in _INT_RANGE or kind.startswith("numeric") or kind == "double precision":
        if any(isinstance(v, str) and v.strip() and not _NUMBER.match(v) for v in present):
            return "text"                                      # words in a number column
        numbers = [float(v) for v in present if isinstance(v, (int, float)) or (isinstance(v, str) and v.strip())]
        if kind in _INT_RANGE:
            if any(not n.is_integer() for n in numbers):
                return "numeric"
            biggest = max((abs(n) for n in numbers), default=0)
            for wider in ("smallint", "integer", "bigint"):
                if _INT_RANGE[wider] >= _INT_RANGE[kind] and biggest <= _INT_RANGE[wider]:
                    return wider
            return "numeric"
        m = re.fullmatch(r"numeric\((\d+)(?:, (\d+))?\)", kind)
        if m and any(abs(n) >= 10 ** (int(m.group(1)) - int(m.group(2) or 0)) for n in numbers):
            return "numeric"                                   # more integer digits than the declared precision
    m = re.fullmatch(r"(?:varchar|char)\((\d+)\)", kind)
    if m and any(len(str(v)) > int(m.group(1)) for v in present):
        return "text"                                          # MySQL's example data overflows the declared width
    return kind


def _leetcode_ddl_types(statements) -> dict:
    """{table: {column: type}} read from LeetCode's own PostgreSQL CREATE TABLE statements (meta["postgresql"]),
    lower-cased; only the column types pg_type() understands. That DDL is what LeetCode's PostgreSQL judge is built
    from, and it differs from the MySQL schema in places (a MySQL BOOLEAN column is `int` there)."""
    out: dict = {}
    for statement in statements if isinstance(statements, list) else []:
        if not isinstance(statement, str):
            continue
        for m in re.finditer(r"create\s+table\s+(?:if\s+not\s+exists\s+)?\"?(\w+)\"?\s*\(", statement, re.I):
            depth, end = 1, m.end()
            while end < len(statement) and depth:
                depth += {"(": 1, ")": -1}.get(statement[end], 0)
                end += 1
            columns = out.setdefault(m.group(1).lower(), {})
            for definition in re.split(r",(?![^()]*\))", statement[m.end():end - 1]):
                d = re.match(r"\s*\"?(\w+)\"?\s+([a-z][a-z0-9]*(?:\s+(?:precision|varying))?\s*(?:\([\d\s,]*\))?)",
                             definition, re.I)
                if d and d.group(1).lower() not in ("primary", "foreign", "constraint", "unique", "check", "key"):
                    kind = pg_type(d.group(2))
                    if kind:
                        columns[d.group(1).lower()] = kind
    return out


def column_types(meta: dict | None) -> dict:
    """{table: {column: type}} for run(), keys lower-cased, columns in the order the problem declares them: the
    problem's meta["database_schema"] (MySQL type names), with the type LeetCode's own PostgreSQL DDL gives a column
    where it has one."""
    meta = meta if isinstance(meta, dict) else {}
    out: dict = {}
    schema = meta.get("database_schema")
    for table, columns in (schema.items() if isinstance(schema, dict) else []):
        if isinstance(columns, dict):
            out[str(table).lower()] = {str(c).lower(): t for c, t in columns.items()}
    for table, columns in _leetcode_ddl_types(meta.get("postgresql")).items():
        out.setdefault(table, {}).update(columns)
    return out


# ───────────────────────── building the example's tables ─────────────────────────

def _layout(case: dict, schema: dict) -> list[tuple[str, list[str], list[str], list[list]]]:
    """The example's tables as (name, columns, types, rows), names lower-cased. A table's columns come in the order
    the schema declares them (LeetCode creates its tables from that DDL, and `SELECT *` shows that order), then any
    the schema does not name; each row is put in that order. A table the schema declares and the example leaves
    out is created empty. A table the schema does not declare at all (a problem whose columns change from one test
    case to the next, such as a dynamic unpivot, declares none) keeps its column names as the example writes them:
    they are data the answer reports ('LC_Store'), which a query reads back from the catalog or from to_jsonb(row),
    and it cannot name them anyway."""
    headers, rows = case.get("headers") or {}, case.get("rows") or {}
    declared = {str(t).lower(): {str(c).lower(): kind for c, kind in (cols or {}).items()}
                for t, cols in (schema or {}).items() if isinstance(cols, dict)}
    rows_of = {str(t).lower(): r or [] for t, r in rows.items()}
    given = {str(t).lower(): [str(c).lower() if str(t).lower() in declared else str(c) for c in cols or []]
             for t, cols in headers.items()}
    out = []
    for name in list(given) + [t for t in declared if t not in given]:
        known = declared.get(name, {})
        names = given.get(name, list(known))
        columns = [c for c in known if c in names] + [c for c in dict.fromkeys(names) if c not in known]
        index = [names.index(c) for c in columns]
        values = [[row[k] if k < len(row) else None for k in index] for row in rows_of.get(name, []) if
                  isinstance(row, list)] if name in given else []
        kinds = [_column_type(known.get(c), [row[i] for row in values]) for i, c in enumerate(columns)]
        out.append((name, columns, kinds, values))
    return out


def _param(value, kind: str):
    """An example's value as the text PostgreSQL parses into a column of type `kind` (MySQL-style values load:
    '2019-01-01' into a date, 1 into a boolean, true into an integer)."""
    if value is None:
        return None
    textual = kind == "text" or kind.startswith(("varchar", "char"))
    if isinstance(value, bool):
        return ("true" if value else "false") if kind == "boolean" or textual else str(int(value))
    if isinstance(value, float) and value.is_integer() and kind in _INT_RANGE:
        return str(int(value))
    if isinstance(value, (int, float)):
        return repr(value)
    if isinstance(value, str):
        return None if not textual and not value.strip() else value
    return json.dumps(value, ensure_ascii=False)


def _load(cur: psycopg.Cursor, case: dict, schema: dict) -> None:
    """Create the example's tables in the current schema and insert their rows."""
    for name, columns, kinds, values in _layout(case, schema):
        table = sql.Identifier(name)
        cur.execute(sql.SQL("CREATE TABLE {} ({})").format(table, sql.SQL(", ").join(
            sql.SQL("{} {}").format(sql.Identifier(col), sql.SQL(kind)) for col, kind in zip(columns, kinds))))
        if values and columns:
            insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                table, sql.SQL(", ").join(map(sql.Identifier, columns)),
                sql.SQL(", ").join(sql.SQL("%s::{}").format(sql.SQL(kind)) for kind in kinds))
            cur.executemany(insert, [[_param(v, kind) for v, kind in zip(row, kinds)] for row in values])


# ───────────────────────── running the learner's script ─────────────────────────

class _ServerError(Exception):
    """PostgreSQL refused or stopped a statement: its SQLSTATE and its message as psql would print it."""

    def __init__(self, state: str, message: str):
        super().__init__(message)
        self.state = state


def _message(text: str) -> str:
    """PostgreSQL's error as psql prints it, cut to what helps the learner: its first line (without "ERROR:"), the
    LINE / caret lines that point into the script, and DETAIL and HINT. QUERY and CONTEXT (the statement inside a
    function again, the function's internals) are left out."""
    lines = text.strip().split("\n")
    kept, keep = [re.sub(r"^(ERROR|FATAL|PANIC):\s+", "", lines[0])], True
    for line in lines[1:]:
        if line.startswith(_KEPT_FIELDS):
            keep = True
        elif re.match(r"[A-Z][A-Z ]*:  ", line):              # QUERY:, CONTEXT:, LOCATION: ...
            keep = False
        if keep:
            kept.append(line)
    return "\n".join(kept).rstrip()


def _value(raw: bytes | None, oid: int):
    """A result cell (PostgreSQL's text output) as a JSON value: integers as numbers, booleans as booleans, a
    fractional numeric as PostgreSQL prints it ('1.50', compared as a number), everything else as PostgreSQL prints
    it ('2019-01-01', '2019-01-01 10:00:00')."""
    if raw is None:
        return None
    text = bytes(raw).decode("utf-8", "replace")
    if oid == _BOOL_OID:
        return text == "t"
    if oid in _INT_OIDS:
        return int(text)
    if oid in _FLOAT_OIDS:
        return text if text in ("NaN", "Infinity", "-Infinity") else float(text)
    if oid == _NUMERIC_OID and re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


def _wait(pgconn: pq.PGconn, write: bool = False) -> None:
    """Wait (without holding the GIL, so other requests and the watchdog run) until the server's socket can be read,
    or written; then take in what arrived."""
    fd = pgconn.socket
    readable, _, _ = select.select([fd], [fd] if write else [], [], 1.0)
    if readable:
        pgconn.consume_input()                                 # OperationalError when the connection is gone


def _send(pgconn: pq.PGconn) -> None:
    while pgconn.flush():
        _wait(pgconn, write=True)


def _result(pgconn: pq.PGconn) -> pq.PGresult | None:
    """The next result of the running script (None when it is done), waiting for it on the socket. libpq's own
    blocking wait would hold the GIL and stop every other thread of the app for as long as the query runs."""
    while pgconn.is_busy():
        _wait(pgconn)
    return pgconn.get_result()


def _stream(conn: psycopg.Connection, script: str) -> tuple[dict | None, bool]:
    """Run a script (one or more statements, sent as it is: the simple query protocol) and receive its results in
    chunks, so that a runaway query is cancelled at MAX_ROWS rows or MAX_CHARS characters instead of filling this
    process's memory. Returns the last table a statement produced (None when none did) and whether a statement
    changed rows. Raises _ServerError for PostgreSQL's first error, sqlrun.SqlError for a result too large."""
    pgconn = conn.pgconn                                       # in non-blocking mode, as psycopg keeps it
    table = current = failure = None
    changed = too_big = False
    kept = 0
    pgconn.send_query(script.encode("utf-8"))
    if psycopg.capabilities.has_stream_chunked():
        pgconn.set_chunked_rows_mode(CHUNK)
    else:
        pgconn.set_single_row_mode()
    _send(pgconn)
    while (res := _result(pgconn)) is not None:
        try:
            status = res.status
            if status in _ROWS or status == pq.ExecStatus.TUPLES_OK:
                if current is None:
                    oids = [res.ftype(c) for c in range(res.nfields)]
                    current = {"headers": [(res.fname(c) or b"").decode("utf-8", "replace")
                                           for c in range(res.nfields)], "values": []}
                if not too_big and failure is None:
                    for r in range(res.ntuples):
                        row = [_value(res.get_value(r, c), oid) for c, oid in enumerate(oids)]
                        kept += sum(len(str(v)) for v in row)
                        current["values"].append(row)
                    if len(current["values"]) > MAX_ROWS or kept > MAX_CHARS:
                        too_big = True
                        conn.cancel()
                if status == pq.ExecStatus.TUPLES_OK:          # the end of this statement's rows
                    table, current = current, None
            elif status == pq.ExecStatus.COMMAND_OK:
                changed = changed or bool(_CHANGES.match((res.command_status or b"").decode()))
            elif status == pq.ExecStatus.COPY_IN:
                failure = failure or _ServerError("0A000", "COPY ... FROM STDIN cannot be used here: there is no "
                                                           "client file to read.")
                while not pgconn.put_copy_end(b"not available"):
                    _wait(pgconn, write=True)
                _send(pgconn)
            elif status == pq.ExecStatus.COPY_OUT:
                while (got := pgconn.get_copy_data(1)[0]) >= 0:
                    if got == 0:
                        _wait(pgconn)
            elif status in (pq.ExecStatus.FATAL_ERROR, pq.ExecStatus.BAD_RESPONSE) and failure is None:
                state = (res.error_field(pq.DiagnosticField.SQLSTATE) or b"").decode()
                failure = _ServerError(state, _message((res.error_message or b"").decode("utf-8", "replace")))
        finally:
            res.clear()
    if too_big:
        raise sqlrun.SqlError(f"The query returned more than {MAX_ROWS:,} rows (or {MAX_CHARS:,} characters).")
    if failure is not None:
        if conn.closed:
            raise psycopg.OperationalError(str(failure))
        raise failure
    return table, changed


def _without_comments(query: str) -> str:
    """The script with comments and string contents blanked: enough to see which statements it holds."""
    return re.sub(r"--[^\n]*|/\*.*?\*/|\$(\w*)\$.*?\$\1\$|'(?:[^']|'')*'", " ", query, flags=re.S)


def _arguments(case: dict, names: list[str], count: int) -> list:
    """The example's values for a function's parameters: by name where the example names them, else in order."""
    extra = {k: v for k, v in case.items() if k not in ("headers", "rows")}
    given = extra.get("argument", extra) if set(extra) <= {"argument"} else extra
    if isinstance(given, dict):
        by_name = {str(k).lower(): v for k, v in given.items()}
        if count and len(names) == count and all(n.lower() in by_name for n in names):
            return [by_name[n.lower()] for n in names]
        given = list(given.values())
    given = given if isinstance(given, list) else [given]
    if len(given) != count:
        raise sqlrun.SqlError(f"The function takes {count} argument{'' if count == 1 else 's'}, but the example "
                              f"gives {len(given)}.")
    return given


def _call_function(conn: psycopg.Connection, cur: psycopg.Cursor, schema: str, case: dict) -> dict | None:
    """LeetCode's function problems: the script only defined a function, so call the newest one in the scratch
    schema with the example's arguments (`SELECT * FROM f(args)`), as LeetCode's judge does. None when the script
    defined none."""
    # The names of its input parameters: proargnames also names the OUT / TABLE columns, proargmodes says which.
    cur.execute("SELECT p.proname, p.prokind,"
                " CASE WHEN p.proargmodes IS NULL THEN coalesce(p.proargnames, '{}') ELSE ARRAY("
                "  SELECT a.name FROM unnest(p.proargnames, p.proargmodes::text[]) WITH ORDINALITY AS a(name, mode, k)"
                "  WHERE a.mode IN ('i', 'b', 'v') ORDER BY a.k) END,"
                " ARRAY(SELECT format_type(a.t, NULL) FROM unnest(p.proargtypes::oid[]) WITH ORDINALITY AS a(t, k)"
                " ORDER BY a.k), p.pronargs"
                " FROM pg_proc p JOIN pg_namespace n ON n.oid = p.pronamespace WHERE n.nspname = %s"
                " ORDER BY p.oid DESC LIMIT 1", (schema,))
    found = cur.fetchone()
    if found is None:
        return None
    name, kind, names, kinds, count = found
    values = _arguments(case, list(names or []), count)
    arguments = sql.SQL(", ").join(
        sql.SQL("{}::{}").format(sql.Literal(None if v is None else v if isinstance(v, str) else json.dumps(v)),
                                 sql.SQL(type_)) for v, type_ in zip(values, kinds))
    call = sql.SQL("CALL {}({})" if kind == "p" else "SELECT * FROM {}({})").format(sql.Identifier(name), arguments)
    table, _ = _stream(conn, call.as_string(conn))
    if table is None:
        return None
    shown = ", ".join("NULL" if v is None else str(v) for v in values)
    return {**table, "called": f"{name}({shown})"}


def _learner(conn: psycopg.Connection, cur: psycopg.Cursor, query: str, case: dict, schema: str) -> dict:
    """Run the learner's script; the table it produced."""
    plain = _without_comments(query)
    if not plain.replace(";", "").strip():
        raise sqlrun.SqlError("The query is empty.", "syntax_error")
    table, changed = _stream(conn, query)
    if table is None:
        table = _call_function(conn, cur, schema, case)
    if table is None and changed:                              # UPDATE / DELETE problems: the table afterwards
        m = None
        for m in re.finditer(r"\b(?:UPDATE|DELETE\s+FROM|INSERT\s+INTO|MERGE\s+INTO)\s+(?:ONLY\s+)?(\"[^\"]+\"|\w+)",
                             plain, re.I):
            pass
        if m:
            target = m.group(1)
            target = target[1:-1] if target.startswith('"') else target.lower()
            table, _ = _stream(conn, sql.SQL("SELECT * FROM {}").format(sql.Identifier(target)).as_string(conn))
    if table is None:
        raise sqlrun.SqlError("The query did not return a table.")
    return table


def _clean(message: str, schema: str) -> str:
    """PostgreSQL's message without the scratch schema's name."""
    return message.replace(f'"{schema}".', "").replace(f"{schema}.", "").strip()


def _failure(state: str, message: str, schema: str, timeout: float) -> dict:
    if state == _CANCELED:
        return {"error": f"Time limit: the query was still running after {timeout:g} s.", "symptom": "time_limit"}
    return {"error": _clean(message, schema) or "PostgreSQL reported an error without a message.",
            "symptom": "syntax_error" if state in _SYNTAX_STATES else "runtime_error"}


def _discard(conn: psycopg.Connection, schema: str) -> None:
    """Drop the scratch schema whatever state the run left the connection in, and close the connection."""
    drop = sql.SQL("DROP SCHEMA IF EXISTS {} CASCADE").format(sql.Identifier(schema))
    try:
        conn.rollback()
        conn.autocommit = True
        conn.execute("RESET ALL")                              # a committed SET statement_timeout must not stop the drop
        conn.execute(drop)
    except psycopg.Error:
        try:                                                   # the connection is gone or stuck: use another
            with _connect(ROLE, autocommit=True) as other:
                other.execute(drop)
        except psycopg.Error:
            pass                                               # the server is down; the next start sweeps it
    finally:
        try:
            conn.close()
        except psycopg.Error:
            pass


class _Setup(Exception):
    """The example's tables could not be built."""


def _run_once(query: str, case: dict, schema_types: dict, timeout: float) -> dict:
    conn = _connect(ROLE)                                      # OperationalError: the server is not there
    schema = "run_" + secrets.token_hex(8)
    watchdog = None
    try:
        with conn.cursor() as cur:
            try:
                cur.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
                cur.execute(sql.SQL("SET search_path TO {}").format(sql.Identifier(schema)))
                _load(cur, case, schema_types)
                cur.execute(sql.SQL("SET statement_timeout = {}").format(sql.Literal(int(timeout * 1000))))
            except psycopg.Error as e:
                if isinstance(e, psycopg.OperationalError) and (conn.closed or conn.broken):
                    raise
                raise _Setup(_clean(str(e), schema)) from None
            watchdog = threading.Timer(timeout + 2.0, conn.cancel)    # a script may switch its own timeout off
            watchdog.daemon = True
            watchdog.start()
            return _learner(conn, cur, query, case, schema)
    except _Setup as e:
        return {"error": f"The example's tables could not be built on PostgreSQL: {e}", "symptom": "unsupported"}
    except sqlrun.SqlError as e:
        return {"error": str(e), "symptom": e.symptom}
    except _ServerError as e:
        return _failure(e.state, str(e), schema, timeout)
    except psycopg.OperationalError as e:
        if conn.closed or conn.broken:
            return {"error": "The connection to the local PostgreSQL was lost while the query ran.",
                    "symptom": "unsupported" if watchdog is None else "runtime_error"}
        return _failure(getattr(e, "sqlstate", None) or "", str(e), schema, timeout)
    except psycopg.Error as e:
        return _failure(getattr(e, "sqlstate", None) or "", str(e), schema, timeout)
    finally:
        if watchdog is not None:
            watchdog.cancel()
            watchdog.join()                                    # never let a late cancel hit the cleanup
        _discard(conn, schema)


def run(query: str, case: dict | str, schema: dict | None = None, timeout: float = TIME_LIMIT) -> dict:
    """Run a PostgreSQL script on one example ({"headers": {table: [cols]}, "rows": {table: [[...]]}} plus the
    arguments of a function problem). `schema` is {table: {column: type}} (MySQL or PostgreSQL type names, see
    column_types); a column it does not describe gets a type inferred from the example's values.
    Returns {"headers": [...], "values": [[...]]}, or {"error": message, "symptom": tag} with tag
    syntax_error | runtime_error | time_limit, or `unsupported` when the example cannot be run here (PostgreSQL is
    not usable, or the example's tables cannot be built). When the script only defined a function, the table is
    what calling it returned and "called" names the call."""
    if isinstance(case, str):
        case = json.loads(case)
    try:
        ensure_running()
        if not _slots.acquire(timeout=120):
            return {"error": "The local PostgreSQL is busy with other runs; try again.", "symptom": "unsupported"}
        try:
            try:
                return _run_once(query, case, schema or {}, timeout)
            except psycopg.OperationalError:                   # stopped since this process last looked: once more
                _ready.discard((str(config.PG_DIR), int(config.PG_PORT)))
                ensure_running()
                return _run_once(query, case, schema or {}, timeout)
        finally:
            _slots.release()
    except PgUnavailable as e:
        return {"error": str(e), "symptom": "unsupported"}
    except psycopg.OperationalError as e:
        return {"error": f"The local PostgreSQL could not be reached: {str(e).strip()}", "symptom": "unsupported"}


# ───────────────────────── comparing ─────────────────────────

_BOOL_TEXT = {"true": 1, "t": 1, "false": 0, "f": 0}


def _comparable(got: dict, expected: dict) -> tuple[dict, dict]:
    """PostgreSQL has a boolean type and MySQL does not: where the result holds true/false, compare it with what
    the expected table prints for it (1/0, or true/false)."""
    columns = {c for row in got.get("values") or [] for c, v in enumerate(row) if isinstance(v, bool)}
    if not columns:
        return got, expected

    def numbers(table: dict) -> dict:
        return {**table, "values": [[_BOOL_TEXT.get(str(v).strip().lower(), v) if c in columns and v is not None
                                     else v for c, v in enumerate(row)] for row in table.get("values") or []]}
    return numbers(got), numbers(expected)


def results_match(got: dict, expected: dict, ordered: bool = False) -> bool:
    """sqlrun.results_match (headers compared without case, numbers with tolerance, 1.50 = 1.5, rows in any order
    unless `ordered`), for a PostgreSQL result."""
    return sqlrun.results_match(*_comparable(got, expected), ordered)


def symptoms(got: dict, expected: dict, ordered: bool = False) -> list[str]:
    return sqlrun.symptoms(*_comparable(got, expected), ordered)


# ───────────────────────── CLI ─────────────────────────

def main(argv: list[str]) -> int:
    command = argv[0] if argv else "status"
    try:
        if command == "start":
            ensure_running()
        elif command == "stop":
            stop()
        elif command != "status":
            print("usage: python -m blocks.pgrun [status | start | stop]")
            return 2
    except PgUnavailable as e:
        print(e)
        return 1
    state = status()
    print(f"PostgreSQL for local runs: {state['dir']}, port {state['port']}: "
          + ("running" if state["running"] else "stopped" if state["initialised"] else "not initialised"))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
