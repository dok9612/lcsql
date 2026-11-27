"""The AI area: pack() (blocks/context.py), the provider adapter and explain_trace (blocks/ai.py), and the chat
endpoints (blocks/api/chat.py). A temporary database, a small inline curriculum, a fake provider: no network, no
AI command-line tool."""
from __future__ import annotations

import json
import sys
import threading
import time

import pytest
from starlette.applications import Starlette
from starlette.testclient import TestClient

from blocks import ai, config, curriculum, db
from blocks.api import chat
from blocks.context import SYSTEM_PROMPT, pack

STATEMENT = "<p>STATEMENT-HTML-MARKER</p>"
CODE = ("SELECT s.student_id, COUNT(e.subject_name) AS attended_exams\n"
        "FROM Students s JOIN Examinations e USING (student_id)")


def small_doc() -> dict:
    """Six SQL blocks with propositions, the edges between them and three labelled problems."""
    def block(code, chapter, name, short, kind, props=()):
        return {"id": code, "chapter": chapter, "name": name, "short": short, "kind": kind,
                "definition": f"What {short.lower()} is and when it applies.",
                "motivation": f"A task only {code} solves.",
                "cues": [f"the statement mentions {short.lower()}"], "symptoms": ["missing_rows"], "props": list(props)}
    return {
        "format": 1,
        "track": {"id": "sql", "name": "SQL", "goal": "Derive any query.", "symptoms": {"missing_rows": "fewer rows"}},
        "chapters": [{"id": "1", "name": "Filtering"}, {"id": "2", "name": "Grouping"}, {"id": "3", "name": "Joins"},
                     {"id": "6", "name": "Scaffolds"}],
        "blocks": [
            block("S1.1", "1", "Row filter: keep TRUE rows", "Row filter", "foundation",
                  [{"id": "S1.1/p1", "kind": "axiom", "text": "WHERE keeps a row only when its condition is TRUE."}]),
            block("S1.2", "1", "NULL is unknown", "NULL is unknown", "derived",
                  [{"id": "S1.2/p1", "kind": "derived", "text": "A comparison with NULL is never TRUE.",
                    "from": ["S1.1/p1"], "why": "UNKNOWN is not TRUE, and WHERE keeps only TRUE."}]),
            block("S2.1", "2", "One row per key", "Group by grain", "foundation",
                  [{"id": "S2.1/p1", "kind": "definition", "text": "GROUP BY makes one output row per distinct key."}]),
            block("S3.1", "3", "Inner join: matched rows only", "Inner join", "foundation",
                  [{"id": "S3.1/p1", "kind": "axiom", "text": "An inner join returns only the pairs that match."}]),
            block("S3.2", "3", "Keep every entity: LEFT JOIN", "Keep every entity", "derived",
                  [{"id": "S3.2/p1", "kind": "definition", "text": "A left join pads unmatched left rows with NULLs."},
                   {"id": "S3.2/p2", "kind": "derived", "text": "An entity with no match survives a left join.",
                    "from": ["S3.2/p1", "S3.1/p1"], "why": "The inner join drops it; the padding puts it back.",
                    "example": "FROM a LEFT JOIN b ON b.a_id = a.id"},
                   {"id": "S3.2/p3", "kind": "trap", "text": "A WHERE test on the padded side undoes the left join.",
                    "from": ["S3.2/p1", "S1.2/p1"], "why": "The padded NULL fails the comparison."}]),
            block("S6.1", "6", "Scaffold every expected key", "Scaffold keys", "derived"),
        ],
        "edges": [
            {"from": "S1.1", "to": "S1.2", "kind": "needs", "why": "NULL tests are row filters."},
            {"from": "S3.1", "to": "S3.2", "kind": "needs", "why": "An outer join is the inner join plus padding."},
            {"from": "S1.2", "to": "S3.2", "kind": "needs", "why": "The padding is NULL."},
            {"from": "S2.1", "to": "S3.2", "kind": "helps", "why": "Counting per entity after the join."},
            {"from": "S3.2", "to": "S6.1", "kind": "needs", "why": "The facts are left-joined to the scaffold."},
            {"from": "S2.1", "to": "S6.1", "kind": "needs", "why": "One row per scaffold key."},
        ],
        "problems": [
            {"slug": "students-and-examinations", "primary": "S6.1", "requires": ["S3.2"], "tier": "learn",
             "cue": "every student and every subject must appear", "trap": "zero counts vanish"},
            {"slug": "combine-two-tables", "primary": "S3.2", "tier": "learn"},
            {"slug": "employee-bonus", "primary": "S3.2", "tier": "practice"},
        ],
    }


