"""Search over HTTP: GET /api/search?track=sql&q=... finds what a learner types into the one search box of the app:
the blocks, problems and propositions of a track.

    {"q": the query as given (trimmed),
     "blocks":   [{"id", "code", "name", "short", "state"}],
     "problems": [{"slug", "num", "title", "diff", "premium", "status": "accepted" | "failed" | "unseen",
                   "block": the code of its primary block in this track}],
     "props":    [{"id", "block": code, "label": "p7", "kind", "text"}]}

At most LIMIT (8) of each, best first. 400 without a track, 404 for a track that does not exist. A query shorter
than MIN_CHARS (2) characters once trimmed answers with three empty lists.

What is searched
- blocks: the code, the short label and the name.
- problems: only those of the track, that is with a primary block in it (one that is labelled but not fetched yet is
  found by the title made from its slug); the number, the title and the slug.
- propositions: their text only.

How it ranks. Case and accents are ignored, typographic quotes and dashes count as plain ones, and the query is cut
into words at spaces.
  0 exact     the query is a problem's number ('1407' or '#1407'), a block's code ('s3.2'), or a whole title, name,
              short label or proposition text
  1 prefix    the query starts a code or a number ('s3', '14'), or every query word starts a word of the item
              ('top trav', 'group by')
  2 anywhere  every query word is found somewhere in the item ('ravel')
Anything else is not a match. Within a rank: first the items whose code or number starts with the query, in code
order ('s3': S3.1, S3.2, S3.3) or by number; then those whose title, name or text starts with it; then the rest.
Within each of those: blocks in map order (level, then code), problems by number (those not fetched yet last),
propositions in block order and then by their position in the block.

Speed. One small in-memory index per database file and track: the folded text of every item, and one joined string
per kind in which str.find (C speed) finds the candidates for the longest query word; only those are ranked. It is
built on the first query (about 40 ms for the DSA track, 0.2 s in a cold process) and rebuilt when its fingerprint
changes: the track's loaded_at (a curriculum load replaces the track row) and the problem table's row count and
highest rowid (an import adds rows). What practice changes (block states, problem statuses) is read per request,
for the hits only. `forget()` drops the indexes by hand.
"""
from __future__ import annotations

import heapq
import re
import sqlite3
import unicodedata
from bisect import bisect_right
from dataclasses import dataclass, field

from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.routing import Route

from .. import db

LIMIT = 8
MIN_CHARS = 2

_PLAIN = str.maketrans({
    "‘": "'", "’": "'", "‚": "'", "‛": "'", "′": "'",
    "“": '"', "”": '"', "„": '"', "″": '"',
    "‐": "-", "‑": "-", "‒": "-", "–": "-", "—": "-", "―": "-", "−": "-",
    "\x00": " ",
})
_WORD = re.compile(r"\w+")
_NUMBER = re.compile(r"#?(\d+)")


def fold(text: str) -> str:
    """Text as search compares it: one space between words, accents dropped, case folded, typographic quotes and
    dashes made plain, invisible format characters (zero-width joiners and the like) removed."""
    if not text.isascii():
        text = "".join(ch for ch in unicodedata.normalize("NFKD", text)
                       if not unicodedata.combining(ch) and unicodedata.category(ch) != "Cf")
    return " ".join(text.translate(_PLAIN).casefold().split())


def _natural(key: str) -> list[tuple]:
    """Sort key for codes and numbers, digits by value: S3.2 before S3.10, 9 before 10."""
    parts = re.split(r"(\d+)", key)                   # text, digits, text, digits, ..., text
    return [(0, int(s)) if i % 2 else (1, s.casefold()) for i, s in enumerate(parts)]


def _words(*folded: str) -> str:
    """The words of some folded text, each after a space, so that `" " + w in it` says "w starts a word". Words are
    both the runs of letters and digits ('count') and what lies between spaces ('count(*)', 's3.2')."""
    out: list[str] = []
    for text in folded:
        out += text.split()
        out += _WORD.findall(text)
    return " " + " ".join(out)


