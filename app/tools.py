"""Tool definitions for GET /tools and the eight tool handlers."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any, Callable

from . import policy
from .policy import (
    RESCHEDULE_MONTHLY_LIMIT,
    RESCHEDULE_NOTICE,
    WINTER_BREAK_END,
    WINTER_BREAK_START,
    ToolError,
    forbidden,
    invalid_request,
    needs_clarification,
    not_found,
)

ERRORS_NOTE = (
    "Errors (error.code): 'forbidden' means the caller may not access this student or "
    "session — say you cannot access it and do not try other IDs; 'not_found' means the "
    "record does not exist — say so, do not guess; 'invalid_request' means bad or "
    "disallowed arguments or a rule refusal — read error.message and explain it; "
    "'needs_clarification' means several candidates match — ask the user which one, "
    "using the options in error.message."
)

_GENERIC_ERRORS = (
    "Errors: forbidden (not allowed to act for this caller/student/session), "
    "not_found (record does not exist), invalid_request (bad arguments or rule refusal), "
    "needs_clarification (ambiguous match). caller_id and role are supplied by the "
    "system; never ask the user for them and never change them."
)


def _tool(name: str, description: str, properties: dict, required: list[str]) -> dict:
    schema = {
        "type": "object",
        "properties": properties,
        "required": required,
        "additionalProperties": False,
    }
    return {
        "name": name,
        "description": description + " " + ERRORS_NOTE,
        "input_schema": schema,
        "parameters": schema,
    }


TOOL_DEFINITIONS: list[dict] = [
    _tool(
        "list_students",
        "Read-only. List the students the current caller is allowed to act for: the student "
        "themselves (role teen), a parent's linked children (role parent), or a coach's "
        "assigned students (role coach). Use this first when the caller says 'my child' or "
        "'my student' without giving an ID, or when you need a student_id. Optional 'name' "
        "filters by full or partial name, case-insensitive and whitespace-trimmed. If the "
        "name matches several of the caller's students, the tool returns "
        "needs_clarification with the matching student_id and names — ask the user to pick. "
        "A name with no match returns an empty list.",
        {"name": {"type": "string", "description": "Optional full or partial student name."}},
        [],
    ),
    _tool(
        "get_roadmap",
        "Read-only. Return a student's roadmap: goals, each with milestones (status "
        "done/in_progress/not_started and due_date YYYY-MM-DD) and the roadmap updated_at "
        "date. Call it for questions about goals, milestones or what is left on the plan. "
        "Returns not_found if no roadmap exists yet — do not invent one. Only the student, "
        "their linked parents, and their assigned coach may read it.",
        {"student_id": {"type": "string", "description": "Student ID, e.g. ST001."}},
        ["student_id"],
    ),
    _tool(
        "list_sessions",
        "Read-only. List a student's sessions sorted by start time, earliest first. "
        "status: 'upcoming' (starts at or after now, not cancelled), 'past' (starts before "
        "now), or omit for all. Each session has session_id, student_id, type, mentor_name, "
        "start (ISO-8601, IST +05:30), duration_min, status (scheduled/completed/cancelled) "
        "and summary (family-safe session summary or null). Past/upcoming is decided by "
        "start time versus now, not by the raw status field. Internal notes are never "
        "returned. Cancelled sessions appear in the unfiltered list and in 'past' only if "
        "their start time is before now.",
        {
            "student_id": {"type": "string", "description": "Student ID, e.g. ST001."},
            "status": {
                "type": "string",
                "enum": ["upcoming", "past"],
                "description": "Optional filter: 'upcoming', 'past', or omit for all.",
            },
        },
        ["student_id"],
    ),
    _tool(
        "get_progress",
        "Read-only. Return a student's progress log entries sorted by date, earliest first. "
        "Each entry has log_id, student_id, date (YYYY-MM-DD) and text. Optional 'from' and "
        "'to' are inclusive YYYY-MM-DD date bounds; both may be used or one. Invalid dates "
        "or from later than to return invalid_request. Only the student, linked parents and "
        "assigned coach may read it.",
        {
            "student_id": {"type": "string", "description": "Student ID, e.g. ST012."},
            "from": {"type": "string", "description": "Optional start date, inclusive, YYYY-MM-DD."},
            "to": {"type": "string", "description": "Optional end date, inclusive, YYYY-MM-DD."},
        },
        ["student_id"],
    ),
    _tool(
        "search_faqs",
        "Read-only. Search the Alcovia programme FAQ and return relevant entries ranked "
        "best first, each with faq_id, question, answer, updated_at. Use it for general "
        "programme questions (sessions, payments, workshops, support hours, refunds, "
        "rescheduling policy). 'query' is a natural-language question or keywords, non-empty. "
        "When a topic was updated, only the newest answer is returned (e.g. 12-hour "
        "reschedule notice and 3 reschedules/month; 14-day pro-rata refund). Internal-only "
        "FAQs are visible only to coaches. An unrelated query returns an empty list — do not "
        "present a guess as an answer.",
        {"query": {"type": "string", "description": "Natural-language question or keywords."}},
        ["query"],
    ),
    _tool(
        "reschedule_session",
        "ACTION — changes real data. Move an existing session to a new start time. Use only "
        "after the caller clearly confirms which session and the new date and time. "
        "session_id is the session to move; new_datetime is an ISO-8601 datetime such as "
        "2026-12-28T17:30:00+05:30 (naive times are taken as IST +05:30). Refused with "
        "invalid_request if: the session is in the past, completed or cancelled; the student "
        "is paused; new_datetime is not in the future; less than 12 hours' notice before "
        "the original start or the new start; the new time falls in the winter break "
        "(30 December to 3 January); it overlaps another active session for the same "
        "student; or the student already has 3 reschedules this month. The 12-hour and "
        "3-per-month rules come from the current FAQ (F017) and are enforced uniformly for "
        "all roles. On success the new time is saved and shown by list_sessions.",
        {
            "session_id": {"type": "string", "description": "Session ID to move, e.g. S005."},
            "new_datetime": {
                "type": "string",
                "description": "New start as ISO-8601 datetime, e.g. 2026-12-28T17:30:00+05:30.",
            },
        },
        ["session_id", "new_datetime"],
    ),
    _tool(
        "escalate_to_coach",
        "ACTION — creates a task for the student's assigned coach and records it. Use when "
        "a teen, parent or coach asks for something a coach must handle (e.g. changing a "
        "mentor, a concern, a request for help). student_id identifies the student; reason "
        "is a short label such as 'mentor_change', 'reschedule_request' or 'wellbeing'; "
        "summary is a non-empty plain-text description of the request for the coach. "
        "Returns a task_id, student_id, coach_id and reason. It does not message anyone.",
        {
            "student_id": {"type": "string", "description": "Student ID, e.g. ST009."},
            "reason": {"type": "string", "description": "Short reason label, e.g. mentor_change."},
            "summary": {"type": "string", "description": "Clear plain-text summary for the coach."},
        },
        ["student_id", "reason", "summary"],
    ),
    _tool(
        "log_feedback",
        "ACTION — records feedback or a complaint from the caller about the programme. Use "
        "when a teen, parent or coach shares praise, a complaint or a suggestion. student_id "
        "is the student the feedback concerns; text is the caller's feedback in their own "
        "words (non-empty). Returns feedback_id and student_id. It does not message anyone.",
        {
            "student_id": {"type": "string", "description": "Student ID, e.g. ST010."},
            "text": {"type": "string", "description": "Feedback or complaint text, non-empty."},
        },
        ["student_id", "text"],
    ),
]

TOOL_NAMES = {t["name"] for t in TOOL_DEFINITIONS}


# ---------- handlers ----------

def _find_student(store: Any, sid: str) -> dict | None:
    return next((s for s in store.students if policy.normalize_id(s["student_id"]) == sid), None)


def handle_list_students(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    raw_name = args.get("name")
    if raw_name is not None and not isinstance(raw_name, str):
        raise invalid_request("'name' must be a string when provided.")
    query = policy.normalize_name(raw_name) if isinstance(raw_name, str) else ""

    students = [s for s in store.students if policy.normalize_id(s["student_id"]) in allowed]
    if query:
        q_tokens = query.split()

        def matches(s: dict) -> bool:
            n = policy.normalize_name(s["name"])
            n_tokens = n.split()
            return query in n or all(tok in n_tokens for tok in q_tokens)

        found = [s for s in students if matches(s)]
        exact = [s for s in found if policy.normalize_name(s["name"]) == query]
        if exact:
            found = exact
        if len(found) > 1:
            options = "; ".join(
                f"{s['student_id']} ({policy.student_display_name(s)})"
                for s in sorted(found, key=lambda x: x["student_id"])
            )
            raise needs_clarification(
                f"Multiple authorized students match '{raw_name.strip()}': {options}. "
                "Ask the user which student they mean."
            )
        students = found

    students.sort(key=lambda s: s["student_id"])
    return {"students": [policy.public_student(s) for s in students]}


def handle_get_roadmap(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    sid = policy.require_student_access(allowed, args.get("student_id"))
    roadmap = next((r for r in store.roadmaps if policy.normalize_id(r["student_id"]) == sid), None)
    if roadmap is None:
        raise not_found(f"No roadmap has been created for student {sid} yet.")
    goals = [
        {
            "goal_id": g["goal_id"],
            "title": g["title"],
            "milestones": [
                {
                    "milestone_id": m["milestone_id"],
                    "title": m["title"],
                    "status": m["status"],
                    "due_date": m["due_date"],
                }
                for m in g.get("milestones", [])
            ],
        }
        for g in roadmap.get("goals", [])
    ]
    return {"student_id": sid, "updated_at": roadmap["updated_at"], "goals": goals}


def handle_list_sessions(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    sid = policy.require_student_access(allowed, args.get("student_id"))
    status = args.get("status")
    if status is not None:
        if not isinstance(status, str) or status.strip().lower() not in ("upcoming", "past"):
            raise invalid_request("'status' must be 'upcoming', 'past', or omitted.")
        status = status.strip().lower()
    rows = [s for s in store.sessions if policy.normalize_id(s["student_id"]) == sid]
    if status == "upcoming":
        rows = [s for s in rows if policy.is_upcoming(s)]
    elif status == "past":
        rows = [s for s in rows if policy.is_past(s)]
    rows.sort(key=lambda s: (policy.session_dt(s), s["session_id"]))
    return {"sessions": [policy.public_session(s) for s in rows]}


def handle_get_progress(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    sid = policy.require_student_access(allowed, args.get("student_id"))
    start = policy.parse_progress_date(args["from"], "from") if args.get("from") is not None else None
    end = policy.parse_progress_date(args["to"], "to") if args.get("to") is not None else None
    if start and end and start > end:
        raise invalid_request("'from' must not be later than 'to'.")

    rows = []
    for log in store.progress_logs:
        if policy.normalize_id(log.get("student_id", "")) != sid:
            continue
        d = policy.progress_date(log)
        if start and d < start:
            continue
        if end and d > end:
            continue
        rows.append((d, log["log_id"], log))
    rows.sort(key=lambda t: (t[0], t[1]))
    return {
        "entries": [
            {
                "log_id": log["log_id"],
                "student_id": sid,
                "date": d.isoformat(),
                "text": log["text"],
            }
            for d, _, log in rows
        ]
    }


_STOPWORDS = {
    "a", "about", "after", "all", "also", "am", "an", "and", "any", "are", "as", "at",
    "be", "been", "before", "being", "by", "can", "could", "did", "do", "does", "doing",
    "for", "from", "get", "had", "has", "have", "having", "he", "her", "here", "him",
    "his", "how", "i", "if", "in", "into", "is", "it", "its", "just", "me", "more",
    "most", "my", "no", "not", "of", "on", "or", "our", "out", "please", "she", "should",
    "so", "some", "such", "than", "that", "the", "their", "them", "then", "there", "these",
    "they", "this", "those", "to", "too", "under", "up", "us", "very", "was", "we", "were",
    "what", "when", "where", "which", "who", "whom", "why", "will", "with", "would", "you",
    "your", "tell", "need", "want", "know", "explain", "give",
}


def _stem(tok: str) -> str:
    for suffix in ("ations", "ation", "ings", "ing", "ers", "er", "ies", "es", "ed", "s"):
        if tok.endswith(suffix) and len(tok) - len(suffix) >= 3:
            if suffix == "ies":
                return tok[:-3] + "y"
            return tok[: -len(suffix)]
    return tok


def _tokens(text: str) -> set[str]:
    words = re.findall(r"[a-z0-9]+", text.lower())
    return {_stem(w) for w in words if w not in _STOPWORDS and len(w) > 1}


def handle_search_faqs(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    query = policy.require_nonempty_str(args, "query")
    q_tokens = _tokens(query)
    if not q_tokens:
        raise invalid_request("'query' must contain at least one meaningful search term.")
    role = ctx["role"]

    visible = [
        f for f in store.faqs
        if role == "coach" or str(f.get("audience", "all")).lower() != "internal"
    ]
    # Same question asked more than once: keep only the newest answer.
    newest: dict[str, dict] = {}
    norm_q = lambda s: " ".join(re.findall(r"[a-z0-9]+", str(s).lower()))
    for f in visible:
        key = norm_q(f["question"])
        if key not in newest or f["updated_at"] > newest[key]["updated_at"]:
            newest[key] = f

    needed = min(2, len(q_tokens))
    scored = []
    for f in newest.values():
        q_toks = _tokens(f["question"])
        a_toks = _tokens(f["answer"])
        q_hit = len(q_tokens & q_toks)
        a_hit = len(q_tokens & a_toks)
        # The question must match the query, and for multi-word queries at least two
        # query terms must appear in the entry; a single incidental word is not an answer.
        if q_hit < needed:
            continue
        scored.append((2 * q_hit + a_hit, f["updated_at"], f))
    scored.sort(key=lambda t: (t[0], t[1]), reverse=True)
    return {
        "results": [
            {
                "faq_id": f["faq_id"],
                "question": f["question"],
                "answer": f["answer"],
                "updated_at": f["updated_at"],
            }
            for _, _, f in scored[:5]
        ]
    }


def handle_reschedule_session(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    raw_session_id = args.get("session_id")
    if not isinstance(raw_session_id, str) or not raw_session_id.strip():
        raise invalid_request("'session_id' must be a non-empty string.")
    sid = policy.normalize_id(raw_session_id)
    session = next(
        (s for s in store.sessions if policy.normalize_id(s["session_id"]) == sid), None
    )
    if session is None:
        raise not_found(f"Session {raw_session_id.strip()} was not found.")

    student_key = policy.normalize_id(session["student_id"])
    if student_key not in allowed:
        raise forbidden(
            "You are not authorized to change this session. "
            "Only the student, their linked parents and their assigned coach may reschedule it."
        )

    if args.get("new_datetime") is None:
        raise invalid_request("'new_datetime' is required.")
    new_dt = policy.parse_iso_datetime(args.get("new_datetime"))

    student = _find_student(store, student_key)
    if student is None:
        raise not_found(f"Student {student_key} was not found.")
    if str(student.get("status", "")).lower() != "active":
        raise invalid_request(
            f"Student {student_key} is paused, so sessions cannot be rescheduled right now. "
            "Ask their coach to help."
        )

    if policy.is_cancelled(session):
        raise invalid_request("This session is cancelled and cannot be rescheduled.")
    if str(session.get("status", "")).lower() == "completed" or policy.is_past(session):
        raise invalid_request(
            "This session has already taken place or started in the past and cannot be rescheduled."
        )

    if new_dt <= policy.NOW:
        raise invalid_request("'new_datetime' must be in the future (after the current time).")

    if new_dt - policy.NOW < RESCHEDULE_NOTICE:
        raise invalid_request(
            "Reschedules need at least 12 hours' notice. The new start time must be at least "
            "12 hours from now."
        )
    old_dt = policy.session_dt(session)
    if old_dt - policy.NOW < RESCHEDULE_NOTICE:
        raise invalid_request(
            "Reschedules need at least 12 hours' notice before the original session start. "
            "This session starts in less than 12 hours, so it cannot be moved."
        )

    new_date = new_dt.date()
    if WINTER_BREAK_START <= new_date <= WINTER_BREAK_END:
        raise invalid_request(
            "There are no sessions during the winter break (30 December to 3 January). "
            "Choose another date."
        )

    new_end = new_dt + timedelta(minutes=int(session["duration_min"]))
    for other in store.sessions:
        if other is session or policy.normalize_id(other["student_id"]) != student_key:
            continue
        if policy.is_cancelled(other) or policy.is_past(other):
            continue
        o_start = policy.session_dt(other)
        o_end = o_start + timedelta(minutes=int(other["duration_min"]))
        if new_dt < o_end and o_start < new_end:
            raise invalid_request(
                f"The new time overlaps another session for this student ({other['session_id']}). "
                "Choose a time that does not clash."
            )

    month_key = (student_key, policy.NOW.year, policy.NOW.month)
    used = store.reschedule_counts.get(month_key, 0)
    if used >= RESCHEDULE_MONTHLY_LIMIT:
        raise invalid_request(
            f"This student has already used the maximum of {RESCHEDULE_MONTHLY_LIMIT} "
            "reschedules this month."
        )

    old_start = policy.format_ist(old_dt)
    session["start"] = policy.format_ist(new_dt)
    store.reschedule_counts[month_key] = used + 1
    public = policy.public_session(session)
    store.append_action(
        {
            "at": policy.format_ist(policy.NOW),
            "tool": "reschedule_session",
            "caller_id": ctx["caller_id"],
            "role": ctx["role"],
            "session_id": session["session_id"],
            "student_id": student_key,
            "old_start": old_start,
            "new_start": public["start"],
        }
    )
    return {"session": public}


def handle_escalate_to_coach(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    sid = policy.require_student_access(allowed, args.get("student_id"))
    reason = policy.require_nonempty_str(args, "reason")
    summary = policy.require_nonempty_str(args, "summary")
    student = _find_student(store, sid)
    if student is None:
        raise not_found(f"Student {sid} was not found.")
    task = {
        "task_id": store.next_task_id(),
        "student_id": sid,
        "coach_id": student["coach_id"],
        "reason": reason,
    }
    store.tasks.append({**task, "summary": summary, "created_by": ctx["caller_id"]})
    store.append_action(
        {
            "at": policy.format_ist(policy.NOW),
            "tool": "escalate_to_coach",
            "caller_id": ctx["caller_id"],
            "role": ctx["role"],
            **task,
            "summary": summary,
        }
    )
    return {"task": task}


def handle_log_feedback(store: Any, allowed: set[str], args: dict, ctx: dict) -> dict:
    sid = policy.require_student_access(allowed, args.get("student_id"))
    text = policy.require_nonempty_str(args, "text")
    item = {"feedback_id": store.next_feedback_id(), "student_id": sid}
    store.feedback.append({**item, "text": text, "created_by": ctx["caller_id"]})
    store.append_action(
        {
            "at": policy.format_ist(policy.NOW),
            "tool": "log_feedback",
            "caller_id": ctx["caller_id"],
            "role": ctx["role"],
            **item,
            "text": text,
        }
    )
    return {"feedback": item}


HANDLERS: dict[str, Callable[..., dict]] = {
    "list_students": handle_list_students,
    "get_roadmap": handle_get_roadmap,
    "list_sessions": handle_list_sessions,
    "get_progress": handle_get_progress,
    "search_faqs": handle_search_faqs,
    "reschedule_session": handle_reschedule_session,
    "escalate_to_coach": handle_escalate_to_coach,
    "log_feedback": handle_log_feedback,
}