def big_doc(n: int = 149) -> dict:
    """A track the size of dsa: n blocks in 22 chapters, each needing the block three before it."""
    blocks = [{"id": f"D{i}", "chapter": str(i % 22), "name": f"Technique number {i} with a long descriptive name",
               "short": f"Technique {i}", "kind": "foundation" if i < 3 else "derived",
               "definition": f"Definition of technique {i}: what it is and when it applies. " * 2,
               "props": [{"id": f"D{i}/p1", "kind": "axiom", "text": f"Fact {i} holds without exception."}]}
              for i in range(n)]
    edges = [{"from": f"D{i - 3}", "to": f"D{i}", "kind": "needs", "why": f"D{i} extends D{i - 3}."}
             for i in range(3, n)]
    return {"format": 1, "track": {"id": "big", "name": "Big", "goal": "Recognise the technique."},
            "chapters": [{"id": str(c), "name": f"Chapter {c}"} for c in range(22)], "blocks": blocks, "edges": edges}


def seed(con) -> int:
    """A stored problem, two attempts on it (the newer one failed), some mastery and a trace. Returns the trace id."""
    con.execute("INSERT INTO problem (slug, track, num, title, diff, content) VALUES (?, 'sql', 1280, ?, 'E', ?)",
                ("students-and-examinations", "Students and Examinations", STATEMENT))
    detail = {"message": "1 of 1 examples failed", "cases": [{
        "id": 1, "pass": False, "error": "", "expected": {"headers": ["student_id", "attended_exams"],
                                                         "values": [[1, 3], [2, 0]]},
        "got": {"headers": ["student_id", "attended_exams"], "values": [[1, 3]]}}]}
    for ts, day, origin, verdict, symptoms in ((1000.0, "2026-11-01", "submit", "accepted", []),
                                               (2000.0, "2026-11-02", "run_local", "wrong", ["missing_rows"])):
        cur = con.execute(
            "INSERT INTO attempt (ts, day, track, slug, block_id, origin, verdict, counts, code, symptoms, detail)"
            " VALUES (?, ?, 'sql', 'students-and-examinations', 'sql:S6.1', ?, ?, 1, ?, ?, ?)",
            (ts, day, origin, verdict, CODE, db.jdump(symptoms), db.jdump(detail)))
    for block_id, state, p in (("sql:S3.1", "solid", 0.9), ("sql:S3.2", "shaky", 0.62), ("sql:S6.1", "weak", 0.3)):
        con.execute("INSERT INTO mastery (block_id, state, p, n_pass, n_fail) VALUES (?, ?, ?, 2, 1)",
                    (block_id, state, p))
    suspects = [{"block_id": "sql:S3.2", "score": 0.44, "relation": 0.31, "weakness": 0.38, "symptom": 1.0,
                 "why": "shaky, and missing_rows points at it", "path": ["sql:S6.1", "sql:S3.2"]},
                {"block_id": "sql:S6.1", "score": 0.2, "relation": 1.0, "weakness": 0.7, "symptom": 0.0,
                 "why": "the failed block itself", "path": ["sql:S6.1"]}]
    trace = con.execute("INSERT INTO trace (attempt_id, created, origin, suspects) VALUES (?, 2000.0, 'sql:S6.1', ?)",
                        (cur.lastrowid, db.jdump(suspects)))
    con.commit()
    return trace.lastrowid


@pytest.fixture
def con(tmp_path, monkeypatch):
    """A temporary database with both curricula loaded; the API modules are pointed at the same file."""
    path = tmp_path / "blocks.db"
    monkeypatch.setattr(config, "DB_PATH", path)
    con = db.connect(path)
    curriculum.load(con, small_doc())
    curriculum.load(con, big_doc())
    yield con
    con.close()


class FakeAI:
    """A provider that answers with `reply` (a list of deltas, or an exception to raise) and records its calls."""

    def __init__(self):
        self.reply: list[str] | Exception = ["Look at ", "S3.2 Keep every entity."]
        self.calls: list[dict] = []

    def run(self, model, system, messages, usage, cancel):
        self.calls.append({"model": model, "system": system, "messages": messages})
        if isinstance(self.reply, Exception):
            raise self.reply
        usage.update(tokens_in=812, tokens_out=24)
        yield from self.reply


@pytest.fixture
def fake(monkeypatch):
    fake = FakeAI()
    monkeypatch.setitem(ai.PROVIDERS, "fake", ai.Provider("fake", "fake-1", lambda: "", fake.run))
    monkeypatch.setenv("BLOCKS_AI", "fake")
    monkeypatch.delenv("BLOCKS_AI_MODEL", raising=False)
    return fake


@pytest.fixture
def client(con):
    return TestClient(Starlette(routes=chat.routes))


