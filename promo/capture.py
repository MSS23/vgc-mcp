"""Capture a real MCP calculation and card recalculation for the launch film.

Launch verify.py first, then run: .venv/Scripts/python promo/capture.py RUN_ID
"""

import importlib.util
import json
import sys
from pathlib import Path

from playwright.sync_api import sync_playwright

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "promo" / "assets"
OUT.mkdir(parents=True, exist_ok=True)
spec = importlib.util.spec_from_file_location("verify", ROOT / ".cursor/skills/verify-vgc-mcp/verify.py")
verify = importlib.util.module_from_spec(spec)
spec.loader.exec_module(verify)
run = verify.Run(sys.argv[1])
run.call("set_session_regulation", {"regulation": "Reg M-D"})
optimizer_args = dict(
    pokemon_name="rillaboom", survive_pokemon="incineroar", survive_move="flare-blitz",
    survive_pokemon_nature="adamant", survive_pokemon_evs="0/32/0/0/2/32",
    survive_pokemon_item="none", survive_pokemon_ability="blaze", ability="overgrow", item="none",
)
optimizer = run.call("design_spread_with_benchmarks", optimizer_args)["structuredContent"]
assert optimizer["nature"] == "impish" and optimizer["minimum_investment"]["total"] == 44
args = dict(
    attacker_name="incineroar", defender_name="rillaboom", move_name="flare-blitz",
    attacker_nature="adamant", attacker_spread="0/32/0/0/2/32 SP",
    attacker_item="none", attacker_ability="blaze", defender_nature="careful",
    defender_spread="32/0/0/0/32/2 SP", defender_item="none", defender_ability="overgrow",
    use_smogon_spreads=False,
)
before = run.call("render_damage_calc", args)["structuredContent"]
assert before["variants"][0]["rolls"] == [224, 228, 230, 234, 236, 240, 240, 242, 246, 248, 252, 254, 258, 260, 264, 266]
resources = run.post("resources/list", {})["result"]["resources"]
uri = next(r["uri"] for r in resources if "damage-calc/" in r["uri"])
html = run.post("resources/read", {"uri": uri})["result"]["contents"][0]["text"]
forwarded = []


def call_tool(params):
    result = run.call(params["name"], params.get("arguments", {}))
    forwarded.append({"request": params, "response": result})
    return result


with sync_playwright() as p:
    browser = p.chromium.launch()
    context = browser.new_context(viewport={"width": 860, "height": 1000}, device_scale_factor=1,
                                  record_video_dir=str(OUT / "raw"), record_video_size={"width": 860, "height": 1000})
    page = context.new_page()
    def sprite_route(route):
        name = route.request.url.rsplit("/", 1)[-1]
        cached = OUT / "sprites" / name
        if route.request.url.startswith("https://play.pokemonshowdown.com/sprites/ani/") and cached.exists():
            route.fulfill(path=str(cached), content_type="image/gif")
        else:
            route.abort()

    page.route("**/*", sprite_route)
    page.expose_function("callTool", call_tool)
    page.set_content(verify.gate_smoke.HOST_HTML.replace(verify.HOST_REPLY, verify.HOST_FORWARD))
    page.evaluate("([html, payload]) => load(html, payload)", [html, before])
    frame = page.frame_locator("#card")
    frame.locator("#app").wait_for(state="visible")
    page.wait_for_timeout(1800)
    page.screenshot(path=str(OUT / "before.png"))
    frame.locator("#editor-summary").click()
    frame.locator("#ed-defender-nature").select_option(label="Impish (+Def −SpA)")
    for i, value in enumerate([32, 0, 32, 0, 2, 0]):
        frame.locator(f"#ed-defender-s{i}").fill(str(value))
    frame.locator("#ed-recalc").scroll_into_view_if_needed()
    page.wait_for_timeout(500)
    frame.locator("#ed-recalc").click()
    frame.locator("#range").filter(has_text="76.3").wait_for(timeout=30000)
    frame.locator("#editor-summary").click()
    page.evaluate("window.scrollTo(0,0)")
    page.wait_for_timeout(900)
    page.screenshot(path=str(OUT / "after.png"))
    page.wait_for_timeout(1200)
    video = page.video
    context.close()
    video.save_as(str(OUT / "recalculation.webm"))
    browser.close()

after = forwarded[-1]["response"]["structuredContent"]
assert after["variants"][0]["rolls"] == [158, 162, 162, 164, 168, 168, 170, 170, 174, 176, 176, 180, 182, 182, 186, 188]
assert after["variants"][0]["ohko_chance"] == 0
OUT.joinpath("proof.json").write_text(json.dumps({
    "optimizer_request": optimizer_args, "optimizer": optimizer,
    "before_request": args, "before": before, "after": after,
    "browser_calls": forwarded,
}, indent=2), encoding="utf-8")
verify.doctor(run)
print("Captured real MCP requests, card screenshots and browser recalculation.")
