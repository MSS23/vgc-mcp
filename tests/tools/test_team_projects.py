"""Exercise the project tool boundary including request-scoped authorization."""

import asyncio
import hashlib
import json
from types import SimpleNamespace

import pytest
from mcp.server.fastmcp import FastMCP
from starlette.datastructures import Headers

from vgc_mcp.tools import project_tools

SAVE = "save_team_project"
READ = "read_team_project"
DELETE = "delete_team_project"
GOALS = {"1": [{"kind": "outspeed", "opponent_name": "Garchomp"}]}
TEAM = {"name": "Regional", "regulation": "reg_md_champs", "team_paste": "Rillaboom\n- Fake Out",
        "benchmarks_by_slot": GOALS}


@pytest.fixture
def call(monkeypatch, tmp_path):
    monkeypatch.setattr(project_tools, "_stdio", False)
    monkeypatch.setenv("VGC_PROJECT_DIR", str(tmp_path))
    monkeypatch.setenv("VGC_PROJECT_KEYS", json.dumps({
        user: hashlib.sha256((user * 32).encode()).hexdigest() for user in ("a", "b")
    }))
    mcp = FastMCP()
    project_tools.register_project_tools(mcp)
    for tool in mcp._tool_manager.list_tools():
        assert not {"ctx", "owner", "token", "key"} & tool.parameters["properties"].keys()

    async def invoke(tool, user="a", **kwargs):
        request = None if user is None else SimpleNamespace(headers=Headers({"x-vgc-project-key": user * 32}))
        ctx = SimpleNamespace(request_context=SimpleNamespace(request=request))
        return await mcp._tool_manager.call_tool(tool, kwargs, context=ctx)
    return invoke


async def test_save_reload_versions_and_export(call):
    assert (await call(SAVE, **TEAM))["version"] == 1
    assert "error" in await call(SAVE, **TEAM)
    saves = await asyncio.gather(*(call(SAVE, expected_version=1, notes="New", **TEAM) for _ in range(2)))
    assert sum("error" in edit for edit in saves) == 1
    assert (await call(READ))["projects"][0]["version"] == 2
    history = await call(READ, action="history", name=TEAM["name"])
    assert [v["version"] for v in history["versions"]] == [2, 1]
    old = await call(READ, action="load", name=TEAM["name"], version=1)
    assert old["notes"] == ""
    exported = json.loads((await call(READ, action="export", name=TEAM["name"]))["content"])
    assert exported["notes"] == "New"
    assert exported["benchmarks_by_slot"]["1"][0]["opponent_name"] == "Garchomp"
    assert exported["team_paste"] == TEAM["team_paste"]
    assert "error" in await call(DELETE, name=TEAM["name"], expected_version=1)
    assert (await call(DELETE, name=TEAM["name"], expected_version=2))["deleted_versions"] == 2
    assert (await call(READ))["projects"] == []


async def test_isolation_and_local_access(call, monkeypatch):
    assert "error" in await call(SAVE, user=None, **TEAM)
    monkeypatch.setattr(project_tools, "_stdio", True)
    assert (await call(SAVE, user=None, **TEAM))["version"] == 1
    assert (await call(READ))["projects"] == []
    await call(SAVE, **TEAM)
    assert (await call(READ, user="b"))["projects"] == []
    assert "error" in await call(READ, user="b", action="load", name=TEAM["name"])
    assert "error" in await call(DELETE, user="b", name=TEAM["name"], expected_version=1)
    assert (await call(READ))["projects"]
    assert "error" in await call(READ, user="bad")
    monkeypatch.delenv("VGC_PROJECT_KEYS")
    assert "error" in await call(READ)


async def test_invalid_project_inputs(call):
    for change in ({"benchmarks_by_slot": {"2": GOALS["1"]}}, {"team_paste": " "},
                   {"team_paste": "Pikachu\n\n" * 7}, {"name": "\t"}):
        assert "error" in await call(SAVE, **(TEAM | change))
    assert (await call(READ))["projects"] == []


async def test_streamable_http_private_projects(call):
    import httpx

    server = FastMCP(stateless_http=True, json_response=True)
    project_tools.register_project_tools(server)
    app = server.streamable_http_app()
    async with server.session_manager.run(), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://127.0.0.1:8000"
    ) as client:
        async def invoke(tool, user, **args):
            headers = {"Accept": "application/json, text/event-stream"}
            if user:
                headers["X-VGC-Project-Key"] = user * 32
            result = await client.post("/mcp", headers=headers, json={
                "jsonrpc": "2.0", "id": 1, "method": "tools/call",
                "params": {"name": tool, "arguments": args},
            })
            return result.json()["result"]["structuredContent"]

        assert (await invoke(SAVE, "a", **TEAM))["version"] == 1
        assert (await invoke(READ, "a"))["projects"][0]["name"] == TEAM["name"]
        assert (await invoke(READ, "b"))["projects"] == []
        assert "error" in await invoke(READ, None)
