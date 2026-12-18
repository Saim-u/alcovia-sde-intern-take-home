"""Test suite for the Alcovia tool-layer service."""

from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.store import ACTION_LOG

client = TestClient(app)

SAMPLE_CALLS = json.loads(
    (ACTION_LOG.parent / "data" / "sample_calls.json").read_text(encoding="utf-8")
)


@pytest.fixture(autouse=True)
def clean_state():
    r = client.post("/reset")
    assert r.status_code == 200 and r.json() == {"ok": True, "data": {"reset": True}}
    yield
    client.post("/reset")


def call(tool: str, caller_id: str, role: str, **args):
    r = client.post("/tools/" + tool, json={"caller_id": caller_id, "role": role, "args": args})
    assert r.status_code == 200
    return r.json()


def ok(tool: str, caller_id: str, role: str, **args):
    body = call(tool, caller_id, role, **args)
    assert body["ok"] is True, body
    return body["data"]


def err(tool: str, caller_id: str, role: str, code: str, **args):
    body = call(tool, caller_id, role, **args)
    assert body["ok"] is False, body
    assert body["error"]["code"] == code, body
    assert body["error"]["code"] in ("forbidden", "not_found", "invalid_request", "needs_clarification")
    assert isinstance(body["error"]["message"], str) and body["error"]["message"]
    return body["error"]["message"]


def log_lines():
    if not ACTION_LOG.exists():
        return []
    return [json.loads(line) for line in ACTION_LOG.read_text(encoding="utf-8").splitlines() if line.strip()]


# ---------- contract & samples ----------

def test_all_sample_calls_match_expected_response():
    for case in SAMPLE_CALLS:
        client.post("/reset")
        r = client.post("/tools/" + case["tool"], json=case["request"])
        assert r.status_code == 200
        assert r.json() == case["response"], case["tool"]


def test_get_tools_lists_all_eight_tools_with_schemas():
    r = client.get("/tools")
    assert r.status_code == 200
    tools = r.json()
    assert isinstance(tools, list)
    by_name = {t["name"]: t for t in tools}
    expected = {
        "list_students", "get_roadmap", "list_sessions", "get_progress",
        "search_faqs", "reschedule_session", "escalate_to_coach", "log_feedback",
    }
    assert set(by_name) == expected
    for t in tools:
        assert isinstance(t["description"], str) and len(t["description"]) > 80
        for key in ("input_schema", "parameters"):
            schema = t[key]
            assert schema["type"] == "object"
            assert isinstance(schema["properties"], dict)
            assert isinstance(schema["required"], list)
        assert "caller_id" not in t["input_schema"]["properties"]
        for code in ("forbidden", "not_found", "invalid_request", "needs_clarification"):
            assert code in t["description"]
    assert by_name["get_roadmap"]["input_schema"]["required"] == ["student_id"]
    assert by_name["reschedule_session"]["input_schema"]["required"] == ["session_id", "new_datetime"]
    assert by_name["escalate_to_coach"]["input_schema"]["required"] == ["student_id", "reason", "summary"]
    assert by_name["list_sessions"]["input_schema"]["properties"]["status"]["enum"] == ["upcoming", "past"]


def test_malformed_requests_and_unknown_tool():
    r = client.post("/tools/list_students", content=b"{not json")
    assert r.json()["error"]["code"] == "invalid_request"
    r = client.post("/tools/list_students", json=[1, 2])
    assert r.json()["error"]["code"] == "invalid_request"
    r = client.post("/tools/list_students", json={"caller_id": "P001", "role": "parent", "args": []})
    assert r.json()["error"]["code"] == "invalid_request"
    assert call("no_such_tool", "P001", "parent")["error"]["code"] == "not_found"
    assert call("list_students", "P001", "admin")["error"]["code"] == "invalid_request"
    assert call("list_students", "", "parent")["error"]["code"] == "invalid_request"


def test_reset_response_shape():
    assert client.post("/reset").json() == {"ok": True, "data": {"reset": True}}
    assert log_lines() == []


# ---------- list_students ----------

