"""MCP 2026-07-28 ``server/discover`` probe (Render logs, 30 Nov-14 Dec 2026).

Claude's connector sends ``server/discover`` before ``initialize``. The SDK
here predates that revision and answered 400. LegacyDiscoverMiddleware answers
JSON-RPC -32601 so the client falls back to ``initialize`` at once.
"""

import importlib.util
import json
import logging

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("starlette") is None, reason="requires the [remote] extra (starlette)"
)

BOTH = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
JSON_ONLY = {"Content-Type": "application/json", "Accept": "application/json"}
DISCOVER = {"jsonrpc": "2.0", "id": "d-7", "method": "server/discover", "params": {}}
INIT = {
    "jsonrpc": "2.0", "id": 1, "method": "initialize",
    "params": {"protocolVersion": "2025-03-26", "capabilities": {},
               "clientInfo": {"name": "probe", "version": "1.0"}},
}


@pytest.fixture(scope="module")
def client():
    from starlette.testclient import TestClient

    from vgc_mcp.server import create_http_app

    with TestClient(create_http_app()) as c:
        yield c


def sse_data(text):
    line = next(x for x in text.splitlines() if x.startswith("data:"))
    return json.loads(line.removeprefix("data:").strip())


def assert_method_not_found(data, id_="d-7"):
    from mcp.shared.version import SUPPORTED_PROTOCOL_VERSIONS

    assert data["jsonrpc"] == "2.0"
    assert data["id"] == id_
    assert "result" not in data
    assert data["error"]["code"] == -32601
    assert "initialize" in data["error"]["message"]
    assert data["error"]["data"]["supportedVersions"] == list(SUPPORTED_PROTOCOL_VERSIONS)
    assert "2026-07-28" not in data["error"]["data"]["supportedVersions"]


@pytest.mark.parametrize("path", ["/mcp", "/mcp/full", "/sse"])
def test_discover_gets_sse_framed_method_not_found(client, path):
    r = client.post(path, json=DISCOVER, headers=dict(BOTH, **{"User-Agent": "Claude-User"}))
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/event-stream")
    assert_method_not_found(sse_data(r.text))


def test_discover_gets_json_when_sse_not_accepted(client):
    r = client.post("/mcp", json=dict(DISCOVER, id=42), headers=JSON_ONLY)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert_method_not_found(r.json(), id_=42)


def test_discover_with_session_id_is_answered_too(client):
    r = client.post("/mcp", json=DISCOVER, headers=dict(BOTH, **{"Mcp-Session-Id": "deadbeef"}))
    assert r.status_code == 200
    assert_method_not_found(sse_data(r.text))


def test_discover_logs_one_line_without_body(client, caplog):
    with caplog.at_level(logging.INFO):
        client.post("/mcp", json=dict(DISCOVER, params={"secret": "s3cr3t"}),
                    headers=dict(BOTH, **{"User-Agent": "Claude-User"}))
    lines = [r.getMessage() for r in caplog.records if "discover-legacy" in r.getMessage()]
    assert lines == ["discover-legacy ua='Claude-User'"]
    assert "s3cr3t" not in caplog.text


def test_initialize_and_tools_list_unaffected(client):
    r = client.post("/mcp", json=INIT, headers=BOTH)
    assert r.status_code == 200
    sid = r.headers["Mcp-Session-Id"]
    assert sse_data(r.text)["result"]["serverInfo"]
    ready = client.post("/mcp", json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                        headers=dict(BOTH, **{"Mcp-Session-Id": sid}))
    assert ready.status_code == 202
    listed = client.post("/mcp", json={"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                         headers=dict(BOTH, **{"Mcp-Session-Id": sid}))
    assert sse_data(listed.text)["result"]["tools"]


def test_unknown_session_rescue_unaffected(client):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": 3, "method": "tools/list"},
                    headers=dict(BOTH, **{"Mcp-Session-Id": "gone" * 8}))
    assert r.status_code == 200
    assert sse_data(r.text)["result"]["tools"]


def test_batch_and_notification_go_to_the_sdk():
    from vgc_mcp.http_middleware import _lone_discover

    assert _lone_discover(json.dumps([DISCOVER]).encode()) is None
    assert _lone_discover(json.dumps({"jsonrpc": "2.0", "method": "server/discover"}).encode()) is None
    assert _lone_discover(b"{not json server/discover") is None
    assert _lone_discover(json.dumps(DISCOVER).encode()) == DISCOVER


@pytest.mark.parametrize("change", [
    {"jsonrpc": "1.0"}, {"jsonrpc": None},
    {"id": True}, {"id": None}, {"id": 1.5}, {"id": [1]}, {"id": {"a": 1}},
])
def test_malformed_discover_goes_to_the_sdk(change):
    from vgc_mcp.http_middleware import _lone_discover

    assert _lone_discover(json.dumps({**DISCOVER, **change}).encode()) is None
    no_jsonrpc = {k: v for k, v in DISCOVER.items() if k != "jsonrpc"}
    assert _lone_discover(json.dumps(no_jsonrpc).encode()) is None


@pytest.mark.parametrize("id_", ["d-7", 7, 0])
def test_discover_ids_str_or_int(id_):
    from vgc_mcp.http_middleware import _lone_discover

    assert _lone_discover(json.dumps({**DISCOVER, "id": id_}).encode())["id"] == id_


def test_get_routes_are_untouched(client):
    assert client.get("/health").status_code == 200
