"""Smoke half of the local gate (scripts/check.ps1 runs both modes).

    python scripts/gate_smoke.py server   # boot the built wheel, check /health and MCP
    python scripts/gate_smoke.py screens  # screenshot the four ui:// cards

Offline: card data comes from the stub species in tests/test_mcp_apps.py and the
browser blocks every network request, so nothing remote is read or written.
``screens`` needs only Playwright, which may live in a different Python.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import secrets
import socket
import subprocess
import sys
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
ARTIFACTS = ROOT / "gate-artifacts"
SITE = ARTIFACTS / "site"  # check.ps1 installs the built wheel here
CARDS_JSON = ARTIFACTS / "cards.json"
BOOT_TIMEOUT_S = 60
VIEWPORTS = ((1280, 800), (390, 844))
# Text that only shows once the card has rendered its data.
EXPECTED_TEXT = {"damage-calc": "Moonblast", "team-card": "Incineroar", "speed-tiers": "Trick Room", "spread-lab": "Incineroar"}

# Minimal MCP Apps host: answers ui/initialize, then sends the tool result.
HOST_HTML = """<!DOCTYPE html><style>body{margin:0}iframe{border:0;width:100%;height:100vh;display:block}</style>
<iframe id="card"></iframe><script>
const frame = document.getElementById("card");
window.load = (html, payload) => {
  addEventListener("message", (ev) => {
    const m = ev.data;
    if (ev.source !== frame.contentWindow || !m || m.jsonrpc !== "2.0") return;
    const send = (body) => frame.contentWindow.postMessage({jsonrpc: "2.0", ...body}, "*");
    if (m.method === "ui/notifications/size-changed") frame.style.height = m.params.height + "px";
    if (m.method === "ui/notifications/initialized")
      send({method: "ui/notifications/tool-result", params: {structuredContent: payload}});
    if (m.id !== undefined && m.method) send({id: m.id, result: {}});
  });
  frame.srcdoc = html;
};
</script>"""


def check(ok: bool, message: str) -> None:
    if not ok:
        raise RuntimeError(message)


async def card_payloads() -> dict[str, Any]:
    """Run the real render tools on the test suite's stub species."""
    from mcp.server.fastmcp import FastMCP

    from tests.test_mcp_apps import BASES, DAMAGE_ARGS, MOVES, PASTE
    from vgc_mcp.tools.render_tools import register_render_tools
    from vgc_mcp_core.api.pokeapi import PokeAPIClient, PokeAPIError
    from vgc_mcp_core.team.manager import TeamManager

    class StubPokeAPI(PokeAPIClient):
        async def get_base_stats(self, name):
            return BASES[name.lower().replace(" ", "-")][0]

        async def get_pokemon_types(self, name):
            return BASES[name.lower().replace(" ", "-")][1]

        async def get_move(self, name, user_name=None):
            return MOVES[name.lower()]

        async def get_pokemon_abilities(self, name):
            return ["Intimidate"]

        async def _do_fetch(self, endpoint):  # anything not stubbed stays offline
            raise PokeAPIError(f"gate is offline: {endpoint}")

    server = FastMCP("gate")
    register_render_tools(server, StubPokeAPI(), None, TeamManager())
    calls = {
        "damage-calc": ("render_damage_calc", DAMAGE_ARGS),
        "team-card": ("render_team_card", {"paste": PASTE, "regulation": "reg_f"}),
        "spread-lab": ("render_spread_lab", {
            "pokemon_paste": "Incineroar\nAbility: Blaze\nSPs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Flare Blitz",
            "benchmarks": [{
                "kind": "survive", "move": "moonblast",
                "opponent_paste": "Flutter Mane\nAbility: Protosynthesis\nSPs: 32 SpA / 32 Spe / 2 HP\nTimid Nature\n- Moonblast",
            }],
        }),
        "speed-tiers": ("render_speed_tiers", {
            "entries": [{"name": n, "nature": "serious", "speed_investment": 0} for n in BASES],
            "your_pokemon": "incineroar",
        }),
    }
    payloads = {}
    for card, (tool, args) in calls.items():
        result = await server._tool_manager._tools[tool].run(args)
        check(not result.isError, f"{tool} failed: {result.structuredContent}")
        payloads[card] = result.structuredContent
    return payloads