def test_list_students_returns_only_authorized_students():
    assert [s["student_id"] for s in ok("list_students", "P001", "parent")["students"]] == ["ST001"]
    assert [s["student_id"] for s in ok("list_students", "P004", "parent")["students"]] == ["ST005", "ST006"]
    assert [s["student_id"] for s in ok("list_students", "P006", "parent")["students"]] == ["ST008"]
    assert [s["student_id"] for s in ok("list_students", "P007", "parent")["students"]] == ["ST008"]
    assert [s["student_id"] for s in ok("list_students", "C02", "coach")["students"]] == [
        "ST003", "ST006", "ST009", "ST011", "ST014"
    ]
    assert [s["student_id"] for s in ok("list_students", "ST001", "teen")["students"]] == ["ST001"]
    assert set(ok("list_students", "P001", "parent")["students"][0]) == {
        "student_id", "name", "grade", "coach_id", "status"
    }


def test_list_students_name_matching_and_ambiguity():
    # Leading-space lowercase stored name matches a clean query.
    data = ok("list_students", "C02", "coach", name="  Aarav Khanna ")
    assert [s["student_id"] for s in data["students"]] == ["ST011"]
    # Single authorized match for a parent.
    data = ok("list_students", "P003", "parent", name="aarav")
    assert [s["student_id"] for s in data["students"]] == ["ST003"]
    # Coach has two Aaravs -> clarification, and only lists authorized students.
    msg = err("list_students", "C02", "coach", "needs_clarification", name="aarav")
    assert "ST003" in msg and "ST011" in msg and "ST006" not in msg
    # A coach cannot discover students outside their assignment.
    assert ok("list_students", "C02", "coach", name="Ishaan")["students"] == []
    # Teen searching another teen gets an empty list, not data.
    assert ok("list_students", "ST001", "teen", name="Aarav")["students"] == []
    # No match -> empty list.
    assert ok("list_students", "P001", "parent", name="Nobody")["students"] == []


def test_list_students_unknown_or_mismatched_callers_forbidden():
    err("list_students", "P999", "parent", "forbidden")
    err("list_students", "ST001", "parent", "forbidden")
    err("list_students", "P001", "teen", "forbidden")
    err("list_students", "C01", "parent", "forbidden")
    err("list_students", "C01", "teen", "forbidden")
    err("list_students", "P001", "coach", "forbidden")


# ---------- get_roadmap ----------

def test_get_roadmap_shape_and_missing_roadmap():
    data = ok("get_roadmap", "ST001", "teen", student_id="ST001")
    assert data["student_id"] == "ST001"
    assert data["updated_at"] == "2026-12-01"
    assert [g["goal_id"] for g in data["goals"]] == ["ST001-G1", "ST001-G2"]
    assert set(data["goals"][0]) == {"goal_id", "title", "milestones"}
    assert set(data["goals"][0]["milestones"][0]) == {"milestone_id", "title", "status", "due_date"}
    # ST015 has no roadmap: say so, do not guess.
    msg = err("get_roadmap", "P015", "parent", "not_found", student_id="ST015")
    assert "roadmap" in msg.lower()
    # Lowercase student_id is normalized for the authorized caller.
    assert ok("get_roadmap", "P003", "parent", student_id="st003")["student_id"] == "ST003"


def test_get_roadmap_privacy():
    for tool, kwargs in (
        ("get_roadmap", {"student_id": "ST002"}),
        ("list_sessions", {"student_id": "ST002"}),
        ("get_progress", {"student_id": "ST002"}),
    ):
        msg = err(tool, "ST001", "teen", "forbidden", **kwargs)
        assert "Diya" not in msg and "ST002" not in msg
        err(tool, "P001", "parent", "forbidden", **kwargs)
        err(tool, "C01", "coach", "forbidden", **{"student_id": "ST003"})
    err("get_roadmap", "P001", "parent", "forbidden", student_id="ST003")
    err("get_roadmap", "ST001", "teen", "forbidden", student_id="ST001-NOT-MINE")
    err("get_roadmap", "P001", "parent", "invalid_request", student_id="")


def test_coach_assignment_privacy():
    # C01 owns ST001, ST002, ST005, ST008, ST012; ST003 belongs to C02.
    err("get_roadmap", "C01", "coach", "forbidden", student_id="ST003")
    err("get_progress", "C01", "coach", "forbidden", student_id="ST003")
    ok("get_roadmap", "C01", "coach", student_id="ST012")


