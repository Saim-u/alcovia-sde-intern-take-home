"""Single source of truth for auth, normalization, dates and error rules."""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

TZ = timezone(timedelta(hours=5, minutes=30))
_DATA_DIR = Path(__file__).resolve().parent.parent / "data"
with (_DATA_DIR / "meta.json").open(encoding="utf-8") as _fh:
    NOW: datetime = datetime.fromisoformat(json.load(_fh)["now"]).astimezone(TZ)

ROLES = ("teen", "parent", "coach")
ERROR_CODES = ("forbidden", "not_found", "invalid_request", "needs_clarification")

RESCHEDULE_NOTICE = timedelta(hours=12)
RESCHEDULE_MONTHLY_LIMIT = 3
# FAQ F016: no sessions from 30 December to 3 January (inclusive).
WINTER_BREAK_START = date(2026, 12, 30)
WINTER_BREAK_END = date(2027, 1, 3)


class ToolError(Exception):
    def __init__(self, code: str, message: str) -> None:
        assert code in ERROR_CODES
        super().__init__(message)
        self.code = code
        self.message = message


def invalid_request(message: str) -> ToolError:
    return ToolError("invalid_request", message)


def forbidden(message: str) -> ToolError:
    return ToolError("forbidden", message)


def not_found(message: str) -> ToolError:
    return ToolError("not_found", message)


def needs_clarification(message: str) -> ToolError:
    return ToolError("needs_clarification", message)


# ---------- normalization ----------

def normalize_id(value: Any) -> str:
    return value.strip().upper() if isinstance(value, str) else ""


def normalize_name(value: str) -> str:
    return " ".join(value.strip().lower().split())


def require_nonempty_str(args: dict, key: str) -> str:
    value = args.get(key)
    if not isinstance(value, str) or not value.strip():
        raise invalid_request(f"'{key}' must be a non-empty string.")
    return value.strip()


# ---------- dates ----------

def parse_iso_datetime(value: Any) -> datetime:
    """Parse an ISO-8601 datetime. Naive values are taken as IST. Returns IST."""
    if not isinstance(value, str) or not value.strip():
        raise invalid_request("'new_datetime' must be an ISO-8601 datetime string.")
    raw = value.strip()
    if "T" not in raw and " " not in raw:
        raise invalid_request(
            "'new_datetime' must include a date and a time, e.g. 2026-12-28T17:30:00+05:30."
        )
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        raise invalid_request(
            "'new_datetime' is not a valid ISO-8601 datetime. Use e.g. 2026-12-28T17:30:00+05:30."
        )
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def format_ist(dt: datetime) -> str:
    return dt.astimezone(TZ).isoformat(timespec="seconds")


def _parse_log_date(raw: str) -> date:
    raw = raw.strip()
    for fmt in ("%Y-%m-%d", "%d/%m/%Y"):
        try:
            return datetime.strptime(raw, fmt).date()
        except ValueError:
            continue
    raise ValueError(f"bad date {raw!r}")


def parse_progress_date(value: Any, key: str) -> date:
    if not isinstance(value, str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}", value.strip()):
        raise invalid_request(f"'{key}' must be a date in YYYY-MM-DD format.")
    try:
        return datetime.strptime(value.strip(), "%Y-%m-%d").date()
    except ValueError:
        raise invalid_request(f"'{key}' is not a valid calendar date: {value!r}.")


def progress_date(log: dict) -> date:
    try:
        return _parse_log_date(str(log.get("date", "")))
    except ValueError:
        raise not_found(f"Progress entry {log.get('log_id')} has an unreadable date.")


# ---------- authentication & authorization ----------

def authorize(store: Any, caller_id: Any, role: Any) -> set[str]:
    """Validate caller identity for the claimed role. Return authorized student IDs.

    Raises invalid_request for malformed identity or role, forbidden for unknown callers
    or mismatched role tables.
    """
    if role not in ROLES:
        raise invalid_request("'role' must be one of: teen, parent, coach.")
    if not isinstance(caller_id, str) or not caller_id.strip():
        raise invalid_request("'caller_id' must be a non-empty string.")
    cid = normalize_id(caller_id)

    if role == "teen":
        student = next((s for s in store.students if normalize_id(s["student_id"]) == cid), None)
        if student is None:
            raise forbidden("This caller is not a recognised student. Access denied.")
        return {normalize_id(student["student_id"])}

    if role == "parent":
        parent = next((p for p in store.parents if normalize_id(p["parent_id"]) == cid), None)
        if parent is None:
            raise forbidden("This caller is not a recognised parent. Access denied.")
        parent_links = {normalize_id(s) for s in parent.get("student_ids", [])}
        allowed: set[str] = set()
        for student in store.students:
            sid = normalize_id(student["student_id"])
            child_links = {normalize_id(p) for p in student.get("parent_ids", [])}
            if sid in parent_links and cid in child_links:
                allowed.add(sid)
        return allowed

    # coach
    coach = next((c for c in store.coaches if normalize_id(c["coach_id"]) == cid), None)
    if coach is None:
        raise forbidden("This caller is not a recognised coach. Access denied.")
    coach_links = {normalize_id(s) for s in coach.get("student_ids", [])}
    allowed = set()
    for student in store.students:
        sid = normalize_id(student["student_id"])
        if sid in coach_links and normalize_id(student.get("coach_id", "")) == cid:
            allowed.add(sid)
    return allowed


def require_student_access(allowed: set[str], student_id: Any) -> str:
    """Return the normalized student_id if the caller may act for it, else forbidden."""
    if not isinstance(student_id, str) or not student_id.strip():
        raise invalid_request("'student_id' must be a non-empty string.")
    sid = normalize_id(student_id)
    if sid not in allowed:
        raise forbidden(
            "You are not authorized to access this student's information. "
            "Only the student, their linked parents and their assigned coach may access it."
        )
    return sid


# ---------- session helpers ----------

def session_dt(session: dict) -> datetime:
    return parse_iso_datetime_for_stored(session["start"])


def parse_iso_datetime_for_stored(raw: str) -> datetime:
    dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=TZ)
    return dt.astimezone(TZ)


def is_past(session: dict) -> bool:
    return session_dt(session) < NOW


def is_cancelled(session: dict) -> bool:
    return str(session.get("status", "")).lower() == "cancelled"


def is_upcoming(session: dict) -> bool:
    return not is_past(session) and not is_cancelled(session)


def public_session(session: dict) -> dict:
    """Shape a session for output. Never exposes internal_note."""
    summary = session.get("summary_for_family")
    if not isinstance(summary, str) or not summary.strip():
        summary = None
    return {
        "session_id": session["session_id"],
        "student_id": normalize_id(session["student_id"]),
        "type": session["type"],
        "mentor_name": session["mentor_name"],
        "start": format_ist(session_dt(session)),
        "duration_min": session["duration_min"],
        "status": session["status"],
        "summary": summary,
    }


def public_student(student: dict) -> dict:
    return {
        "student_id": student["student_id"],
        "name": student["name"].strip(),
        "grade": student["grade"],
        "coach_id": student["coach_id"],
        "status": student["status"],
    }


def student_display_name(student: dict) -> str:
    return " ".join(str(student["name"]).split())
