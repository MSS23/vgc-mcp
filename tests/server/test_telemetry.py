"""Privacy-safe tool-call telemetry and ``GET /stats``."""

import importlib.util
import json

import pytest
from mcp.types import CallToolResult, TextContent

from vgc_mcp import telemetry

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("starlette") is None, reason="requires the [remote] extra (starlette)"
)

HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
LINE_KEYS = {"event", "tool", "profile", "ms", "ok", "error_type", "result_bytes", "stale_data"}


def tool_lines(text):
    return [json.loads(x) for x in text.splitlines() if x.startswith('{"event": "tool_call"')]


@pytest.fixture(scope="module")
def client():
    from starlette.testclient import TestClient

    from vgc_mcp.server import create_http_app

    with TestClient(create_http_app()) as c:
        yield c


def call(client, name, arguments, path="/mcp"):
    r = client.post(path, json={"jsonrpc": "2.0", "id": 9, "method": "tools/call",
                                "params": {"name": name, "arguments": arguments}}, headers=HEADERS)
    assert r.status_code == 200
    return r


def test_success_logs_one_line_without_arguments(client, capsys):
    telemetry.reset()
    capsys.readouterr()
    call(client, "explain_vgc_term", {"term": "stab secret-xyz"}, path="/mcp/full")
    out = capsys.readouterr().out
    lines = tool_lines(out)
    assert len(lines) == 1
    line = lines[0]
    assert set(line) == LINE_KEYS
    assert line["tool"] == "explain_vgc_term" and line["profile"] == "full"
    assert isinstance(line["ms"], int) and line["result_bytes"] > 0
    assert "secret-xyz" not in out


def test_error_result_counts_as_failure(client, capsys):
    telemetry.reset()
    capsys.readouterr()
    call(client, "explain_vgc_term", {"term": "stab"})
    call(client, "calculate_damage_output", {})  # missing arguments: validation error
    call(client, "not_a_real_tool_secret", {}, path="/mcp/full")
    out = capsys.readouterr().out
    lines = tool_lines(out)
    assert [x["ok"] for x in lines] == [True, False, False]
    assert lines[1]["error_type"] == "ValidationError"
    assert lines[2]["tool"] == "<unknown>" and lines[2]["error_type"] == "ToolError"
    assert "not_a_real_tool_secret" not in out
    snap = telemetry.snapshot()
    assert snap["totals"]["calls"] == len(lines)
    assert snap["totals"]["errors"] == sum(1 for x in lines if not x["ok"])
    for x in lines:
        assert x["ok"] is (x["error_type"] is None)


def test_stats_endpoint_has_no_user_content(client):
    telemetry.reset()
    call(client, "explain_vgc_term", {"term": "private-name-abc"}, path="/mcp/full")
    r = client.get("/stats")
    assert r.status_code == 200
    body = r.json()
    assert {"since", "uptime_seconds", "note", "tools", "totals"} <= set(body)
    assert "resets on Render spin-down" in body["note"]
    entry = body["tools"]["explain_vgc_term"]
    assert set(entry) == {"calls", "errors", "error_types", "stale_data", "p50_ms", "p95_ms"} and entry["calls"] == 1
    assert body["totals"]["by_profile"] == {"full": 1}
    assert "private-name-abc" not in r.text


def test_instrument_is_idempotent():
    from vgc_mcp.server import mcp

    wrapped = mcp._tool_manager.call_tool
    telemetry.instrument(mcp, "full")
    assert mcp._tool_manager.call_tool is wrapped


# --- pure helpers -----------------------------------------------------------

def text(s):
    return [TextContent(type="text", text=s)]


def test_result_error_shapes():
    err = json.dumps({"success": False, "error": "pokemon_not_found", "message": "x"}, indent=2)
    assert telemetry.result_error(text(err)) == "pokemon_not_found"
    assert telemetry.result_error(text(json.dumps({"error": "boom"}, indent=2))) == "boom"
    assert telemetry.result_error(text(json.dumps({"ok": 1, "error": "late"}, indent=2))) is None
    assert telemetry.result_error(text("plain text")) is None
    assert telemetry.result_error((text("{}"), {"success": False, "error": "invalid_parameter"})) == "invalid_parameter"
    assert telemetry.result_error((text("{}"), {"success": True, "error": None})) is None
    assert telemetry.result_error(CallToolResult(content=text("x"), isError=True)) == "is_error"
    assert telemetry.result_error(CallToolResult(content=text("x"), structuredContent={"headline": "ok"})) is None