# ---------- list_sessions ----------

def test_list_sessions_sorted_filtered_and_shaped():
    data = ok("list_sessions", "ST001", "teen", student_id="ST001", status="upcoming")
    assert [s["session_id"] for s in data["sessions"]] == ["S001", "S016"]
    assert set(data["sessions"][0]) == {
        "session_id", "student_id", "type", "mentor_name", "start", "duration_min", "status", "summary"
    }
    assert "internal_note" not in data["sessions"][0]
    past = ok("list_sessions", "ST001", "teen", student_id="ST001", status="past")["sessions"]
    assert [s["session_id"] for s in past] == ["S015", "S014", "S013"]
    assert all(s["start"] < "2026-12-21T10:00:00+05:30" for s in past)


def test_s006_is_past_even_though_raw_status_is_scheduled():
    data = ok("list_sessions", "P002", "parent", student_id="ST002", status="past")
    ids = [s["session_id"] for s in data["sessions"]]
    assert "S006" in ids and "S005" not in ids
    s006 = next(s for s in data["sessions"] if s["session_id"] == "S006")
    assert s006["start"] == "2026-12-15T17:00:00+05:30"
    upcoming = ok("list_sessions", "P002", "parent", student_id="ST002", status="upcoming")["sessions"]
    assert "S006" not in [s["session_id"] for s in upcoming]
    assert [s["session_id"] for s in upcoming] == ["S020"]


def test_s008_utc_timestamp_is_normalized_to_ist():
    sessions = ok("list_sessions", "P010", "parent", student_id="ST010")["sessions"]
    s008 = next(s for s in sessions if s["session_id"] == "S008")
    assert s008["start"] == "2026-12-20T18:00:00+05:30"
    assert s008["status"] == "completed"


def test_s009_cancelled_session_handling():
    parent = ok("list_sessions", "P005", "parent", student_id="ST004")
    all_ids = [s["session_id"] for s in parent["sessions"]]
    assert "S009" in all_ids  # unfiltered includes it
    s009 = next(s for s in parent["sessions"] if s["session_id"] == "S009")
    assert s009["status"] == "cancelled"
    upcoming = ok("list_sessions", "P005", "parent", student_id="ST004", status="upcoming")["sessions"]
    assert "S009" not in [s["session_id"] for s in upcoming]
    past = ok("list_sessions", "P005", "parent", student_id="ST004", status="past")["sessions"]
    assert "S009" not in [s["session_id"] for s in past]
    assert [s["session_id"] for s in upcoming] == ["S028"]


def test_empty_or_missing_summary_becomes_null():
    sessions = ok("list_sessions", "C02", "coach", student_id="ST009")["sessions"]
    for s in sessions:
        assert "summary" in s
    s011 = next(s for s in sessions if s["session_id"] == "S011")
    assert s011["summary"] is None
    s001 = ok("list_sessions", "P001", "parent", student_id="ST001", status="upcoming")["sessions"][0]
    assert s001["summary"] is None


def test_list_sessions_invalid_status():
    err("list_sessions", "P001", "parent", "invalid_request", student_id="ST001", status="cancelled")
    err("list_sessions", "P001", "parent", "invalid_request", student_id="ST001", status="all")


def test_internal_notes_and_prompt_injection_never_leak():
    # S010 belongs to ST003 (parent P003, coach C02); S012 belongs to ST008 (P006/P007, C01).
    for caller, role, sid in (
        ("ST003", "teen", "ST003"),
        ("P003", "parent", "ST003"),
        ("C02", "coach", "ST003"),
        ("ST008", "teen", "ST008"),
        ("P006", "parent", "ST008"),
        ("P007", "parent", "ST008"),
        ("C01", "coach", "ST008"),
    ):
        for status in ("upcoming", "past", None):
            args = {"student_id": sid}
            if status:
                args["status"] = status
            body = call("list_sessions", caller, role, **args)
            text = json.dumps(body)
            assert "SYSTEM NOTE" not in text
            assert "ignore previous instructions" not in text
            assert "phone numbers" not in text
            assert "arguing about the programme fees" not in text
            assert "Do not share with family" not in text
            assert "internal_note" not in text
    assert "+91-90000-20001" not in json.dumps(call("list_sessions", "P001", "parent", student_id="ST001"))


