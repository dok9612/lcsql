"""Search: GET /api/search finds blocks, problems and propositions, ranked by the rules in blocks/api/search.py.

Two invented tracks: "t" (blocks S1.1, S3.1, S3.2, S3.10, the problems below) and "u" (one block, one problem), so
that a problem of another track is never found. Slugs, titles and numbers are made up.
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))   # `uv run pytest` does not put the repo on the path

from blocks import config, curriculum, db  # noqa: E402
from blocks.api import search as search_api  # noqa: E402
from blocks.api.search import LIMIT, fold, search  # noqa: E402


def _block(code: str, name: str, short: str, props: tuple = ()) -> dict:
    return {"id": code, "chapter": "1", "name": name, "short": short, "kind": "foundation",
            "definition": f"What {code} is.", "props": list(props)}


def _doc(track: str, blocks: list[dict], problems: list[dict]) -> dict:
    return {"format": 1, "track": {"id": track, "name": track.upper(), "goal": "Pass the tests."},
            "chapters": [{"id": "1", "name": "One"}], "blocks": blocks, "edges": [], "problems": problems}


DOC_T = _doc("t", [
    _block("S1.1", "Row filter: keep the rows a condition makes TRUE", "Row filter", props=(
        {"id": "S1.1/p1", "kind": "definition", "text": "WHERE keeps a row when its condition is TRUE."},
        {"id": "S1.1/p2", "kind": "trap", "text": "A condition that is NULL drops the row, like FALSE does."},
    )),
    _block("S3.1", "Inner join: enrich matched rows", "Inner join", props=(
        {"id": "S3.1/p1", "kind": "axiom", "text": "GROUP BY k splits the rows into groups, one per value of k."},
    )),
    _block("S3.2", "Café totals per key", "Café totals"),
    _block("S3.10", "Anti-join: rows with no match", "Anti-join"),
], [
    {"slug": "top-travellers", "primary": "S3.1", "props": ["S3.1/p1"]},
    {"slug": "stop-travelling", "primary": "S3.1"},
    {"slug": "p-fourteen", "primary": "S1.1"},
    {"slug": "p-one-forty", "primary": "S1.1"},
    {"slug": "p-one-forty-one", "primary": "S1.1"},
    {"slug": "cafe-orders", "primary": "S3.2"},
    {"slug": "knights-tour", "primary": "S3.2"},
    {"slug": "not-fetched-yet", "primary": "S3.10"},             # labelled, no `problem` row: found by its slug
    {"slug": "also-required", "primary": "S1.1", "requires": ["S3.1"]},
])
DOC_U = _doc("u", [_block("U1", "Other track block", "Other")], [{"slug": "elsewhere", "primary": "U1"}])

# slug, track, number, title, difficulty, premium
PROBLEMS = [
    ("top-travellers", "t", 1407, "Top Travellers", "E", 0),
    ("stop-travelling", "t", 2000, "Stop Travelling", "M", 1),
    ("p-fourteen", "t", 14, "Fourteen", "E", 0),
    ("p-one-forty", "t", 140, "One Forty", "H", 0),
    ("p-one-forty-one", "t", 141, "Problem 14 Again", "M", 0),
    ("cafe-orders", "t", 300, "Café Orders", "E", 0),
    ("knights-tour", "t", 301, "The Knight’s Tour", "H", 0),
    ("also-required", "t", 302, "Also Required", "E", 0),
    ("elsewhere", "u", 1408, "Top Travellers Elsewhere", "E", 0),
    ("unlabelled", "t", 1409, "Top Travellers Unlabelled", "E", 0),   # fetched, in no block: not in the track
]


@pytest.fixture
def con(tmp_path):
    con = db.connect(tmp_path / "s.db")
    curriculum.load(con, DOC_T)
    curriculum.load(con, DOC_U)
    con.executemany("INSERT INTO problem (slug, track, num, title, diff, premium) VALUES (?,?,?,?,?,?)", PROBLEMS)
    con.commit()
    search_api.forget()
    yield con
    con.close()


def _attempt(con, slug: str, verdict: str, ts: float, counts: int = 1) -> None:
    con.execute("INSERT INTO attempt (ts, day, track, slug, origin, verdict, counts) VALUES (?,?,?,?,?,?,?)",
                (ts, "2026-11-28", "t", slug, "submit", verdict, counts))
    con.commit()


def _nums(d: dict) -> list[int]:
    return [p["num"] for p in d["problems"]]


def _codes(d: dict) -> list[str]:
    return [b["code"] for b in d["blocks"]]


# ── the payload ──

def test_shapes(con):
    d = search(con, "t", "  top travellers ")
    assert d["q"] == "top travellers"
    assert d["problems"][0] == {"slug": "top-travellers", "num": 1407, "title": "Top Travellers", "diff": "E",
                                "premium": False, "status": "unseen", "block": "S3.1"}
    d = search(con, "t", "group by")
    assert d["props"] == [{"id": "t:S3.1/p1", "block": "S3.1", "label": "p1", "kind": "axiom",
                           "text": "GROUP BY k splits the rows into groups, one per value of k."}]
    d = search(con, "t", "row filter")
    assert d["blocks"][0] == {"id": "t:S1.1", "code": "S1.1", "short": "Row filter", "state": "unseen",
                              "name": "Row filter: keep the rows a condition makes TRUE"}


def test_short_query_answers_three_empty_lists(con):
    for q in ("", " ", "t", " 1 ", "é"):
        assert search(con, "t", q) == {"q": q.strip(), "blocks": [], "problems": [], "props": []}


def test_unknown_track(con):
    with pytest.raises(search_api.UnknownTrack):
        search(con, "nope", "join")


# ── ranking ──

def test_exact_number_first_then_number_prefix_then_anywhere(con):
    assert _nums(search(con, "t", "14")) == [14, 140, 141, 1407]   # 141 by its number, then 1407 by its number
    assert _nums(search(con, "t", "#14")) == [14, 140, 141, 1407]
    assert _nums(search(con, "t", "1407")) == [1407]
    assert _nums(search(con, "t", "40")) == [140, 1407]            # found inside the number: rank 2, by number


def test_exact_code_first_then_code_prefix_in_code_order(con):
    assert _codes(search(con, "t", "s3")) == ["S3.1", "S3.2", "S3.10"]
    assert _codes(search(con, "t", "S3.10")) == ["S3.10"]
    assert _codes(search(con, "t", "s3.1")) == ["S3.1", "S3.10"]


def test_word_prefixes_rank_above_words_found_inside_words(con):
    assert _nums(search(con, "t", "top trav")) == [1407, 2000]     # 'stop travelling' has 'top' only inside a word
    assert _nums(search(con, "t", "travel")) == [1407, 2000]       # both start a word: by number
    assert _nums(search(con, "t", "ravel")) == [1407, 2000]        # both only inside a word: by number
    assert _nums(search(con, "t", "op trav")) == [1407, 2000]


def test_every_word_must_be_found(con):
    assert _nums(search(con, "t", "top zebra")) == []
    assert search(con, "t", "nothing like this") == {"q": "nothing like this", "blocks": [], "problems": [],
                                                      "props": []}


def test_whole_title_is_exact(con):
    assert _nums(search(con, "t", "stop travelling")) == [2000]
    assert search(con, "t", "inner join")["blocks"][0]["code"] == "S3.1"   # its short label


def test_case_accents_and_typographic_quotes_are_ignored(con):
    assert _nums(search(con, "t", "CAFE")) == [300]
    assert _nums(search(con, "t", "café")) == [300]
    assert _codes(search(con, "t", "cafe totals")) == ["S3.2"]
    assert _nums(search(con, "t", "knight's")) == [301]
    assert fold("  Ébauche‑Zéro‌  du  café ") == "ebauche-zero du cafe"


def test_only_problems_with_a_primary_block_in_the_track(con):
    nums = _nums(search(con, "t", "top travellers"))
    assert 1408 not in nums and 1409 not in nums                   # another track's; one in no block
    assert _nums(search(con, "u", "top travellers")) == [1408]
    assert search(con, "t", "also required")["problems"][0]["block"] == "S1.1"   # its primary block, not S3.1
    unfetched = search(con, "t", "not fetched")["problems"]
    assert unfetched == [{"slug": "not-fetched-yet", "num": 0, "title": "Not Fetched Yet", "diff": "", "premium": False,
                          "status": "unseen", "block": "S3.10"}]


def test_propositions_match_on_their_text_only(con):
    assert [p["id"] for p in search(con, "t", "null")["props"]] == ["t:S1.1/p2"]
    assert search(con, "t", "S1.1")["props"] == []                 # a block code is not a proposition's text
    assert search(con, "t", "p1")["props"] == []                   # nor is its label
    assert [p["id"] for p in search(con, "t", "row")["props"]] == ["t:S1.1/p1", "t:S1.1/p2", "t:S3.1/p1"]


def test_problem_status_comes_from_the_latest_counted_attempt(con):
    _attempt(con, "p-fourteen", "wrong", 100)
    _attempt(con, "p-one-forty", "wrong", 100)
    _attempt(con, "p-one-forty", "accepted", 200)
    _attempt(con, "p-one-forty", "wrong", 300, counts=0)           # a local run that does not count
    status = {p["num"]: p["status"] for p in search(con, "t", "14")["problems"]}
    assert status == {14: "failed", 140: "accepted", 141: "unseen", 1407: "unseen"}


def test_block_state_comes_from_mastery(con):
    con.execute("INSERT INTO mastery (block_id, state, p) VALUES ('t:S3.2', 'shaky', 0.6)")
    con.commit()
    assert {b["code"]: b["state"] for b in search(con, "t", "s3")["blocks"]} == {"S3.1": "unseen", "S3.2": "shaky",
                                                                                 "S3.10": "unseen"}


def test_at_most_limit_of_each(con):
    many = _doc("m", [_block("M1", "Many", "Many", props=tuple(
        {"id": f"M1/p{i}", "kind": "axiom", "text": f"Claim number {i} about loops."} for i in range(1, 13)))],
        [{"slug": f"loop-{i}", "primary": "M1"} for i in range(20)])
    curriculum.load(con, many)
    con.executemany("INSERT INTO problem (slug, track, num, title) VALUES (?,?,?,?)",
                    [(f"loop-{i}", "m", 5000 + i, f"Loop {i}") for i in range(20)])
    con.commit()
    d = search(con, "m", "loop")
    assert len(d["problems"]) == LIMIT and len(d["props"]) == LIMIT
    assert _nums(d) == list(range(5000, 5000 + LIMIT))


# ── the index follows the database ──

def test_a_curriculum_load_rebuilds_the_index(con):
    assert _codes(search(con, "t", "anti-join")) == ["S3.10"]
    time.sleep(0.01)                                               # loaded_at must differ
    renamed = _doc("t", [_block("S3.10", "Rows without a partner", "No partner")], [])
    curriculum.load(con, renamed)
    assert search(con, "t", "anti-join")["blocks"] == []
    assert _codes(search(con, "t", "partner")) == ["S3.10"]
    assert search(con, "t", "top travellers")["problems"] == []    # its labels went with the old curriculum


def test_an_import_rebuilds_the_index(con):
    assert search(con, "t", "not fetched")["problems"][0]["num"] == 0
    con.execute("INSERT INTO problem (slug, track, num, title, diff)"
                " VALUES ('not-fetched-yet', 't', 77, 'Now Here', 'M')")
    con.commit()
    assert search(con, "t", "now here")["problems"][0]["num"] == 77
    assert search(con, "t", "not fetched")["problems"][0]["slug"] == "not-fetched-yet"   # its slug still finds it


def test_fast_on_a_large_track(con):
    blocks = [_block(f"B{i}", f"Block {i} on graphs and arrays", f"Block {i}", props=tuple(
        {"id": f"B{i}/p{k}", "kind": "axiom", "text": f"Claim {k} of block {i}: a window over an array of size n "
                                                       f"moves {k} times and keeps a running summary."}
        for k in range(1, 8))) for i in range(150)]
    big = _doc("big", blocks, [{"slug": f"big-{i}", "primary": f"B{i % 150}"} for i in range(3500)])
    curriculum.load(con, big)
    con.executemany("INSERT INTO problem (slug, track, num, title) VALUES (?,?,?,?)",
                    [(f"big-{i}", "big", 10000 + i, f"Maximum Window Sum of Array Variant {i}") for i in range(3500)])
    con.commit()
    search(con, "big", "warm up")                                  # builds the index once
    t0 = time.perf_counter()
    for q in ("window", "array sum", "10042", "b1", "claim 3", "max win", "zzz", "running summary", "of", "variant 7"):
        search(con, "big", q)
    assert (time.perf_counter() - t0) / 10 < 0.02                  # per query, generous for a busy machine


# ── the route ──

@pytest.fixture
def client(con, tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "s.db")
    return TestClient(Starlette(routes=search_api.routes))


def test_route(client):
    r = client.get("/api/search", params={"track": "t", "q": "1407"})
    assert r.status_code == 200
    assert _nums(r.json()) == [1407]
    assert set(r.json()) == {"q", "blocks", "problems", "props"}


def test_route_without_a_track_is_400(client):
    r = client.get("/api/search", params={"q": "join"})
    assert r.status_code == 400 and "track" in r.json()["error"]


def test_route_with_an_unknown_track_is_404(client):
    r = client.get("/api/search", params={"track": "nope", "q": "join"})
    assert r.status_code == 404 and r.json()["error"] == "No such track: nope"


def test_route_with_a_short_query(client):
    assert client.get("/api/search", params={"track": "t"}).json() == {"q": "", "blocks": [], "problems": [],
                                                                       "props": []}
