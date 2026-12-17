"""Privacy-safe tool-call telemetry for the hosted HTTP server.

Every tool call emits one JSON line on stdout::

    {"event": "tool_call", "tool": "calculate_damage_output", "profile": "core",
     "ms": 42, "ok": true, "error_type": null, "result_bytes": 1830,
     "stale_data": false}

``stale_data`` marks an answer built on outdated usage data: an older
regulation's Smogon file or a cached Limitless snapshot whose refresh failed.
Only the tool name, the profile, timing, outcome and result size are kept:
never arguments, results, session ids, IPs or user agents. In-memory
aggregates since process start back ``GET /stats``; they reset whenever
Render spins the instance down.

Installed by ``create_http_app`` only. The stdio transport uses stdout for the
protocol itself, so it must never be instrumented.
"""

from __future__ import annotations

import json
import math
import re
import sys
import time
from collections import deque
from datetime import datetime, timezone
from typing import Any

# Percentiles use each tool's most recent calls only, so memory stays bounded.
_WINDOW = 1000

_STARTED = datetime.now(timezone.utc)
_STARTED_MONO = time.monotonic()
_calls: dict[str, int] = {}
_errors: dict[str, int] = {}
_durations: dict[str, deque[int]] = {}
_by_profile: dict[str, int] = {}
_error_types: dict[str, dict[str, int]] = {}
_stale: dict[str, int] = {}
# What data_source.py writes when the numbers are not the live regulation's own.
_STALE_MARKS = ('"regulation_mismatch": true', '"stale": true')
# /stats is public: a raw {"error": "<message>"} could carry user text, so only code-shaped values are counted by name.
_CODE = re.compile(r"[a-z]+(_[a-z]+)+|[A-Z][A-Za-z]*(Error|Exception)")


def instrument(server: Any, profile: str) -> None:
    """Time every ``call_tool`` on ``server``'s tool manager. Idempotent."""
    manager = server._tool_manager
    if getattr(manager, "_vgc_telemetry", False):
        return
    original = manager.call_tool

    async def call_tool(name: str, arguments: dict[str, Any], *args: Any, **kwargs: Any) -> Any:
        start = time.perf_counter()
        # The name is client input: only registered names are logged/kept.
        label = name if name in getattr(manager, "_tools", {name: None}) else "<unknown>"
        try:
            result = await original(name, arguments, *args, **kwargs)
        except Exception as exc:  # not BaseException: cancellation propagates untouched
            _safe_record(label, profile, start, None, exc)
            raise
        _safe_record(label, profile, start, result, None)
        return result

    manager.call_tool = call_tool
    manager._vgc_telemetry = True


def _safe_record(name: str, profile: str, start: float, result: Any, exc: Exception | None) -> None:
    try:
        ms = int((time.perf_counter() - start) * 1000)
        error_type: str | None
        stale = False
        if exc is not None:
            ok, error_type, size = False, type(exc.__cause__ or exc).__name__, 0
        else:
            error_type = result_error(result)
            ok, size, stale = error_type is None, result_bytes(result), stale_data(result)
        record(name, profile, ms, ok, error_type, size, stale)
    except Exception:  # telemetry must never break a tool call
        pass


def record(
    tool: str, profile: str, ms: int, ok: bool, error_type: str | None, size: int, stale: bool = False
) -> None:
    """Count one call and write its log line."""
    _calls[tool] = _calls.get(tool, 0) + 1
    if not ok:
        _errors[tool] = _errors.get(tool, 0) + 1
        code = error_type if error_type and _CODE.fullmatch(error_type) else "error"
        kinds = _error_types.setdefault(tool, {})
        kinds[code] = kinds.get(code, 0) + 1
    if stale:
        _stale[tool] = _stale.get(tool, 0) + 1
    _durations.setdefault(tool, deque(maxlen=_WINDOW)).append(ms)
    _by_profile[profile] = _by_profile.get(profile, 0) + 1
    line = {
        "event": "tool_call",
        "tool": tool,
        "profile": profile,
        "ms": ms,
        "ok": ok,
        "error_type": error_type,
        "result_bytes": size,
        "stale_data": stale,
    }
    sys.stdout.write(json.dumps(line) + "\n")
    sys.stdout.flush()


