"""Session rescue on the hosted HTTP transport (production incident, 2 Dec 2026).

After a Render free-plan spin-down every in-memory MCP session dies. Claude
then sent requests with a stale ``Mcp-Session-Id`` (SDK: 404) or none at all
(SDK: 400), and the MCP App card showed "Unable to reach". SessionTolerantMCP
serves those statelessly instead, while live sessions keep their state.
"""

import importlib.util
import json

import pytest

pytestmark = pytest.mark.skipif(
    importlib.util.find_spec("starlette") is None, reason="requires the [remote] extra (starlette)"
)

HEADERS = {"Content-Type": "application/json", "Accept": "application/json, text/event-stream"}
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


def envelope(response):
    assert response.status_code == 200, response.text
    if response.headers.get("content-type", "").startswith("application/json"):
        return response.json()
    line = next(x for x in response.text.splitlines() if x.startswith("data:"))
    return json.loads(line.removeprefix("data:").strip())


def rpc(client, method, params=None, *, session=None, path="/mcp", id_=2):
    headers = dict(HEADERS, **({"Mcp-Session-Id": session} if session else {}))
    return client.post(path, json={"jsonrpc": "2.0", "id": id_, "method": method, "params": params or {}},
                       headers=headers)


def start(client, path="/mcp"):
    r = client.post(path, json=INIT, headers=HEADERS)
    assert r.status_code == 200
    sid = r.headers["Mcp-Session-Id"]
    ready = client.post(path, json={"jsonrpc": "2.0", "method": "notifications/initialized"},
                        headers=dict(HEADERS, **{"Mcp-Session-Id": sid}))
    assert ready.status_code == 202
    return sid


@pytest.mark.parametrize("path", ["/mcp", "/mcp/full", "/sse"])
def test_missing_session_id_is_served(client, path):
    data = envelope(rpc(client, "tools/list", path=path))
    assert data["result"]["tools"]


@pytest.mark.parametrize("path", ["/mcp", "/mcp/full"])
def test_unknown_session_id_is_served(client, path):
    data = envelope(rpc(client, "tools/list", session="deadbeef" * 4, path=path))
    assert data["result"]["tools"]


def test_initialize_with_stale_id_opens_a_new_session(client):
    r = client.post("/mcp", json=INIT, headers=dict(HEADERS, **{"Mcp-Session-Id": "stale"}))
    assert r.status_code == 200
    assert r.headers["Mcp-Session-Id"] != "stale"


def test_live_session_keeps_its_state(client):
    full = "/mcp/full"
    sid = start(client, full)
    envelope(rpc(client, "tools/call", {"name": "set_session_regulation", "arguments": {"regulation": "Reg H"}},
                 session=sid, path=full))
    data = envelope(rpc(client, "tools/call", {"name": "get_current_regulation_info", "arguments": {}},
                        session=sid, path=full, id_=3))
    assert json.loads(data["result"]["content"][0]["text"])["current_regulation"] == "reg_h"


def test_delete_unknown_session_is_not_404(client):
    r = client.delete("/mcp", headers={"Mcp-Session-Id": "gone"})
    assert r.status_code == 200


@pytest.mark.parametrize("path", ["/mcp", "/mcp/full"])
def test_card_resource_served_with_csp(client, path):
    from vgc_mcp.ui import RESOURCE_UI_META, UI_MIME_TYPE, resource_uri

    sid = start(client, path)
    data = envelope(rpc(client, "resources/read", {"uri": resource_uri("damage-calc")}, session=sid, path=path))
    content = data["result"]["contents"][0]
    assert content["mimeType"] == UI_MIME_TYPE
    meta = content["_meta"]
    assert meta["ui"]["csp"]["resourceDomains"] == RESOURCE_UI_META["csp"]["resourceDomains"]
    assert meta["ttlMs"] == 3_600_000 and meta["cacheScope"] == "private"


def test_health_reports_uptime(client):
    body = client.get("/health").json()
    assert body["uptime_seconds"] >= 0
    assert body["started_at"].endswith("Z")


@pytest.mark.parametrize("method", [42, {}, ["tools/list"], True])
def test_invalid_method_reaches_sdk_validation(client, method):
    response = client.post("/mcp", json={"jsonrpc": "2.0", "id": 1, "method": method}, headers=HEADERS)
    assert response.status_code == 400


def test_rescue_logs_escape_untrusted_fields(monkeypatch):
    from vgc_mcp.http_middleware import _log_rescue
    from vgc_mcp_core.config import logger

    lines = []
    monkeypatch.setattr(logger, "info", lambda fmt, *args: lines.append(fmt % args))
    _log_rescue("missing", "tools/list\nforged", "agent\r\nforged")
    assert "\n" not in lines[0]
    assert "\r" not in lines[0]


def test_two_apps_constructed_before_start_have_independent_managers():
    from starlette.testclient import TestClient

    from vgc_mcp.server import create_http_app

    first, second = create_http_app(), create_http_app()
    with TestClient(first) as a, TestClient(second) as b:
        assert start(a)
        assert start(b)