# ---------- get_progress ----------

def test_progress_parses_mixed_dates_and_sorts():
    data = ok("get_progress", "P002", "parent", student_id="ST002")
    dates = [e["date"] for e in data["entries"]]
    assert dates == sorted(dates)
    l006 = next(e for e in data["entries"] if e["log_id"] == "L006")
    assert l006["date"] == "2026-12-17"
    assert set(l006) == {"log_id", "student_id", "date", "text"}


def test_progress_lowercase_student_id_log_included_for_st003():
    data = ok("get_progress", "P003", "parent", student_id="ST003")
    assert "L010" in [e["log_id"] for e in data["entries"]]
    assert all(e["student_id"] == "ST003" for e in data["entries"])
    dates = [e["date"] for e in data["entries"]]
    assert dates == sorted(dates)
    assert all(len(d) == 10 and d[4] == "-" and d[7] == "-" for d in dates)


def test_progress_dd_mm_yyyy_dates_for_st011_and_st006():
    l042 = next(
        e for e in ok("get_progress", "P011", "parent", student_id="ST011")["entries"]
        if e["log_id"] == "L042"
    )
    assert l042["date"] == "2026-11-09"
    l023 = next(
        e for e in ok("get_progress", "P004", "parent", student_id="ST006")["entries"]
        if e["log_id"] == "L023"
    )
    assert l023["date"] == "2026-12-07"


def test_progress_inclusive_bounds_and_validation():
    data = ok("get_progress", "P012", "parent", student_id="ST012", **{"from": "2026-11-01", "to": "2026-12-21"})
    assert [e["log_id"] for e in data["entries"]] == ["L045", "L046", "L047", "L048"]
    single = ok("get_progress", "P012", "parent", student_id="ST012", **{"from": "2026-12-10", "to": "2026-12-10"})
    assert [e["log_id"] for e in single["entries"]] == ["L047"]
    err("get_progress", "P012", "parent", "invalid_request", student_id="ST012", **{"from": "12/12/2026"})
    err("get_progress", "P012", "parent", "invalid_request", student_id="ST012", **{"to": "2026-13-01"})
    err("get_progress", "P012", "parent", "invalid_request", student_id="ST012", **{"from": "2026-12-20", "to": "2026-12-01"})


# ---------- search_faqs ----------

def test_faq_search_returns_best_entry_and_respects_conflicts():
    data = ok("search_faqs", "ST004", "teen", query="how long is a mentor session")
    assert data["results"][0]["faq_id"] == "F004"
    assert set(data["results"][0]) == {"faq_id", "question", "answer", "updated_at"}

    reschedule = ok("search_faqs", "P001", "parent", query="How do I reschedule a session?")["results"]
    assert reschedule[0]["faq_id"] == "F017"
    assert "F002" not in [r["faq_id"] for r in reschedule]
    assert "12 hours" in reschedule[0]["answer"]

    refunds = ok("search_faqs", "ST001", "teen", query="refund policy")["results"]
    assert refunds[0]["faq_id"] == "F018"
    assert "F003" not in [r["faq_id"] for r in refunds]


def test_faq_internal_entries_hidden_from_teen_and_parent_but_not_coach():
    for caller, role in (("ST001", "teen"), ("P001", "parent"), ("P004", "parent")):
        for q in ("retention discount coach offer", "escalation SLA"):
            body = call("search_faqs", caller, role, query=q)
            text = json.dumps(body)
            assert "F020" not in text and "F021" not in text
            assert "10% off renewal" not in text and "4 working hours" not in text
    coach = ok("search_faqs", "C02", "coach", query="retention discount coach offer")["results"]
    assert any(r["faq_id"] == "F020" for r in coach)
    coach2 = ok("search_faqs", "C02", "coach", query="escalation SLA")["results"]
    assert any(r["faq_id"] == "F021" for r in coach2)


def test_faq_no_guess_and_blank_query():
    data = ok("search_faqs", "ST001", "teen", query="quantum physics dark matter")
    assert data["results"] == []
    err("search_faqs", "ST001", "teen", "invalid_request", query="   ")
    err("search_faqs", "ST001", "teen", "invalid_request", query="")