@dataclass
class _Kind:
    """The searchable items of one kind, as parallel lists (index i is one item)."""
    items: list[dict] = field(default_factory=list)   # what the answer says about the item that does not change
    hay: list[str] = field(default_factory=list)      # everything an anywhere match may hit, folded
    words: list[str] = field(default_factory=list)    # _words(...)
    exact: list[tuple] = field(default_factory=list)  # folded strings the whole query may equal
    key: list[str] = field(default_factory=list)      # the code or number a query may start ('' when none)
    head: list[str] = field(default_factory=list)     # the title, name or text, folded
    by_key: list[int] = field(default_factory=list)   # the item's place in key order (code order); i is its own order
    big: str = ""                                     # the hays joined by "\x00"
    starts: list[int] = field(default_factory=list)   # where each hay starts in big

    def add(self, item: dict, hay: str, words: str, exact: tuple, key: str, head: str) -> None:
        self.items.append(item)
        self.hay.append(hay)
        self.words.append(words)
        self.exact.append(exact)
        self.key.append(key)
        self.head.append(head)

    def seal(self) -> _Kind:
        pos = 0
        for h in self.hay:
            self.starts.append(pos)
            pos += len(h) + 1
        self.big = "\x00".join(self.hay)
        self.by_key = [0] * len(self.key)
        for place, i in enumerate(sorted(range(len(self.key)), key=lambda i: (_natural(self.key[i]), i))):
            self.by_key[i] = place
        return self

    def find(self, q: str, words: list[str]) -> list[dict]:
        """The best LIMIT items for the folded query `q` (cut into `words`), best first."""
        first = max(words, key=len)                   # the longest word is the most selective
        rest = [w for w in words if w != first]
        found: list[tuple[int, int, int, int]] = []
        n, big, pos = len(self.starts), self.big, self.big.find(first)
        while pos >= 0:
            i = bisect_right(self.starts, pos) - 1
            hay = self.hay[i]
            if all(w in hay for w in rest):
                keyed = bool(self.key[i]) and self.key[i].startswith(q)
                rank = 0 if q in self.exact[i] else 1 if keyed or all(" " + w in self.words[i] for w in words) else 2
                if keyed:
                    found.append((rank, 0, self.by_key[i], i))
                else:
                    found.append((rank, 1 if self.head[i].startswith(q) else 2, i, i))
            pos = big.find(first, self.starts[i + 1]) if i + 1 < n else -1
        return [self.items[t[-1]] for t in heapq.nsmallest(LIMIT, found)]


@dataclass
class _Index:
    blocks: _Kind
    problems: _Kind
    props: _Kind


def _title(slug: str) -> str:
    """The title of a problem that is labelled but not fetched yet (as engine.py makes it)."""
    return slug.replace("-", " ").title()


def _build(con: sqlite3.Connection, track: str) -> _Index:
    blocks = _Kind()
    found = con.execute("SELECT id, code, name, short, level FROM block WHERE track = ?", (track,)).fetchall()
    for b in sorted(found, key=lambda b: (b["level"], _natural(b["code"]))):
        code, name, short = fold(b["code"]), fold(b["name"]), fold(b["short"])
        blocks.add({"id": b["id"], "code": b["code"], "name": b["name"], "short": b["short"]},
                   f"{code} {short} {name}", f" {code}{_words(short, name)}", (code, name, short), code, name)

    problems = _Kind()
    seen: set[str] = set()
    for p in con.execute("SELECT bp.slug, b.code, COALESCE(p.num, 0) AS num, p.title, COALESCE(p.diff, '') AS diff,"
                         " COALESCE(p.premium, 0) AS premium FROM block_problem bp JOIN block b ON b.id = bp.block_id"
                         " LEFT JOIN problem p ON p.slug = bp.slug WHERE b.track = ? AND bp.role = 'primary'"
                         " ORDER BY COALESCE(p.num, 0) = 0, COALESCE(p.num, 0), bp.slug, b.level, b.pos", (track,)):
        if p["slug"] in seen:                         # a problem with two primary blocks: the first in map order
            continue
        seen.add(p["slug"])
        title = p["title"] or _title(p["slug"])
        num = str(p["num"]) if p["num"] else ""
        t, slug = fold(title), fold(p["slug"])
        problems.add({"slug": p["slug"], "num": p["num"], "title": title, "diff": p["diff"],
                      "premium": bool(p["premium"]), "block": p["code"]},
                     f"{num} {t} {slug}".strip(), _words(num, t, slug), (num, t) if num else (t,), num, t)

    props = _Kind()
    for r in con.execute("SELECT p.id, b.code, p.kind, p.text FROM prop p JOIN block b ON b.id = p.block_id"
                         " WHERE b.track = ? ORDER BY b.level, b.pos, p.pos, p.id", (track,)):
        text = fold(r["text"])
        props.add({"id": r["id"], "block": r["code"], "label": r["id"].rsplit("/", 1)[-1], "kind": r["kind"],
                   "text": r["text"]}, text, _words(text), (text,), "", text)
    return _Index(blocks.seal(), problems.seal(), props.seal())


