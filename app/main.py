"""FastAPI app: GET /tools, POST /tools/{tool_name}, POST /reset."""

from __future__ import annotations

import json

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from . import policy
from .policy import ToolError
from .store import Store
from .tools import HANDLERS, TOOL_DEFINITIONS

app = FastAPI(title="Alcovia Assistant Tool Layer")
store = Store()


def _ok(data) -> JSONResponse:
    return JSONResponse(status_code=200, content={"ok": True, "data": data})


def _error(code: str, message: str) -> JSONResponse:
    return JSONResponse(status_code=200, content={"ok": False, "error": {"code": code, "message": message}})


@app.get("/tools")
def get_tools():
    return TOOL_DEFINITIONS


@app.post("/reset")
def reset():
    store.reset()
    return _ok({"reset": True})


@app.post("/tools/{tool_name}")
async def call_tool(tool_name: str, request: Request):
    try:
        try:
            body = json.loads(await request.body())
        except (ValueError, UnicodeDecodeError):
            raise policy.invalid_request("Request body must be valid JSON.")
        if not isinstance(body, dict):
            raise policy.invalid_request("Request body must be a JSON object.")
        if tool_name not in HANDLERS:
            raise policy.not_found(f"Unknown tool '{tool_name}'. Use GET /tools for the list of tools.")

        allowed = policy.authorize(store, body.get("caller_id"), body.get("role"))
        args = body.get("args", {})
        if args is None:
            args = {}
        if not isinstance(args, dict):
            raise policy.invalid_request("'args' must be a JSON object.")
        ctx = {
            "caller_id": policy.normalize_id(body.get("caller_id")),
            "role": body.get("role"),
        }
        data = HANDLERS[tool_name](store, allowed, args, ctx)
        return _ok(data)
    except ToolError as exc:
        return _error(exc.code, exc.message)
    except Exception:
        return _error("invalid_request", "The request could not be processed. Check the arguments and try again.")