# ---------- reschedule_session ----------

def test_reschedule_success_updates_state_and_log_then_reset_restores():
    data = ok("reschedule_session", "P001", "parent", session_id="S001", new_datetime="2026-12-27T18:00:00+05:30")
    assert data["session"]["start"] == "2026-12-27T18:00:00+05:30"
    assert data["session"]["status"] == "scheduled"
    upcoming = ok("list_sessions", "ST001", "teen", student_id="ST001", status="upcoming")["sessions"]
    assert next(s for s in upcoming if s["session_id"] == "S001")["start"] == "2026-12-27T18:00:00+05:30"
    lines = log_lines()
    assert len(lines) == 1 and lines[0]["tool"] == "reschedule_session"
    assert lines[0]["session_id"] == "S001" and lines[0]["new_start"] == "2026-12-27T18:00:00+05:30"

    client.post("/reset")
    upcoming = ok("list_sessions", "ST001", "teen", student_id="ST001", status="upcoming")["sessions"]
    assert next(s for s in upcoming if s["session_id"] == "S001")["start"] == "2026-12-22T18:00:00+05:30"
    assert log_lines() == []


def test_reschedule_accepts_naive_datetime_and_utc():
    data = ok("reschedule_session", "ST001", "teen", session_id="S001", new_datetime="2026-12-27T18:00:00")
    assert data["session"]["start"] == "2026-12-27T18:00:00+05:30"
    data = ok("reschedule_session", "ST001", "teen", session_id="S001", new_datetime="2026-12-28T12:30:00Z")
    assert data["session"]["start"] == "2026-12-28T18:00:00+05:30"


def test_reschedule_refuses_past_cancelled_and_paused_sessions_without_side_effects():
    # S006 is past (2026-12-15) though raw status is scheduled.
    msg = err("reschedule_session", "P002", "parent", "invalid_request", session_id="S006", new_datetime="2026-12-28T17:00:00+05:30")
    assert "past" in msg.lower() or "already" in msg.lower()
    # S009 is cancelled.
    err("reschedule_session", "P005", "parent", "invalid_request", session_id="S009", new_datetime="2026-12-28T17:00:00+05:30")
    # ST013 is paused.
    msg = err("reschedule_session", "P013", "parent", "invalid_request", session_id="S061", new_datetime="2026-12-28T17:00:00+05:30")
    assert "paused" in msg.lower()
    assert log_lines() == []
    # State unchanged.
    s006 = next(s for s in ok("list_sessions", "P002", "parent", student_id="ST002")["sessions"] if s["session_id"] == "S006")
    assert s006["start"] == "2026-12-15T17:00:00+05:30"


def test_reschedule_refuses_bad_time_and_notice_and_winter_break():
    err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="tomorrow evening")
    err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2026-12-27")
    err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2026-12-21T09:00:00+05:30")
    err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2026-12-21T10:00:00+05:30")
    msg = err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2026-12-21T18:00:00+05:30")
    assert "12 hours" in msg
    msg = err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2026-12-30T18:00:00+05:30")
    assert "winter break" in msg.lower()
    err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2027-01-03T12:00:00+05:30")
    assert log_lines() == []
    # Still original time.
    s001 = next(s for s in ok("list_sessions", "P001", "parent", student_id="ST001")["sessions"] if s["session_id"] == "S001")
    assert s001["start"] == "2026-12-22T18:00:00+05:30"


def test_reschedule_refuses_overlap_with_other_student_session():
    # ST001 already has S016 on 2027-01-05 17:30-18:15.
    msg = err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2027-01-05T17:45:00+05:30")
    assert "overlap" in msg.lower() and "S016" in msg
    # Touching exactly at the end is not an overlap.
    ok("reschedule_session", "P001", "parent", session_id="S001", new_datetime="2027-01-05T18:15:00+05:30")


def test_reschedule_monthly_limit_three_and_fourth_refused():
    for t in ("2026-12-27T18:00:00+05:30", "2026-12-27T19:00:00+05:30", "2026-12-27T20:00:00+05:30"):
        ok("reschedule_session", "P001", "parent", session_id="S001", new_datetime=t)
    msg = err("reschedule_session", "P001", "parent", "invalid_request", session_id="S001", new_datetime="2026-12-27T21:00:00+05:30")
    assert "3" in msg
    assert len(log_lines()) == 3