def test_result_bytes_counts_utf8():
    assert telemetry.result_bytes(text("é")) == 2
    assert telemetry.result_bytes((text("abc"), {"a": 1})) == 3 + len('{"a": 1}')


def test_result_bytes_counts_structured_only_and_never_raises():
    assert telemetry.result_bytes(CallToolResult(content=[], structuredContent={"k": "é"})) == len('{"k": "\\u00e9"}')
    loop: dict = {}
    loop["self"] = loop
    assert telemetry.result_bytes(([], loop)) == 0


async def test_cancellation_propagates_unrecorded(capsys):
    import asyncio

    class Manager:
        async def call_tool(self, name, arguments, **kw):
            raise asyncio.CancelledError

    class Server:
        _tool_manager = Manager()

    telemetry.reset()
    server = Server()
    telemetry.instrument(server, "core")
    with pytest.raises(asyncio.CancelledError):
        await server._tool_manager.call_tool("slow", {})
    assert tool_lines(capsys.readouterr().out) == []
    assert "slow" not in telemetry.snapshot()["tools"]


def test_percentiles_nearest_rank():
    values = list(range(1, 101))
    assert telemetry._percentile(values, 50) == 50
    assert telemetry._percentile(values, 95) == 95
    assert telemetry._percentile([7], 95) == 7


async def test_wrapper_records_exceptions_and_reraises(capsys):
    class Manager:
        async def call_tool(self, name, arguments, context=None, convert_result=False):
            raise RuntimeError("nope") from KeyError("k")

    class Server:
        _tool_manager = Manager()

    telemetry.reset()
    server = Server()
    telemetry.instrument(server, "core")
    with pytest.raises(RuntimeError):
        await server._tool_manager.call_tool("boom", {"secret": 1})
    line = tool_lines(capsys.readouterr().out)[-1]
    assert line["ok"] is False and line["error_type"] == "KeyError" and line["result_bytes"] == 0
    assert telemetry.snapshot()["tools"]["boom"]["errors"] == 1


async def test_telemetry_failure_never_breaks_the_call(monkeypatch):
    class Manager:
        async def call_tool(self, name, arguments, **kw):
            return text("fine")

    class Server:
        _tool_manager = Manager()

    def broken(*a, **k):
        raise ValueError("sink down")

    monkeypatch.setattr(telemetry, "record", broken)
    server = Server()
    telemetry.instrument(server, "core")
    assert await server._tool_manager.call_tool("x", {}) == text("fine")


def test_stale_data_is_detected_and_counted(capsys):
    mismatch = {"data_source": {"regulation_mismatch": True}}
    assert telemetry.stale_data((text("{}"), mismatch))
    assert telemetry.stale_data(text(json.dumps({"data_source": {"stale": True}}, indent=2)))
    assert telemetry.stale_data(CallToolResult(content=text("x"), structuredContent=mismatch))
    assert not telemetry.stale_data((text("{}"), {"data_source": {"regulation_mismatch": False, "stale": False}}))

    telemetry.reset()
    telemetry.record("calc", "core", 5, True, None, 10, True)
    telemetry.record("calc", "core", 5, False, "pokemon_not_found", 10)
    telemetry.record("calc", "core", 5, False, "Pokemon not found: private-name-abc", 10)
    snap = telemetry.snapshot()
    assert snap["tools"]["calc"]["stale_data"] == snap["totals"]["stale_data"] == 1
    # A free-text error is counted, never named, on the public endpoint.
    assert snap["tools"]["calc"]["error_types"] == {"error": 1, "pokemon_not_found": 1}
    assert [x["stale_data"] for x in tool_lines(capsys.readouterr().out)] == [True, False, False]