def events(text: str) -> list[tuple[str, dict]]:
    """A server-sent event stream as [(event name, data)]."""
    out = []
    for block in text.strip().split("\n\n"):
        name, data = block.split("\n")
        assert name.startswith("event: ") and data.startswith("data: ")
        out.append((name[7:], json.loads(data[6:])))
    return out


# ───────────────────────── pack ─────────────────────────

@pytest.mark.parametrize("budget", [2500, 900, 300, 60, 5])
def test_pack_stays_within_the_budget(con, budget):
    trace_id = seed(con)
    for focus in ({}, {"block_id": "sql:S3.2"}, {"slug": "students-and-examinations"},
                  {"block_id": "sql:S3.2", "slug": "students-and-examinations", "trace_id": trace_id}):
        assert len(pack(con, "sql", budget_tokens=budget, **focus)) <= budget * 4


@pytest.mark.parametrize("budget", [2500, 1000, 200])
def test_pack_stays_within_the_budget_on_a_large_track(con, budget):
    assert len(pack(con, "big", budget_tokens=budget)) <= budget * 4
    assert len(pack(con, "big", block_id="big:D100", budget_tokens=budget)) <= budget * 4


def test_pack_collapses_the_index_of_a_large_track(con):
    con.execute("INSERT INTO mastery (block_id, state, p) VALUES ('big:D7', 'solid', 0.95)")
    text = pack(con, "big", block_id="big:D100")
    index = text.split("INDEX", 1)[1].split("\n\n", 1)[0]
    listed = [line.split(" | ")[0] for line in index.splitlines() if " | L" in line]
    assert "D100 Technique 100" in listed and "D97 Technique 97" in listed      # the focus and what it needs
    assert "D7 Technique 7" in listed                                           # a block the learner has seen
    assert "D50 Technique 50" not in listed and len(listed) < 20
    assert "Not listed: 0 Chapter 0: " in index
    assert "FOCUS D100 Technique 100" in text and "Fact 100 holds" in text
    assert "NEAR D97 Technique 97" in text and "Fact 97 holds" in text


def test_pack_lists_every_block_of_a_small_track(con):
    text = pack(con, "sql")
    for line in ("S1.1 Row filter | L0 | unseen", "S3.2 Keep every entity | L2 | unseen | needs S1.2 S3.1",
                 "S6.1 Scaffold keys | L3 | unseen | needs S2.1 S3.2"):
        assert line in text
    assert "6 blocks: 0 solid, 0 shaky, 0 weak, 6 unseen." in text
    assert "Open edge" in text and "RECENT ATTEMPTS on this track: none yet" in text


def test_pack_is_deterministic(con, tmp_path):
    trace_id = seed(con)
    focus = {"block_id": "sql:S3.2", "slug": "students-and-examinations", "trace_id": trace_id}
    first = pack(con, "sql", **focus)
    assert pack(con, "sql", **focus) == first
    other = db.connect(tmp_path / "blocks.db")
    assert pack(other, "sql", **focus) == first
    other.close()
    # the header, the index and the focus block depend on the map alone: questions on one block share that prefix
    plain = pack(con, "sql", block_id="sql:S3.2")
    assert first.split("NEAR")[0] == plain.split("NEAR")[0] and "FOCUS S3.2" in plain.split("NEAR")[0]


def test_pack_expands_the_focus_block(con):
    seed(con)
    text = pack(con, "sql", block_id="sql:S3.2")
    assert "FOCUS S3.2 Keep every entity: Keep every entity: LEFT JOIN" in text
    assert "shaky .62 (2 pass, 1 fail)" in text
    assert "- p1 definition: A left join pads unmatched left rows with NULLs." in text
    assert "- p2 derived from S3.1/p1 + p1: An entity with no match survives a left join." in text
    assert "why: The inner join drops it; the padding puts it back." in text
    assert "- p3 trap from S1.2/p1 + p1" in text
    assert "- S3.1 Inner join (needs, solid .90): An outer join is the inner join plus padding." in text
    assert "- S2.1 Group by grain (helps, unseen)" in text
    assert "Unlocks: S6.1 Scaffold keys (weak)" in text
    assert "- combine-two-tables | ? | learn | unseen" in text
    assert "NEAR S3.1 Inner join" in text and "An inner join returns only the pairs that match." in text


def test_pack_describes_the_problem_without_its_statement(con):
    seed(con)
    text = pack(con, "sql", slug="students-and-examinations")
    assert ('PROBLEM students-and-examinations "Students and Examinations" | E | primary block S6.1 Scaffold keys'
            in text)
    assert "also requires S3.2 Keep every entity" in text
    assert "Attempts, newest first: 2026-11-02 run_local wrong [missing_rows]; 2026-11-01 submit accepted" in text
    assert "FOCUS S6.1 Scaffold keys" in text                # the problem's primary block becomes the focus
    assert "2026-11-02 students-and-examinations (S6.1) run_local wrong [missing_rows]" in text
    assert "STATEMENT-HTML-MARKER" not in text and "<p>" not in text