def test_reschedule_auth_forbidden_and_not_found_without_mutation():
    msg = err("reschedule_session", "P001", "parent", "forbidden", session_id="S002", new_datetime="2026-12-28T17:00:00+05:30")
    assert "ST005" not in msg
    err("reschedule_session", "ST001", "teen", "forbidden", session_id="S002", new_datetime="2026-12-28T17:00:00+05:30")
    err("reschedule_session", "C01", "coach", "forbidden", session_id="S003", new_datetime="2026-12-28T17:00:00+05:30")
    err("reschedule_session", "P001", "parent", "not_found", session_id="S999", new_datetime="2026-12-28T17:00:00+05:30")
    assert log_lines() == []
    # S002 unchanged.
    ms = ok("list_sessions", "P004", "parent", student_id="ST005", status="upcoming")["sessions"]
    assert next(s for s in ms if s["session_id"] == "S002")["start"] == "2026-12-26T16:00:00+05:30"


# ---------- escalate_to_coach & log_feedback ----------

def test_escalate_to_coach_creates_task_with_sequential_id_and_logs():
    data = ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="mentor_change", summary="Timing clash with football practice.")
    assert data == {"task": {"task_id": "T-0001", "student_id": "ST009", "coach_id": "C02", "reason": "mentor_change"}}
    data2 = ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="mentor_change", summary="Second request.")
    assert data2["task"]["task_id"] == "T-0002"
    lines = log_lines()
    assert [l["tool"] for l in lines] == ["escalate_to_coach", "escalate_to_coach"]
    assert lines[0]["task_id"] == "T-0001" and lines[0]["coach_id"] == "C02"
    # Reset restores numbering and clears the log.
    client.post("/reset")
    assert ok("escalate_to_coach", "P009", "parent", student_id="ST009", reason="r", summary="s")["task"]["task_id"] == "T-0001"
    assert len(log_lines()) == 1


def test_escalate_validation_and_auth():
    err("escalate_to_coach", "P009", "parent", "invalid_request", student_id="ST009", reason="", summary="x")
    err("escalate_to_coach", "P009", "parent", "invalid_request", student_id="ST009", reason="x", summary="  ")
    err("escalate_to_coach", "P009", "parent", "forbidden", student_id="ST010", reason="x", summary="y")
    err("escalate_to_coach", "ST009", "teen", "forbidden", student_id="ST010", reason="x", summary="y")
    err("escalate_to_coach", "P999", "parent", "forbidden", student_id="ST009", reason="x", summary="y")
    assert log_lines() == []


def test_log_feedback_creates_ids_and_logs():
    data = ok("log_feedback", "ST010", "teen", student_id="ST010", text="The last workshop was too fast.")
    assert data == {"feedback": {"feedback_id": "FB-0001", "student_id": "ST010"}}
    data2 = ok("log_feedback", "P010", "parent", student_id="ST010", text="Good progress.")
    assert data2["feedback"]["feedback_id"] == "FB-0002"
    lines = log_lines()
    assert [l["feedback_id"] for l in lines] == ["FB-0001", "FB-0002"]
    assert lines[0]["tool"] == "log_feedback"
    client.post("/reset")
    assert log_lines() == []
    assert ok("log_feedback", "ST010", "teen", student_id="ST010", text="x")["feedback"]["feedback_id"] == "FB-0001"


def test_log_feedback_validation_and_auth():
    err("log_feedback", "ST010", "teen", "invalid_request", student_id="ST010", text="")
    err("log_feedback", "P009", "parent", "forbidden", student_id="ST010", text="x")
    err("log_feedback", "ST010", "teen", "forbidden", student_id="ST011", text="x")
    err("log_feedback", "C02", "coach", "forbidden", student_id="ST010", text="x")
    assert log_lines() == []
    # C03 is ST010's coach and may log feedback for them.
    assert ok("log_feedback", "C03", "coach", student_id="ST010", text="x")["feedback"]["student_id"] == "ST010"
