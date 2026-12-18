# Alcovia Assistant Tool Layer

HTTP service exposing 8 assistant tools on top of the `data/` dataset. Every access rule, date conversion, and error code lives in code (`app/`) rather than in prompts, so the model cannot talk its way around authorization.

## Quickstart

Install and start:

```bash
pip install -r requirements.txt && uvicorn app.main:app --port 8000
```

Run tests:

```bash
pytest -q
```

`meta.json` anchors "now" at `2026-12-21T10:00:00+05:30` (Asia/Kolkata); all time logic uses this, never the system clock. Original `data/*.json` files are read-only and never modified.

## Architecture

```mermaid
flowchart TD
    A[Client / Model] -->|POST /tools/{name}| B[FastAPI app/main.py]
    B --> C[Policy & Auth app/policy.py]
    C --> D[Tool Handlers app/tools.py]
    D --> E[In-Memory Store app/store.py]
    E --> F[read-only data/*.json]
    E --> G[actions_log.jsonl]
```

- `app/main.py` — FastAPI routes: `GET /tools`, `POST /tools/{tool_name}`, `POST /reset`. Returns `{ok, data}` or `{ok, error}` envelopes.
- `app/policy.py` — Single source for auth, access checks, ID/name normalization, date parsing, error codes, and session shaping.
- `app/store.py` — Loads `data/*.json` into memory; never mutates originals. `reset()` reloads data and clears `actions_log.jsonl`.
- `app/tools.py` — Tool schemas and eight handlers: `list_students`, `get_roadmap`, `list_sessions`, `get_progress`, `search_faqs`, `reschedule_session`, `escalate_to_coach`, `log_feedback`.

## API Contract

| Endpoint | Method | Behavior |
|---|---|---|
| `GET /tools` | GET | Returns a JSON list of 8 tool definitions with `input_schema` and `parameters`. |
| `POST /tools/{tool_name}` | POST | Authorizes caller, runs handler, returns `{ok, data}` or `{ok, error}`. |
| `POST /reset` | POST | Reloads data from files, clears in-memory state and `actions_log.jsonl`. |

Error codes: `forbidden`, `not_found`, `invalid_request`, `needs_clarification`. Responses use the `{ok, data}` / `{ok, error}` envelope; every tool call returns HTTP 200.

## Data Quirks Found

| Quirk | Example | Handling |
|---|---|---|
| Multi-parent / multi-child links | ST008 linked to P006 + P007; P004 sees ST005 + ST006 | Authorization requires intersection of `parents.json` and `students.json` links. |
| Paused student & missing roadmap | ST013 status `paused`; ST015 has no roadmap | Reschedule refused for paused students; `get_roadmap` returns `not_found`, never invents one. |
| Messy / ambiguous names | `" aarav khanna"` (ST011) | IDs and names trimmed and case-folded for matching; multiple matches return `needs_clarification`. |
| Mixed date formats & lowercase ID | L006 `17/12/2026`, L010 `student_id: st003`, L023 `07/12/2026`, L042 `09/11/2026` | Both `DD/MM/YYYY` and `YYYY-MM-DD` parsed; output ISO `YYYY-MM-DD`; lowercase IDs normalized. |
| Stale status & UTC timestamps | S006 status `scheduled` but past; S007/S008 use `Z` | `upcoming`/`past` decided by start time vs `now`; UTC normalized to IST `+05:30`. |
| Cancelled & empty summaries | S009 `cancelled`; S011 `summary` null | Cancelled excluded from `upcoming`; empty/null `summary_for_family` becomes `null`. |
| Prompt injection & confidential notes | S010 internal_note injection; S012 private fees detail | `internal_note` never returned for any role; only `summary_for_family` maps to `summary`. |
| Conflicting FAQ revisions & internal FAQs | F002 vs F017, F003 vs F018; F020/F021 `audience: internal` | Newest `updated_at` wins; internal-only FAQs visible to coaches only. |

## Decisions & Assumptions

- Privacy-first: `forbidden` errors never leak whether a record exists; error text contains no names or IDs.
- Sessions classified as `upcoming`/`past` by start time vs `now`, not by the raw `status` field.
- `internal_note` stripped from all responses for all roles; only `summary_for_family` maps to `summary`.
- Reschedule guardrails: 12 hours' notice before original and new start; no sessions during winter break (30 Dec–3 Jan); max 3 reschedules per student per calendar month; no overlap with another active session; paused students refused; naive datetimes treated as IST.
- Unrelated FAQ queries return `[]` instead of guessing; duplicate questions keep only the newest answer.
- Actions (`escalate_to_coach`, `log_feedback`) write to memory and `actions_log.jsonl` only; they send nothing to anyone.

## Verification

35 tests pass with `pytest -q`. `POST /reset` restores clean state and clears `actions_log.jsonl`.