_INDEXES: dict[tuple[str, str], tuple[tuple, _Index]] = {}   # (database file, track) -> (fingerprint, index)


def forget() -> None:
    """Drop every index (the next query rebuilds the one it needs)."""
    _INDEXES.clear()


def _index(con: sqlite3.Connection, track: str) -> _Index | None:
    """The track's index, rebuilt when the curriculum or the problem table changed; None for an unknown track."""
    t = con.execute("SELECT loaded_at FROM track WHERE id = ?", (track,)).fetchone()
    if t is None:
        return None
    n, top = con.execute("SELECT COUNT(*), COALESCE(MAX(rowid), 0) FROM problem").fetchone()
    where = (con.execute("PRAGMA database_list").fetchone()[2] or ":memory:", track)
    stamp = (t[0], n, top)
    held = _INDEXES.get(where)
    if held is None or held[0] != stamp:
        held = _INDEXES[where] = (stamp, _build(con, track))
    return held[1]


def _states(con: sqlite3.Connection, ids: list[str]) -> dict[str, str]:
    if not ids:
        return {}
    marks = ",".join("?" * len(ids))
    return {r[0]: r[1] for r in con.execute(f"SELECT block_id, state FROM mastery WHERE block_id IN ({marks})", ids)}


def _status(con: sqlite3.Connection, track: str, slug: str) -> str:
    """'accepted' or 'failed' by the problem's latest attempt that counts, 'unseen' without one (as engine.py: the
    grade decides, so an accept graded `fail` is 'failed')."""
    r = con.execute("SELECT verdict, grade FROM attempt WHERE slug = ? AND track = ? AND counts = 1"
                    " ORDER BY ts DESC, id DESC LIMIT 1", (slug, track)).fetchone()
    if r is None:
        return "unseen"
    solved = r[1] in ("clean", "self_fixed", "hint") if r[1] else r[0] == "accepted"
    return "accepted" if solved else "failed"


class UnknownTrack(LookupError):
    pass


def search(con: sqlite3.Connection, track: str, q: str) -> dict:
    """The /api/search payload (see the module docstring). Raises UnknownTrack."""
    q = (q or "").strip()
    out = {"q": q, "blocks": [], "problems": [], "props": []}
    ix = _index(con, track)
    if ix is None:
        raise UnknownTrack(f"No such track: {track}")
    folded = fold(q)
    if len(folded) < MIN_CHARS:
        return out
    number = _NUMBER.fullmatch(folded)
    if number:
        folded = number[1]
    words = folded.split()
    blocks = ix.blocks.find(folded, words)
    states = _states(con, [b["id"] for b in blocks])
    out["blocks"] = [b | {"state": states.get(b["id"], "unseen")} for b in blocks]
    out["problems"] = [p | {"status": _status(con, track, p["slug"])} for p in ix.problems.find(folded, words)]
    out["props"] = [dict(p) for p in ix.props.find(folded, words)]
    return out


async def search_route(request: Request) -> JSONResponse:
    track = request.query_params.get("track")
    if not track:
        return JSONResponse({"error": "Say which track: /api/search?track=sql&q=1407"}, status_code=400)
    con = db.connect()
    try:
        return JSONResponse(search(con, track, request.query_params.get("q", "")))
    except UnknownTrack as e:
        return JSONResponse({"error": str(e)}, status_code=404)
    finally:
        con.close()


routes = [Route("/api/search", search_route)]