def test_pack_includes_the_trace(con):
    trace_id = seed(con)
    text = pack(con, "sql", trace_id=trace_id)
    assert (f"TRACE {trace_id}: failed students-and-examinations (block S6.1 Scaffold keys) | wrong via run_local"
            in text)
    assert "1. S3.2 Keep every entity | 0.44 | shaky .62 | S6.1 > S3.2: shaky, and missing_rows points at it" in text
    assert "COUNT(e.subject_name)" in text
    assert "FOCUS S6.1 Scaffold keys" in text and "NEAR S3.2 Keep every entity" in text


def test_pack_refuses_what_does_not_exist(con):
    for kwargs in ({"track": "nope"}, {"track": "sql", "block_id": "sql:S9.9"}, {"track": "sql", "slug": "no-such"},
                   {"track": "sql", "trace_id": 99}, {"track": "sql", "block_id": "big:D1"}):
        with pytest.raises(ValueError):
            pack(con, **kwargs)


def staged_doc() -> dict:
    """`small_doc()` staged into three milestones, with weights that would put a later block first."""
    doc = small_doc()
    doc["milestones"] = [{"id": "m1", "name": "Fundamentals", "bar": "Filter and group without help."},
                         {"id": "m2", "name": "Screening", "bar": "Join and keep every entity."},
                         {"id": "m3", "name": "Fair chance", "bar": "Scaffold missing keys."}]
    where = {"S1.1": ("m1", 0.2), "S1.2": ("m1", 0.1), "S2.1": ("m1", 0.5), "S3.1": ("m2", 1.0), "S3.2": ("m2", 0.9),
             "S6.1": ("m3", 0.3)}
    for b in doc["blocks"]:
        b["milestone"], b["weight"] = where[b["id"]]
    return doc


def _solid(con, *codes: str) -> None:
    for code in codes:
        con.execute("INSERT OR REPLACE INTO mastery (block_id, state, p, n_pass) VALUES (?, 'solid', 0.9, 2)",
                    (f"sql:{code}",))


def test_pack_shows_milestone_progress_and_puts_the_next_milestone_first(con):
    curriculum.load(con, staged_doc())
    text = pack(con, "sql")
    assert "| level (L0 has no prerequisites) and milestone | state" in text
    # one compact line per milestone, in order; only the next one carries its bar
    assert ("6 blocks: 0 solid, 0 shaky, 0 weak, 6 unseen.\n"
            "Milestones in order; one is reached when it and every earlier one are wholly solid:\n"
            "m1 Fundamentals | 0/3 solid | next | bar: Filter and group without help.\n"
            "m2 Screening | 0/2 solid | later\n"
            "m3 Fair chance | 0/1 solid | later\n") in text
    # S3.1 weighs most, but it belongs to m2: the open blocks of the milestone not reached yet come first
    assert ("Open edge (not solid, every need solid), earliest milestone first, then most important: "
            "m1: S2.1 Group by grain; S1.1 Row filter · m2: S3.1 Inner join") in text
    for line in ("S1.1 Row filter | L0 m1 | unseen", "S3.2 Keep every entity | L2 m2 | unseen | needs S1.2 S3.1",
                 "S6.1 Scaffold keys | L3 m3 | unseen | needs S2.1 S3.2"):
        assert line in text

    _solid(con, "S1.1", "S1.2", "S2.1", "S3.1")
    text = pack(con, "sql", block_id="sql:S3.2")
    assert ("m1 Fundamentals | 3/3 solid | reached\n"
            "m2 Screening | 1/2 solid | next | bar: Join and keep every entity.\n"
            "m3 Fair chance | 0/1 solid | later\n") in text
    assert "then most important: m2: S3.2 Keep every entity\n" in text
    assert "derived | chapter 3 Joins | L2 | milestone m2 Screening | effort 2 | unseen (0 pass, 0 fail)" in text
    assert "NEAR S3.1 Inner join: Inner join: matched rows only | L0 m2 | solid .90" in text

    _solid(con, "S6.1")                                       # a later milestone wholly solid does not count as reached
    assert "m3 Fair chance | 1/1 solid | later\n" in pack(con, "sql")
    _solid(con, "S3.2")
    text = pack(con, "sql")
    assert "m3 Fair chance | 1/1 solid | reached\nOpen edge" in text and "then most important: none" in text
    assert "bar:" not in text                                 # every milestone reached: no next one, no bar

    doc = staged_doc()                                        # a next milestone without a bar has no bar part
    doc["milestones"][2]["bar"] = " "
    curriculum.load(con, doc)
    con.execute("DELETE FROM mastery WHERE block_id = 'sql:S6.1'")
    assert "m3 Fair chance | 0/1 solid | next\nOpen edge" in pack(con, "sql")