def _blocks(result: Any) -> list[Any]:
    if isinstance(result, tuple):  # (content blocks, structured dict)
        result = result[0]
    content = getattr(result, "content", result)  # CallToolResult
    return list(content) if isinstance(content, (list, tuple)) else []


def result_bytes(result: Any) -> int:
    """UTF-8 bytes of the text/data blocks plus the structured payload, as sent."""
    total = 0
    for block in _blocks(result):
        text = getattr(block, "text", None) or getattr(block, "data", None)
        if isinstance(text, str):
            total += len(text.encode("utf-8"))
    structured = result[1] if isinstance(result, tuple) and len(result) == 2 else getattr(result, "structuredContent", None)
    if structured is not None:
        try:
            total += len(json.dumps(structured, default=str).encode("utf-8"))
        except Exception:  # unserializable or circular: count what we can, never raise
            pass
    return total


def stale_data(result: Any) -> bool:
    """True when the result says its usage data is outdated (see ``_STALE_MARKS``)."""
    structured = result[1] if isinstance(result, tuple) and len(result) == 2 else getattr(result, "structuredContent", None)
    if structured is not None:  # walk the payload: no second serialisation of large results
        try:
            return _flagged(structured)
        except RecursionError:
            return False
    parts = [getattr(block, "text", None) for block in _blocks(result)]
    return any(mark in part for part in parts if isinstance(part, str) for mark in _STALE_MARKS)


def _flagged(node: Any) -> bool:
    if isinstance(node, dict):
        return any((key in ("regulation_mismatch", "stale") and value is True) or _flagged(value)
                   for key, value in node.items())
    return isinstance(node, (list, tuple)) and any(_flagged(item) for item in node)


def _dict_error(payload: Any) -> str | None:
    if not isinstance(payload, dict):
        return None
    if payload.get("success") is False or payload.get("error"):
        code = payload.get("error")
        return code if isinstance(code, str) and code else "error"
    return None


def result_error(result: Any) -> str | None:
    """Error code of a tool result that reports failure, else None."""
    if isinstance(result, tuple) and len(result) == 2:
        return _dict_error(result[1])
    if getattr(result, "isError", False):
        return _dict_error(getattr(result, "structuredContent", None)) or "is_error"
    structured = getattr(result, "structuredContent", None)
    if structured is not None:
        return _dict_error(structured)
    blocks = _blocks(result)
    if len(blocks) != 1:
        return None
    text = getattr(blocks[0], "text", None)
    # FastMCP serialises dicts with indent=2 in key order; error dicts lead
    # with "success" or "error", so successes are never parsed.
    if not isinstance(text, str) or not text.startswith(('{\n  "success": false', '{\n  "error"')):
        return None
    try:
        return _dict_error(json.loads(text))
    except ValueError:
        return None


def _percentile(values: list[int], pct: float) -> int:
    ordered = sorted(values)
    rank = math.ceil(pct / 100 * len(ordered))  # nearest-rank
    return ordered[max(0, min(len(ordered), rank) - 1)]


def snapshot() -> dict[str, Any]:
    """Aggregates for ``GET /stats``: tool names and numbers only."""
    tools = {
        name: {
            "calls": _calls[name],
            "errors": _errors.get(name, 0),
            "error_types": dict(sorted(_error_types.get(name, {}).items())),
            "stale_data": _stale.get(name, 0),
            "p50_ms": _percentile(list(_durations[name]), 50),
            "p95_ms": _percentile(list(_durations[name]), 95),
        }
        for name in sorted(_calls)
    }
    every = [ms for d in _durations.values() for ms in d]
    calls = sum(_calls.values())
    return {
        "since": _STARTED.isoformat().replace("+00:00", "Z"),
        "uptime_seconds": int(time.monotonic() - _STARTED_MONO),
        "note": "in-memory since last start; resets on Render spin-down",
        "tools": tools,
        "totals": {
            "calls": calls,
            "errors": sum(_errors.values()),
            "stale_data": sum(_stale.values()),
            "tools_used": len(_calls),
            "by_profile": dict(sorted(_by_profile.items())),
            "p50_ms": _percentile(every, 50) if every else None,
            "p95_ms": _percentile(every, 95) if every else None,
        },
    }


def reset() -> None:
    """Clear aggregates (tests)."""
    _calls.clear()
    _errors.clear()
    _durations.clear()
    _by_profile.clear()
    _error_types.clear()
    _stale.clear()
