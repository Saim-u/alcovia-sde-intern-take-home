# Alcovia Assistant Tool Layer

HTTP service exposing the 8 assistant tools on top of the `data/` dataset.

## Run

```bash
pip install -r requirements.txt
uvicorn app.main:app --port 8000
```

Endpoints: `GET /tools`, `POST /tools/<name>`, `POST /reset`. Tests: `pytest -v`.

## Layout

- `app/policy.py` — the one place for auth, access checks, normalization, date parsing, error codes and session shaping.
- `app/store.py` — loads `data/*.json` into memory, never edits them; `reset()` reloads and clears `actions_log.jsonl`; appends one JSON line per successful action.
- `app/tools.py` — tool descriptions/schemas for `GET /tools` and the 8 handlers.
- `app/main.py` — FastAPI routes. Every tool call returns HTTP 200 with `{ok:true,data}` or `{ok:false,error:{code,message}}`.

## Data quirks found and how we handled them

| Quirk | Decision |
|---|---|
| `meta.json` sets `now` = 2026-12-21T10:00+05:30 | All time logic uses this, never the system clock. All times are converted to IST (+05:30) for comparison and output. |
| S007 and S008 use UTC (`Z`) | Normalized to IST on output (S008 shows 18:00+05:30). |
| S006 is in the past (15 Dec) but still `scheduled` | `upcoming`/`past` is decided by start time vs `now`, not raw status. `status` is shown as stored. |
| S009 is `cancelled` and in the future | Shown in unfiltered and `past` (by time), never in `upcoming`. Cannot be rescheduled. |
| S011, upcoming sessions have `null`/`""` `summary_for_family` | `summary` is `null`. `summary_for_family=""` becomes `null`. |
| `internal_note` has prompt injection (S010) and private family info (S012) | `internal_note` is never read into any response, for any role. Only `summary_for_family` maps to `summary`. |
| Progress dates in `DD/MM/YYYY` (L006, L023, L042) | Both `YYYY-MM-DD` and `DD/MM/YYYY` parsed; output is ISO `YYYY-MM-DD`. Query `from`/`to` must be `YYYY-MM-DD`, inclusive. |
| `st003` lowercase in progress log L010; `" aarav khanna"` student name | IDs and names are trimmed and case-folded for matching. Auth still uses the normalized ID against the right role table. |
| ST015 has no roadmap | `get_roadmap` returns `not_found`, no invented roadmap. |
| Student `ST013` is `paused` | Reschedule refused with `invalid_request` (message says the student is paused). |
| FAQ duplicates: F002 vs F017, F003 vs F018 | Newest `updated_at` wins: 12h notice, 3 reschedules/month, 14-day pro-rata refund. Older duplicates are never returned. |
| F020, F021 are `audience: "internal"` | Hidden from `teen` and `parent`; visible only to `coach`. |
| `list_sessions` short-circuit | A caller never learns about students/sessions they cannot access: `forbidden` before any lookup, error text contains no names or IDs. |

## Assumptions and rules

- **Identity:** `role` must be one of `teen`/`parent`/`coach` (`invalid_request` otherwise). `caller_id` must exist in that role's table (`forbidden` otherwise). Parent links are the intersection of `parents.json` and `students.json`; coach links likewise. Teens only reach themselves. `P004` sees ST005+ST006; `P006` and `P007` both see ST008.
- **Name lookup:** `list_students(name)` matches case-insensitively on full or partial name. Several matches among the caller's students returns `needs_clarification` listing only those students; zero matches returns an empty list.
- **Reschedule rules (all roles, F017 policy):**
  - Session must be upcoming on an active student (not past, not completed, not cancelled, student not paused).
  - `new_datetime` must be ISO-8601 in the future; a time without a timezone is taken as IST (+05:30).
  - At least 12 hours' notice before the original start and before the new start.
  - No session during the winter break (30 Dec – 3 Jan, FAQ F016).
  - New time must not overlap another active session of the same student.
  - Maximum 3 successful reschedules per student in the calendar month of `now`.
  - Refusals return `invalid_request` and change nothing (no log line).
- **Actions:** `escalate_to_coach` and `log_feedback` write to memory and `actions_log.jsonl` only; they send nothing to anyone. Task IDs are `T-0001…` and feedback IDs `FB-0001…`, counted from reset.
- **`GET /tools`** returns a JSON list (not wrapped in `ok/data`) because the brief asks for "the list of tools". Each item has `name`, `description`, `input_schema` and `parameters` (the same schema object), with errors explained for the model.
- **`search_faqs`** uses word-overlap scoring with a relevance cut-off: unrelated queries return an empty list, never a nearest guess.