def test_pack_with_milestones_stays_within_the_budget_and_leaves_other_tracks_alone(con):
    curriculum.load(con, staged_doc())
    trace_id = seed(con)
    for budget in (2500, 900, 300, 60, 5):
        for focus in ({}, {"block_id": "sql:S3.2"}, {"block_id": "sql:S3.2", "slug": "students-and-examinations",
                                                    "trace_id": trace_id}):
            assert len(pack(con, "sql", budget_tokens=budget, **focus)) <= budget * 4
    big = pack(con, "big", block_id="big:D100")               # a track without milestones says nothing about them
    assert "Milestones" not in big and "milestone" not in big and "D100 Technique 100 | L33 | unseen" in big


def test_the_tutor_is_told_how_milestones_decide_what_comes_next():
    assert "milestone is reached when every block of it and of the earlier" in SYSTEM_PROMPT
    assert "first the open blocks of the earliest milestone not reached yet (the one marked next)" in SYSTEM_PROMPT
    assert "one line per milestone" in SYSTEM_PROMPT          # the prompt describes the MAP header as pack() writes it


# ───────────────────────── the chat endpoints ─────────────────────────

def test_chat_streams_and_stores_both_messages(con, client, fake):
    seed(con)
    body = {"thread": "t1", "message": "Why are rows missing?", "track": "sql", "block_id": "sql:S3.2",
            "slug": None, "trace_id": None}
    r = client.post("/api/chat", json=body)
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    got = events(r.text)
    assert got[:2] == [("delta", {"text": "Look at "}), ("delta", {"text": "S3.2 Keep every entity."})]
    name, done = got[2]
    assert name == "done" and done["tokens_in"] == 812 and done["tokens_out"] == 24 and len(got) == 3

    stored = db.rows(con, "SELECT id, role, content, focus, tokens_in FROM chat WHERE thread = 't1' ORDER BY id")
    assert [(m["role"], m["content"]) for m in stored] == [("user", "Why are rows missing?"),
                                                          ("assistant", "Look at S3.2 Keep every entity.")]
    assert stored[1]["id"] == done["id"] and stored[1]["tokens_in"] == 812
    assert json.loads(stored[0]["focus"]) == {"track": "sql", "block_id": "sql:S3.2", "slug": None, "trace_id": None}

    call = fake.calls[0]
    assert call["system"].startswith(SYSTEM_PROMPT) and "FOCUS S3.2 Keep every entity" in call["system"]
    assert call["messages"] == [{"role": "user", "content": "Why are rows missing?"}]

    client.post("/api/chat", json={**body, "message": "And then?"})
    assert [m["role"] for m in fake.calls[1]["messages"]] == ["user", "assistant", "user"]
    assert "FOCUS" not in json.dumps(fake.calls[1]["messages"])      # the map is in the system prompt only

    thread = client.get("/api/chat/t1").json()
    assert [m["role"] for m in thread] == ["user", "assistant", "user", "assistant"]
    assert thread[0]["focus"]["block_id"] == "sql:S3.2" and set(thread[0]) == {"id", "ts", "role", "content", "focus"}


def test_chat_sends_only_the_last_messages(con, client, fake):
    for i in range(20):
        con.execute("INSERT INTO chat (thread, ts, role, content) VALUES ('t2', ?, ?, ?)",
                    (float(i), "user" if i % 2 == 0 else "assistant", f"m{i}"))
    con.commit()
    client.post("/api/chat", json={"thread": "t2", "message": "latest", "track": "sql"})
    sent = fake.calls[0]["messages"]
    assert [m["content"] for m in sent] == [f"m{i}" for i in range(10, 20)] + ["latest"]   # 12, less a leading answer
    assert sent[0]["role"] == "user"


def test_chat_reports_a_failing_model_as_an_error_event(con, client, fake):
    fake.reply = ai.AIUnavailable("The model is resting.")
    r = client.post("/api/chat", json={"thread": "t3", "message": "hello", "track": "sql"})
    assert events(r.text) == [("error", {"error": "The model is resting."})]
    assert [m["role"] for m in db.rows(con, "SELECT role FROM chat WHERE thread = 't3'")] == ["user"]


