"""Smoke-test the live Spread Lab card and public viewer in Chromium.

Run with Python Playwright and its Chromium installed:
    python scripts/check_sharing.py --base-url http://127.0.0.1:PORT
The URL is the service root. Only that service and live Showdown sprites are used.
"""

import argparse
import base64
import json
import re
import zlib
from pathlib import Path
from urllib.parse import urlsplit

import verify_production as mcp
from playwright.sync_api import expect, sync_playwright

ROOT = Path(__file__).resolve().parents[1]
SPRITE = re.compile(
    r"https://play\.pokemonshowdown\.com/sprites/(ani|gen5|dex)/"
    r"(incineroar|rillaboom|sneasler|salamence|fluttermane)\.(gif|png)"
)


def card_payload(base):
    args = json.loads((ROOT / "docs/spread-lab-example.json").read_text("utf-8"))
    # Use explicit sets available in the offline verification harness.
    args["optimize"] = False
    args["benchmarks"] = [
        {
            "kind": "survive", "move": "moonblast", "pair_id": "lead",
            "opponent_paste": "Flutter Mane @ Life Orb\nAbility: Protosynthesis\n"
                              "SPs: 32 SpA / 32 Spe / 2 HP\nTimid Nature\n- Moonblast\n"
                              "- Shadow Ball\n- Dazzling Gleam\n- Protect",
        },
        {
            "kind": "survive", "move": "flare-blitz", "pair_id": "lead",
            "opponent_paste": "Incineroar @ Sitrus Berry\nAbility: Intimidate\n"
                              "SPs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Flare Blitz\n"
                              "- Fake Out\n- Parting Shot\n- Darkest Lariat",
        },
        {"kind": "outspeed", "opponent_paste": args["benchmarks"][2]["opponent_paste"]},
    ]
    # Six benchmarks exercise Discord's compact format when full sets are included.
    first, second, _ = args["benchmarks"]
    field = {"weather": "sun", "terrain": "grassy", "reflect_up": True, "light_screen_up": True}
    args["benchmarks"].extend([
        {**second, "pair_id": None, "conditions": field},
        {**first, "pair_id": None, "conditions": {**field, "special_attack_stage": 1}},
        {**first, "pair_id": None, "conditions": {**field, "special_attack_stage": 2}},
    ])
    url = base + "/mcp"
    session = mcp._open_session(url)
    try:
        name = "render_spread_lab"
        tool = next(t for t in mcp._list_tools(url, session) if t["name"] == name)
        uri = tool["_meta"]["ui"]["resourceUri"]
        resource, _ = mcp._post_mcp(url, {
            "jsonrpc": "2.0", "id": 3, "method": "resources/read", "params": {"uri": uri},
        }, session_id=session)
        reply = mcp._call_tool(url, session, 4, name, args)
        mcp._tool_payload(reply)
        return resource["result"]["contents"][0]["text"], reply["result"]
    finally:
        mcp._close_session(url, session)


def check_size(frame):
    width, content = frame.evaluate("() => [innerWidth,document.documentElement.scrollWidth]")
    assert content <= width, f"Horizontal overflow at {width}px: {content}px"


def check_images(images, names, extension):
    expect(images).to_have_count(len(names))
    for image, species in zip(images.all(), names):
        expect(image).to_be_visible()
        expect(image).to_have_attribute("src", re.compile(rf"/{species}\.{extension}$"))
        expect(image).to_have_js_property("complete", True, timeout=15000)
        assert image.evaluate("i=>i.naturalWidth>0"), f"Broken sprite for {species}"


def copy_preview(frame, button):
    frame.locator(f"#{button}-contents summary").click()
    preview = frame.locator(f"#{button}-value")
    expect(preview).to_be_visible()
    check_size(frame)
    frame.evaluate("window.copied=null")
    frame.locator("#" + button).click()
    copied = frame.evaluate("window.copied")
    assert copied and preview.text_content() == copied, f"{button} copy differs from preview"
    frame.locator(f"#{button}-contents summary").click()
    return copied