def server_smoke() -> None:
    sys.path.insert(0, str(ROOT))
    import vgc_mcp
    from scripts import verify_production as vp
    from vgc_mcp.profiles import CORE_TOOLS, FULL_TOOL_COUNT
    from vgc_mcp.ui import CARDS, resource_uri

    check(Path(vgc_mcp.__file__).is_relative_to(SITE), f"not testing the built wheel: {vgc_mcp.__file__}")

    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    base = f"http://127.0.0.1:{port}"
    env = {k: v for k, v in os.environ.items() if not k.startswith("VGC_MCP_")}
    env["PORT"] = str(port)
    keys = [secrets.token_hex(32) for _ in range(2)]
    env["VGC_PROJECT_DIR"] = str(ARTIFACTS / "test-projects")
    env["VGC_PROJECT_KEYS"] = json.dumps({
        str(index): hashlib.sha256(key.encode()).hexdigest() for index, key in enumerate(keys)
    })
    exe = SITE / "bin" / ("vgc-mcp-http.exe" if os.name == "nt" else "vgc-mcp-http")

    with open(ARTIFACTS / "server.log", "wb") as log:
        proc = subprocess.Popen([str(exe)], env=env, stdout=log, stderr=log)
        try:
            deadline = time.monotonic() + BOOT_TIMEOUT_S
            while True:
                check(proc.poll() is None, "vgc-mcp-http exited early, see gate-artifacts/server.log")
                try:
                    status, _, body = vp._request(f"{base}/health", timeout=5)
                    break
                except OSError:
                    check(time.monotonic() < deadline, "/health never answered, see gate-artifacts/server.log")
                    time.sleep(0.5)
            health = json.loads(body)
            check(status == 200 and health["status"] == "healthy", f"unhealthy: {status} {body}")
            (ARTIFACTS / "health.json").write_text(json.dumps(health, indent=2), encoding="utf-8")
            print(f"GET /health {status}: {body}")
            for path in ("/", "/stats", "/share", "/example"):
                status, _, _ = vp._request(base + path, timeout=10)
                check(status == 200, f"GET {path} returned {status}")
                print(f"GET {path} {status}")

            html = {}
            for path, expected in (("/mcp", len(CORE_TOOLS)), ("/mcp/full", FULL_TOOL_COUNT)):
                url = base + path
                session = vp._open_session(url)
                listed = len(vp._list_tools(url, session))
                check(listed == expected, f"{path} lists {listed} tools, expected {expected}")
                welcome = vp._call_tool(url, session, 3, "welcome_new_user", {})
                check(bool(welcome) and not welcome.get("result", {"isError": True}).get("isError"),
                      f"{path} welcome_new_user failed: {welcome}")
                if path == "/mcp":
                    def project_call(key: str, tool_name: str, **arguments: Any) -> dict[str, Any]:
                        headers = {**vp.MCP_HEADERS, "Mcp-Session-Id": session}
                        if key:
                            headers["X-VGC-Project-Key"] = key
                        code, _, raw = vp._request(url, method="POST", headers=headers, payload={
                            "jsonrpc": "2.0", "id": 8, "method": "tools/call",
                            "params": {"name": tool_name, "arguments": arguments},
                        })
                        check(code == 200, f"{tool_name} status {code}")
                        return vp._sse_json(raw)["result"]["structuredContent"]

                    check("error" in project_call("", "read_team_project"), "anonymous project access")
                    saved = project_call(keys[0], "save_team_project", name="Gate",
                                         team_paste="Incineroar\nAbility: Blaze\n- Flare Blitz", regulation="reg_f")
                    check(saved.get("version") == 1, f"project save failed: {saved}")
                    check(project_call(keys[1], "read_team_project").get("projects") == [], "project isolation failed")
                    loaded = project_call(keys[0], "read_team_project", action="load", name="Gate")
                    check("Incineroar" in loaded.get("team_paste", ""), "project load failed")
                    deleted = project_call(keys[0], "delete_team_project", name="Gate", expected_version=1)
                    check(deleted.get("deleted_versions") == 1, "project deletion failed")
                    print("Private project isolation and round trip passed")
                    for i, card in enumerate(CARDS):
                        reply, _ = vp._post_mcp(url, {
                            "jsonrpc": "2.0", "id": 10 + i, "method": "resources/read",
                            "params": {"uri": resource_uri(card)},
                        }, session_id=session)
                        html[card] = reply["result"]["contents"][0]["text"]
                vp._close_session(url, session)
                print(f"MCP {path}: {listed} tools, welcome_new_user ok")
        finally:
            if os.name == "nt":  # the .exe launcher runs Python as a child process
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(proc.pid)], capture_output=True)
            else:
                proc.terminate()
            proc.wait(timeout=15)

    payloads = asyncio.run(card_payloads())
    CARDS_JSON.write_text(
        json.dumps({c: {"html": html[c], "payload": payloads[c]} for c in CARDS}), encoding="utf-8")


def screens() -> None:
    from playwright.sync_api import sync_playwright

    out = ARTIFACTS / "screenshots"
    out.mkdir(exist_ok=True)
    cards = json.loads(CARDS_JSON.read_text(encoding="utf-8"))
    with sync_playwright() as p:
        browser = p.chromium.launch()
        for card, data in cards.items():
            for width, height in VIEWPORTS:
                page = browser.new_page(viewport={"width": width, "height": height}, reduced_motion="reduce")
                errors: list[str] = []
                page.on("pageerror", lambda e, errors=errors: errors.append(str(e)))
                page.route("**/*", lambda route: route.abort())  # sprites fall back to icons
                page.set_content(HOST_HTML)
                page.evaluate("([html, payload]) => load(html, payload)", [data["html"], data["payload"]])
                frame = page.frame_locator("#card")
                root = frame.locator("main" if card == "spread-lab" else "#app")
                root.wait_for(state="visible", timeout=15000)
                text = root.inner_text()
                check(EXPECTED_TEXT[card].lower() in text.lower(), f"{card}: {EXPECTED_TEXT[card]!r} not shown")
                page.wait_for_timeout(300)  # let the size-changed message resize the frame
                path = out / f"{card}-{width}.png"
                page.screenshot(path=str(path), full_page=True)
                check(not errors, f"{card} page errors: {errors}")
                page.close()
                print(f"screenshot {path}")
        browser.close()


if __name__ == "__main__":
    {"server": server_smoke, "screens": screens}[sys.argv[1]]()