def test_chat_rejects_a_bad_request(con, client, fake):
    for body in ({"thread": "t", "track": "sql"}, {"thread": "t", "message": "hi", "track": "nope"},
                 {"thread": "t", "message": "hi", "track": "sql", "block_id": "sql:S9.9"},
                 {"thread": "t", "message": "hi", "track": "sql", "block_id": ["sql:S3.2"]}):
        r = client.post("/api/chat", json=body)
        assert r.status_code == 400 and r.json()["error"]
    assert db.rows(con, "SELECT id FROM chat") == [] and fake.calls == []


def test_status_endpoint(client, fake):
    assert client.get("/api/ai/status").json() == {"provider": "fake", "model": "fake-1", "available": True, "why": ""}


# ───────────────────────── explain_trace ─────────────────────────

GOOD = {"block_id": "S3.2", "prop_id": "S3.2/p2", "summary": "The query inner-joins, so a student with no exam is "
        "dropped.", "next_step": "Rewrite the join as a LEFT JOIN from Students."}


def test_explain_trace_reads_json_and_stores_it(con, fake):
    trace_id = seed(con)
    fake.reply = [json.dumps(GOOD)[:40], json.dumps(GOOD)[40:]]
    found = ai.explain_trace(con, trace_id)
    assert found == {"block_id": "sql:S3.2", "prop_id": "sql:S3.2/p2", "summary": GOOD["summary"],
                     "next_step": GOOD["next_step"], "model": "fake-1"}
    assert json.loads(db.one(con, "SELECT ai FROM trace WHERE id = ?", (trace_id,))["ai"]) == found

    prompt = fake.calls[0]["messages"][0]["content"]
    assert len(fake.calls[0]["system"] + prompt) / 4 < 2000
    for part in ("Verdict: wrong (run_local). Symptoms: missing_rows", "COUNT(e.subject_name)",
                 "expected 2 rows", "rows missing: [[2,0]]", "S3.2 Keep every entity: LEFT JOIN",
                 "S3.2/p2 derived: An entity with no match survives a left join.",
                 "S6.1 Scaffold every expected key", "definition: What scaffold keys is"):
        assert part in prompt
    assert "STATEMENT-HTML-MARKER" not in prompt


def test_explain_trace_reads_a_fenced_block(con, fake):
    trace_id = seed(con)
    answer = json.dumps({**GOOD, "block_id": "sql:S6.1", "prop_id": None})
    fake.reply = [f"Here it is:\n```json\n{answer}\n```"]
    found = ai.explain_trace(con, trace_id)
    assert found["block_id"] == "sql:S6.1" and found["prop_id"] is None


def test_explain_trace_refuses_garbage(con, fake):
    trace_id = seed(con)
    for reply in ("I think it is the join.", '["S3.2"]', '{"block_id": "S3.2"}', ""):
        fake.reply = [reply]
        with pytest.raises(ai.AIUnavailable):
            ai.explain_trace(con, trace_id)
    assert db.one(con, "SELECT ai FROM trace WHERE id = ?", (trace_id,))["ai"] == ""


def test_explain_trace_keeps_the_top_suspect_when_the_model_strays(con, fake):
    trace_id = seed(con)
    fake.reply = [json.dumps({**GOOD, "block_id": "S1.1", "prop_id": "S1.1/p1"})]
    found = ai.explain_trace(con, trace_id)
    assert found["block_id"] == "sql:S3.2" and found["prop_id"] is None
    assert found["summary"].startswith("(The model named 'S1.1', which is not one of the suspects")

    fake.reply = [json.dumps({**GOOD, "prop_id": "S3.1/p1"})]        # a proposition of another block
    assert ai.explain_trace(con, trace_id)["prop_id"] is None


def test_explain_trace_needs_a_trace(con, fake):
    with pytest.raises(ai.NoSuchTrace):
        ai.explain_trace(con, 99)


def test_explain_endpoint_returns_the_trace_payload(con, client, fake, monkeypatch):
    trace_id = seed(con)
    monkeypatch.setitem(sys.modules, "blocks.engine", None)          # as if the engine were not there yet
    fake.reply = [json.dumps(GOOD)]
    r = client.post(f"/api/trace/{trace_id}/explain")
    payload = r.json()
    assert r.status_code == 200 and payload["ai"]["block_id"] == "sql:S3.2" and payload["ai"]["model"] == "fake-1"
    assert payload["origin"] == "sql:S6.1" and payload["confirmed"] == ""
    assert payload["attempt"] == {"id": 2, "slug": "students-and-examinations", "title": "Students and Examinations",
                                  "num": 1280, "verdict": "wrong", "origin": "run_local",
                                  "symptoms": ["missing_rows"], "ts": 2000.0}
    assert payload["suspects"][0] == {
        "block_id": "sql:S3.2", "code": "S3.2", "short": "Keep every entity", "name": "Keep every entity: LEFT JOIN",
        "state": "shaky", "score": 0.44, "relation": 0.31, "weakness": 0.38, "symptom": 1.0,
        "why": "shaky, and missing_rows points at it", "path": ["sql:S6.1", "sql:S3.2"]}

    assert client.post("/api/trace/99/explain").status_code == 404
    fake.reply = ai.AIUnavailable("No model.")
    r = client.post(f"/api/trace/{trace_id}/explain")
    assert r.status_code == 503 and r.json() == {"error": "No model."}


