#!/usr/bin/env python3
"""Drive the real VGC MCP server over HTTP, offline, and keep the evidence. See SKILL.md.

    python .cursor/skills/verify-vgc-mcp/verify.py launch  --run ID
    python .cursor/skills/verify-vgc-mcp/verify.py doctor  --run ID
    python .cursor/skills/verify-vgc-mcp/verify.py call    --run ID TOOL [JSON | @file] [--expect TEXT ...]
    python .cursor/skills/verify-vgc-mcp/verify.py card    --run ID [--width 390]
    python .cursor/skills/verify-vgc-mcp/verify.py cleanup --run ID

Any Python 3.11+ runs it (``card`` needs Playwright); the server itself uses .venv.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))

from scripts import gate_smoke  # noqa: E402  (stdlib-only imports)
from scripts import verify_production as vp  # noqa: E402

# Species and moves come from tests/test_mcp_apps.py; it has no abilities, so they are here.
ABILITIES = {
    "incineroar": ["blaze", "intimidate"],
    "flutter-mane": ["protosynthesis"],
    "amoonguss": ["effect-spore", "regenerator"],
    "koraidon": ["orichalcum-pulse"],
    "rillaboom": ["overgrow", "grassy-surge"],
}
BOOT_TIMEOUT_S = 90
# gate_smoke's card host answers every request with {}; this one sends tools/call to the server.
HOST_REPLY = "if (m.id !== undefined && m.method) send({id: m.id, result: {}});"
HOST_FORWARD = """if (m.id !== undefined && m.method === "tools/call")
      window.callTool(m.params).then((result) => send({id: m.id, result}));
    else if (m.id !== undefined && m.method) send({id: m.id, result: {}});"""


def source_hash() -> str:
    digest = hashlib.sha256()
    for path in sorted((ROOT / "src").rglob("*")):
        if path.is_file() and "__pycache__" not in path.parts:
            digest.update(path.relative_to(ROOT).as_posix().encode() + path.read_bytes())
    return digest.hexdigest()[:12]


class Run:
    def __init__(self, run_id: str) -> None:
        if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]*", run_id):
            sys.exit(f"bad --run {run_id!r}: use letters, digits, - and _")
        self.id = run_id
        self.dir = ROOT / "gate-artifacts" / "verify" / run_id  # the gate keeps verify/
        self.scratch = self.dir / "scratch"  # deleted by cleanup
        self.state_file = self.scratch / "state.json"

    def state(self) -> dict[str, Any]:
        if not self.state_file.exists():
            sys.exit(f"run {self.id} is not up: launch it first")
        return json.loads(self.state_file.read_text(encoding="utf-8"))

    def health(self, state: dict[str, Any]) -> dict[str, Any]:
        """/health of OUR server: the revision is this run's nonce, so a stranger on the port fails."""
        _, _, body = vp._request(state["base"] + "/health", timeout=5)
        health = json.loads(body)
        gate_smoke.check(health.get("revision") == state["revision"], f"port is not ours: {health}")
        return health

    def post(self, method: str, params: dict[str, Any]) -> dict[str, Any]:
        state = self.state()
        self.health(state)
        state["calls"] += 1
        self.state_file.write_text(json.dumps(state), encoding="utf-8")
        reply, _ = vp._post_mcp(state["base"] + "/mcp", {
            "jsonrpc": "2.0", "id": 100 + state["calls"], "method": method, "params": params,
        }, session_id=state["session"])
        with open(self.dir / "calls.jsonl", "a", encoding="utf-8") as log:
            log.write(json.dumps({"at": time.strftime("%Y-%m-%dT%H:%M:%S"), "method": method,
                                  "params": params, "reply": reply}, ensure_ascii=False) + "\n")
        return reply or {}

    def call(self, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
        reply = self.post("tools/call", {"name": tool, "arguments": arguments})
        gate_smoke.check("result" in reply, f"{tool}: {reply.get('error')}")
        return reply["result"]


def serve(run: Run, port: int) -> None:
    """Child process (.venv Python): seed the API cache, then run the real HTTP entry point."""
    from tests.test_mcp_apps import BASES, MOVES
    from vgc_mcp_core.api.cache import APICache
    from vgc_mcp_core.models.pokemon import BaseStats

    bases = {**BASES, "rillaboom": (
        BaseStats(hp=100, attack=125, defense=90, special_attack=60, special_defense=70, speed=85),
        ["Grass"],
    )}

    with APICache() as cache:  # PokeAPI's own JSON shape, under the key PokeAPIClient reads
        for name, (stats, types) in bases.items():
            cache.set("pokeapi", f"pokemon/{name}", value={
                "name": name,
                "stats": [{"base_stat": v, "stat": {"name": k.replace("_", "-")}}
                          for k, v in stats.model_dump().items()],
                "types": [{"type": {"name": t.lower()}} for t in types],
                "abilities": [{"ability": {"name": a}} for a in ABILITIES[name]],
            })
        for name, move in MOVES.items():
            cache.set("pokeapi", f"move/{name}", value={
                "name": name, "power": move.power, "accuracy": move.accuracy, "pp": move.pp,
                "priority": move.priority, "type": {"name": move.type.lower()},
                "damage_class": {"name": move.category.value}, "target": {"name": "selected-pokemon"},
            })

    def stop_when_asked() -> None:
        while not (run.scratch / "stop").exists():
            time.sleep(0.5)
        os._exit(0)

    threading.Thread(target=stop_when_asked, daemon=True).start()
    from vgc_mcp.server import main_http

    main_http(host="127.0.0.1", port=port)


def launch(run: Run) -> None:
    if run.dir.exists():
        sys.exit(f"{run.dir} exists: evidence is never overwritten, pick a new --run ID")
    py = ROOT / ".venv" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    gate_smoke.check(py.exists(), "no .venv, see AGENTS.md 'Local gate'")
    run.scratch.mkdir(parents=True)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    source = source_hash()
    state = {"base": f"http://127.0.0.1:{port}", "revision": f"verify-{run.id}-{source}",
             "source": source, "calls": 0}
    env = {k: v for k, v in os.environ.items()
           if not k.startswith("VGC_") and k.upper() not in ("NO_PROXY", "ALL_PROXY")}
    dead_proxy = "http://127.0.0.1:9"  # every outbound request fails at once: no remote reads or writes
    env.update(PYTHONPATH=str(ROOT / "src"), VGC_CACHE_DIR=str(run.scratch / "cache"),
               RENDER_GIT_COMMIT=state["revision"], HTTP_PROXY=dead_proxy, HTTPS_PROXY=dead_proxy)
    flags = subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP if os.name == "nt" else 0
    with open(run.dir / "server.log", "wb") as log:
        proc = subprocess.Popen([str(py), __file__, "_serve", "--run", run.id, "--port", str(port)],
                                cwd=ROOT, env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                creationflags=flags, start_new_session=os.name != "nt")
    try:
        deadline = time.monotonic() + BOOT_TIMEOUT_S
        while True:
            gate_smoke.check(proc.poll() is None, f"server exited early, see {run.dir / 'server.log'}")
            try:
                health = run.health(state)
                break
            except OSError:
                gate_smoke.check(time.monotonic() < deadline, f"no /health, see {run.dir / 'server.log'}")
                time.sleep(0.5)
        state["session"] = vp._open_session(state["base"] + "/mcp")
        run.state_file.write_text(json.dumps(state), encoding="utf-8")
    except BaseException:
        (run.scratch / "stop").touch()
        raise
    print(f"READY {state['base']}/mcp  {health['tools']} tools  evidence: {run.dir}")


def doctor(run: Run) -> None:
    state = run.state()
    health = run.health(state)
    gate_smoke.check(health["status"] == "healthy", f"unhealthy: {health}")
    gate_smoke.check(source_hash() == state["source"], "src/ changed since launch: clean up and launch a new run")
    for path, key in (("/mcp", "tools"), ("/mcp/full", "tools_total")):
        session = vp._open_session(state["base"] + path)
        listed = len(vp._list_tools(state["base"] + path, session))
        vp._close_session(state["base"] + path, session)
        gate_smoke.check(listed == health[key], f"{path} lists {listed} tools, /health says {health[key]}")
    log = (run.dir / "server.log").read_text(encoding="utf-8", errors="replace")
    gate_smoke.check("Traceback" not in log, f"traceback in {run.dir / 'server.log'}")
    print(f"DOCTOR OK {state['base']} revision={health['revision']} "
          f"tools={health['tools']}/{health['tools_total']} calls={state['calls']}")


def call(run: Run, tool: str, arguments: str, expect: list[str]) -> None:
    text = Path(arguments[1:]).read_text(encoding="utf-8") if arguments.startswith("@") else arguments
    result = run.call(tool, json.loads(text))
    shown = json.dumps(result.get("structuredContent") or
                       [c.get("text") for c in result.get("content", [])], indent=1, ensure_ascii=False)
    print(shown)
    everything = json.dumps(result, ensure_ascii=False)
    missing = [e for e in expect if e not in everything and e not in shown]
    gate_smoke.check(not missing, f"{tool}: not in the reply: {missing}")
    if expect:
        print(f"EXPECT OK {expect}")


def card(run: Run, width: int) -> None:
    """Open the damage card in a browser, flip Helping Hand, then recalculate at -1 Sp. Def."""
    from playwright.sync_api import sync_playwright

    arguments = {"attacker_name": "flutter-mane", "defender_name": "incineroar", "move_name": "moonblast",
                 "attacker_nature": "timid", "attacker_spread": "0/0/0/252/4/252",
                 "defender_nature": "careful", "defender_spread": "252/0/4/0/252/0",
                 "use_smogon_spreads": False}
    result = run.call("render_damage_calc", arguments)
    gate_smoke.check(not result.get("isError"), f"render_damage_calc failed: {result}")
    listed = run.post("tools/list", {})["result"]["tools"]
    uri = next(t for t in listed if t["name"] == "render_damage_calc")["_meta"]["ui"]["resourceUri"]
    html = run.post("resources/read", {"uri": uri})["result"]["contents"][0]["text"]
    gate_smoke.check(HOST_REPLY in gate_smoke.HOST_HTML, "gate_smoke.HOST_HTML changed: update HOST_REPLY")

    forwarded: list[dict[str, Any]] = []

    def call_tool(params: dict[str, Any]) -> dict[str, Any]:
        forwarded.append(params)
        return run.call(params["name"], params.get("arguments", {}))

    with sync_playwright() as p:
        browser = p.chromium.launch()
        page = browser.new_page(viewport={"width": width, "height": 844}, reduced_motion="reduce")
        errors: list[str] = []
        page.on("pageerror", lambda e: errors.append(str(e)))
        page.route("**/*", lambda route: route.abort())  # sprites fall back to monograms
        page.expose_function("callTool", call_tool)
        page.set_content(gate_smoke.HOST_HTML.replace(HOST_REPLY, HOST_FORWARD))
        page.evaluate("([html, payload]) => load(html, payload)", [html, result["structuredContent"]])
        frame = page.frame_locator("#card")
        frame.locator("#app").wait_for(state="visible", timeout=15000)
        shown = []

        def shot(name: str) -> None:
            page.wait_for_timeout(300)  # let the size-changed message resize the frame
            page.screenshot(path=str(run.dir / f"card-{width}-{name}.png"), full_page=True)
            shown.append((name, frame.locator("#range").inner_text()))

        shot("1-open")
        frame.get_by_role("button", name="Helping Hand").click()
        shot("2-helping-hand")
        frame.get_by_role("button", name="Helping Hand").click()
        frame.locator("#editor-summary").click()
        frame.get_by_role("button", name="Defender SpD stage -1", exact=True).click()
        frame.get_by_role("button", name="Recalculate", exact=True).click()
        frame.locator("#range").filter(has_not_text=shown[0][1]).wait_for(timeout=30000)
        shot("3-recalculated-minus-1-spd")
        browser.close()
    print(json.dumps({"range": shown, "recalculated_with": forwarded}, indent=1))
    gate_smoke.check(not errors, f"page errors: {errors}")
    gate_smoke.check(shown[0][1] != shown[1][1], "Helping Hand did not change the damage")
    gate_smoke.check(any(f["arguments"].get("defender_stage") == -1 for f in forwarded),
                     "Recalculate did not reach the server")
    print("CARD OK")


def cleanup(run: Run) -> None:
    if not run.scratch.exists():
        sys.exit(f"run {run.id} has nothing to clean up")
    state = json.loads(run.state_file.read_text(encoding="utf-8")) if run.state_file.exists() else None
    (run.scratch / "stop").touch()  # our server polls for this file; nothing is killed by PID or name
    deadline = time.monotonic() + 20
    while True:
        try:
            shutil.rmtree(run.scratch / "cache", ignore_errors=False)
        except FileNotFoundError:
            pass
        except OSError:  # Windows: the server still has the cache open
            gate_smoke.check(time.monotonic() < deadline, "server did not stop: scratch is still in use")
            time.sleep(0.5)
            continue
        break
    if state:
        while True:
            try:
                run.health(state)
            except OSError:
                break
            gate_smoke.check(time.monotonic() < deadline, f"{state['base']} still answers")
            time.sleep(0.5)
    shutil.rmtree(run.scratch)
    print("CLEAN. Evidence kept:", *sorted(str(p) for p in run.dir.iterdir()), sep="\n  ")


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")  # type: ignore[union-attr]
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["launch", "doctor", "call", "card", "cleanup", "_serve"])
    parser.add_argument("tool", nargs="?")
    parser.add_argument("arguments", nargs="?", default="{}")
    parser.add_argument("--run", required=True)
    parser.add_argument("--expect", action="append", default=[])
    parser.add_argument("--width", type=int, default=390)
    parser.add_argument("--port", type=int)
    args = parser.parse_args()
    run = Run(args.run)
    try:
        if args.command == "_serve":
            serve(run, args.port)
        elif args.command == "call":
            call(run, args.tool or parser.error("call needs a TOOL"), args.arguments, args.expect)
        elif args.command == "card":
            card(run, args.width)
        else:
            {"launch": launch, "doctor": doctor, "cleanup": cleanup}[args.command](run)
    except (RuntimeError, OSError) as exc:
        sys.exit(f"FAILED: {exc}")


if __name__ == "__main__":
    main()