def check_card(page, base):
    html, result = card_payload(base)
    # Emulate the host's MCP Apps handshake. Never write to the operator's clipboard.
    page.set_content("""
        <body style="margin:0"><iframe style="width:100%;height:2200px;border:none"></iframe>
        <script>
        window.onmessage=({data:m,source:w})=>{
          if(m.id) w.postMessage({jsonrpc:'2.0',id:m.id,result:{}},'*');
          if(m.method==='ui/notifications/initialized')
            w.postMessage({jsonrpc:'2.0',method:'ui/notifications/tool-result',
                           params:window.payload},'*');
        }
        </script>""")
    page.evaluate("""([html,payload])=>{
        window.payload=payload;
        document.querySelector("iframe").srcdoc=html
    }""", [html, result])
    frame = page.frames[1]
    frame.locator("#share-panel > summary").click()
    check_images(frame.locator("#subject img, #matrix img"),
                 ["incineroar", "fluttermane", "incineroar", "rillaboom",
                  "incineroar", "fluttermane", "fluttermane"], "gif")
    frame.evaluate("""Object.defineProperty(navigator,'clipboard',{
        value:{writeText:async text=>{window.copied=text}}
    })""")
    expect(frame.locator("#hide-opponents")).to_be_checked()
    choices = frame.locator("#share-checks input")
    expect(choices).to_have_count(5)
    preview = frame.locator("#share-preview")
    frame.locator("#hide-opponents").uncheck()
    expect(preview).to_contain_text("Life Orb")
    assert len(preview.text_content()) > 1950, "Test fixture no longer triggers compact mode"
    compact = copy_preview(frame, "result")
    assert "Flutter Mane" in compact and "Life Orb" not in compact and len(compact) <= 2000
    copy_preview(frame, "link")
    frame.locator("#hide-opponents").check()
    for choice in choices.all()[1:]:
        choice.uncheck()
    expect(preview).to_contain_text("Flutter Mane")
    discord = copy_preview(frame, "result")
    assert preview.inner_text() in discord and len(discord) <= 2000
    link = copy_preview(frame, "link")
    assert link.startswith(mcp.DEFAULT_URL + "/share#1.") and len(link) <= 1950
    token = urlsplit(link).fragment[2:]
    raw = zlib.decompress(base64.urlsafe_b64decode(token + "===")).decode()
    data = json.loads(raw)
    assert data["opponents_hidden"] and len(data["checks"]) == 1
    assert data["checks"][0]["opponent_ids"] == ["fluttermane", "incineroar"]
    for private in ("Rillaboom", "Miracle Seed", "Life Orb", "Sitrus Berry", "public_details"):
        assert private.lower() not in (raw + discord).lower(), f"Leaked {private}"
    choices.first.uncheck()
    for button in ("#link", "#result"):
        expect(frame.locator(button)).to_be_disabled()
        expect(frame.locator(button + "-value")).to_be_empty()
    return "/share#1." + token


def old_link(bad_ids=False):
    # Early v1 links only carried the paste and the check title, without sprite IDs.
    example = json.loads((ROOT / "src/vgc_mcp/example.json").read_text("utf-8"))
    speed = next(c for c in example["checks"] if c["title"] == "Outspeed Rillaboom")
    data = {k: example[k] for k in ("paste", "stats", "format")}
    data["checks"] = [{k: speed[k] for k in ("title", "result", "passed", "details")}]
    if bad_ids:
        data["subject_id"] = "https://example.invalid/photo.gif"
        data["checks"][0]["opponent_ids"] = ["unknown-species"]
    token = base64.urlsafe_b64encode(zlib.compress(json.dumps(data).encode())).decode()
    return "/share#1." + token.rstrip("=")


def check_viewer(page, url, names, extension):
    # A fresh document for each case ensures we never assert on the preceding fragment.
    page.goto("about:blank")
    page.goto(url)
    expect(page.locator("#viewer")).to_be_visible()
    expect(page.locator("#subject")).to_contain_text("Incineroar")
    rows = page.locator("#checks summary")
    expect(rows.first).to_be_visible()
    if extension:
        check_images(page.locator("#hero .sprite img, #checks .sprite img"), names, extension)
    else:
        expect(page.locator(".sprite .ball:visible")).to_have_count(len(names))
        expect(page.locator(".sprite img:visible")).to_have_count(0)
    check_size(page)
    for row in rows.all():
        row.click()
        check_size(page)


def run(browser, base):
    page = browser.new_page(viewport={"width": 390, "height": 844}, service_workers="block")
    blocked = False
    errors, sprites = [], []
    page.on("pageerror", lambda exc: errors.append(str(exc)))

    def route_request(route):
        request = route.request
        if request.url in (base + "/example", base + "/share", base + "/favicon.ico"):
            return route.continue_()
        if SPRITE.fullmatch(request.url) and request.resource_type == "image":
            sprites.append(request.url)
            if request.headers.get("referer"):
                errors.append("Viewer sent a referrer to Showdown")
            if not blocked:
                return route.continue_()
        else:
            errors.append(f"Unexpected request to {urlsplit(request.url).hostname}")
        route.abort()

    page.route("**/*", route_request)
    filtered = check_card(page, base)
    check_viewer(page, base + filtered, ["incineroar", "fluttermane", "incineroar"], "gif")
    expect(page.locator("#checks summary")).to_have_count(1)
    assert "Rillaboom" not in page.locator("#viewer").text_content()
    assert not errors, errors
    print("PASS 390px author, filtered browser link and Discord text")
    sample = ["incineroar", "sneasler", "rillaboom", "rillaboom", "salamence"]
    check_viewer(page, base + "/example", sample, "gif")
    page.locator("#motion").click()
    check_images(page.locator("#hero .sprite img, #checks .sprite img"), sample, "png")
    assert not errors, errors
    print("PASS public example with live GIFs and still-image control")
    page.set_viewport_size({"width": 320, "height": 664})
    page.emulate_media(reduced_motion="reduce", color_scheme="dark")
    sprites.clear()
    pair = ["incineroar", "rillaboom"]
    check_viewer(page, base + old_link(), pair, "png")
    check_viewer(page, base + old_link(bad_ids=True), pair, "png")
    assert sprites and all(url.endswith(".png") for url in sprites)
    assert not errors, errors
    print("PASS 320px legacy link, reduced motion, safe sprite URLs and no referrer")
    blocked = True
    page.emulate_media(reduced_motion="no-preference")
    sprites.clear()
    check_viewer(page, base + "/example", sample, None)
    assert sprites and not errors, errors
    print("PASS blocked sprites still show fallback icons and usable detail rows")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", required=True, help="Service origin without /mcp")
    args = parser.parse_args()
    with sync_playwright() as playwright:
        with playwright.chromium.launch() as browser:
            run(browser, args.base_url.rstrip("/"))