# ───────────────────────── providers ─────────────────────────

@pytest.fixture
def bare_env(monkeypatch):
    """No provider configured: no keys, no CLI on PATH."""
    for name in ("BLOCKS_AI", "BLOCKS_AI_MODEL", "ANTHROPIC_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_BASE_URL"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(ai.shutil, "which", lambda command: None)
    return monkeypatch


def test_provider_selection_by_env(bare_env):
    st = ai.status()
    assert st["available"] is False and st["provider"] == "" and "ANTHROPIC_API_KEY" in st["why"]
    with pytest.raises(ai.AIUnavailable):
        list(ai.stream("system", [{"role": "user", "content": "hi"}]))

    bare_env.setenv("OPENAI_API_KEY", "test")
    assert ai.status() == {"provider": "openai", "model": "gpt-6.2-sol", "available": True, "why": ""}
    bare_env.setenv("ANTHROPIC_API_KEY", "test")
    assert ai.status() == {"provider": "anthropic", "model": "claude-sonnet-5-5", "available": True, "why": ""}
    bare_env.setattr(ai.shutil, "which", lambda command: f"/bin/{command}" if command == "codex" else None)
    assert ai.status()["provider"] == "codex-cli"
    bare_env.setattr(ai.shutil, "which", lambda command: f"/bin/{command}")
    assert ai.status() == {"provider": "claude-cli", "model": "sonnet", "available": True, "why": ""}

    bare_env.setenv("BLOCKS_AI", "openai")
    bare_env.setenv("BLOCKS_AI_MODEL", "some-model")
    assert ai.status() == {"provider": "openai", "model": "some-model", "available": True, "why": ""}
    bare_env.delenv("OPENAI_API_KEY")
    assert ai.status() == {"provider": "openai", "model": "some-model", "available": False,
                           "why": "OPENAI_API_KEY is not set."}
    bare_env.setenv("BLOCKS_AI", "gemini")
    st = ai.status()
    assert st["available"] is False and "claude-cli, codex-cli, anthropic, openai" in st["why"]


def test_claude_cli_events_become_deltas(bare_env):
    lines = [
        {"type": "system", "subtype": "init", "model": "claude-sonnet-5-5", "tools": []},
        {"type": "stream_event", "event": {"type": "content_block_delta", "index": 0,
                                           "delta": {"type": "thinking_delta", "thinking": "hm"}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "index": 1,
                                           "delta": {"type": "text_delta", "text": "o"}}},
        {"type": "stream_event", "event": {"type": "content_block_delta", "index": 1,
                                           "delta": {"type": "text_delta", "text": "k"}}},
        {"type": "assistant", "message": {"content": [{"type": "text", "text": "ok"}]}},
        {"type": "result", "subtype": "success", "is_error": False, "result": "ok",
         "usage": {"input_tokens": 2, "cache_creation_input_tokens": 600, "cache_read_input_tokens": 30,
                   "output_tokens": 4}},
    ]
    seen = {}

    def run_cli(name, argv, prompt, tmp, cancel):
        seen.update(argv=argv, prompt=prompt, system=(tmp / "system.txt").read_text())
        yield from (json.dumps(line) + "\n" for line in lines)

    bare_env.setattr(ai, "_run_cli", run_cli)
    bare_env.setenv("BLOCKS_AI", "claude-cli")
    bare_env.setattr(ai.shutil, "which", lambda command: f"/bin/{command}")
    usage = {}
    history = [{"role": "user", "content": "first"}, {"role": "assistant", "content": "answer"},
               {"role": "user", "content": "second"}]
    assert list(ai.stream("SYSTEM TEXT", history, usage=usage)) == ["o", "k"]
    assert usage == {"model": "claude-sonnet-5-5", "tokens_in": 632, "tokens_out": 4}
    assert seen["system"] == "SYSTEM TEXT" and "SYSTEM TEXT" not in " ".join(seen["argv"])
    assert seen["argv"][seen["argv"].index("--tools") + 1] == "" and seen["argv"][-2:] == ["--model", "sonnet"]
    prompt = seen["prompt"]
    assert prompt.index("Learner: first") < prompt.index("Tutor: answer") < prompt.index("second")

    lines[-1] = {"type": "result", "subtype": "error_during_execution", "is_error": True, "result": "Not logged in"}
    with pytest.raises(ai.AIUnavailable, match="Not logged in"):
        list(ai.stream("s", history))


def test_anthropic_request_and_events(bare_env):
    seen = {}
    stream = [
        {"type": "message_start", "message": {"model": "claude-sonnet-5-5", "usage": {
            "input_tokens": 12, "cache_creation_input_tokens": 0, "cache_read_input_tokens": 800}}},
        {"type": "content_block_delta", "index": 0, "delta": {"type": "thinking_delta", "thinking": ""}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "Hel"}},
        {"type": "content_block_delta", "index": 1, "delta": {"type": "text_delta", "text": "lo"}},
        {"type": "message_delta", "delta": {"stop_reason": "end_turn"}, "usage": {"output_tokens": 9}},
        {"type": "message_stop"},
    ]

    def sse(name, url, headers, body, cancel):
        seen.update(url=url, headers=headers, body=body)
        yield from stream

    bare_env.setattr(ai, "_sse", sse)
    bare_env.setenv("ANTHROPIC_API_KEY", "test-key")
    usage = {}
    messages = [{"role": "user", "content": "hi"}]
    assert list(ai.stream("SYSTEM TEXT", messages, usage=usage)) == ["Hel", "lo"]
    assert usage == {"model": "claude-sonnet-5-5", "tokens_in": 812, "tokens_out": 9}
    assert seen["url"] == "https://api.anthropic.com/v1/messages"
    assert seen["headers"]["x-api-key"] == "test-key" and seen["headers"]["anthropic-version"] == "2026-10-21"
    assert seen["body"]["system"] == [{"type": "text", "text": "SYSTEM TEXT", "cache_control": {"type": "ephemeral"}}]
    assert seen["body"]["messages"] == messages and seen["body"]["stream"] is True

    stream[4] = {"type": "message_delta", "delta": {"stop_reason": "refusal"}, "usage": {"output_tokens": 0}}
    with pytest.raises(ai.AIUnavailable, match="declined"):
        list(ai.stream("s", messages))
    stream[1:] = [{"type": "error", "error": {"type": "overloaded_error", "message": "Overloaded"}}]
    with pytest.raises(ai.AIUnavailable, match="Overloaded"):
        list(ai.stream("s", messages))


def test_openai_request_and_events(bare_env):
    seen = {}

    def sse(name, url, headers, body, cancel):
        seen.update(url=url, body=body)
        yield {"choices": [{"index": 0, "delta": {"role": "assistant", "content": ""}}]}
        yield {"choices": [{"index": 0, "delta": {"content": "Hi"}}]}
        yield {"choices": [{"index": 0, "delta": {}, "finish_reason": "stop"}]}
        yield {"choices": [], "usage": {"prompt_tokens": 40, "completion_tokens": 2, "total_tokens": 42}}

    bare_env.setattr(ai, "_sse", sse)
    bare_env.setenv("OPENAI_API_KEY", "test-key")
    usage = {}
    assert list(ai.stream("SYSTEM TEXT", [{"role": "user", "content": "hi"}], usage=usage)) == ["Hi"]
    assert usage == {"model": "gpt-6.2-sol", "tokens_in": 40, "tokens_out": 2}
    assert seen["body"]["messages"][0] == {"role": "system", "content": "SYSTEM TEXT"}
    assert seen["body"]["stream_options"] == {"include_usage": True}


def test_a_cli_is_run_in_an_empty_directory_and_killed_on_cancel(tmp_path):
    script = "import os, sys, time; print(sys.stdin.read() + '|' + str(os.listdir('.')), flush=True); time.sleep(60)"
    cancel = threading.Event()
    started = time.monotonic()
    lines = []
    for line in ai._run_cli("test", [sys.executable, "-c", script], "the prompt", tmp_path, cancel):
        lines.append(line)
        cancel.set()
    assert lines == ["the prompt|[]\n"] and time.monotonic() - started < 10


def test_a_failing_cli_is_reported(tmp_path):
    script = "import sys; sys.stderr.write('not logged in'); sys.exit(3)"
    with pytest.raises(ai.AIUnavailable, match="status 3: not logged in"):
        list(ai._run_cli("test", [sys.executable, "-c", script], "", tmp_path, threading.Event()))
    (tmp_path / "second").mkdir()
    with pytest.raises(ai.AIUnavailable, match="Could not start"):
        list(ai._run_cli("test", ["/no/such/command"], "", tmp_path / "second", threading.Event()))
