"""MCP Apps v5: language switch round trip and real dropdown pickers.

Bug 1: en -> es -> en left the card stuck in Spanish (the en tools/call was
dropped while the es call was in flight, then the late es response overwrote
the card). Bug 2: move / item / ability pickers looked like plain text inputs,
and a slow Smogon emptied the ability list.
"""

import asyncio
import json
import os
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from unittest.mock import AsyncMock

import pytest

from tests.test_mcp_apps_v3 import CHAMPS, base_variant
from tests.test_mcp_apps_v4 import render_tool
from vgc_mcp.tools import render_tools as rt
from vgc_mcp.ui import load_card_html
from vgc_mcp.ui.i18n import LANGS, strings
from vgc_mcp_core.calc.mega_evolution import is_mega_stone
from vgc_mcp_core.data.abilities import species_abilities
from vgc_mcp_core.rules.regulation_loader import get_regulation_config

UI_DIR = Path(__file__).resolve().parents[1] / "src" / "vgc_mcp" / "ui"
CARD_INPUTS = {**CHAMPS, "canonical_inputs": True}  # what the card replays on Recalculate


@pytest.fixture
def tool(team_manager):
    from tests.test_mcp_apps_v4 import make_api

    return render_tool(make_api(), team_manager)


@pytest.fixture
def mc_session():
    get_regulation_config().set_session_regulation("reg_mc_champs")


# ------------------------------------------------------------- Bug 1: language round trip
async def test_lang_round_trip_en_es_en(tool, mc_session):
    en1 = (await tool.fn(**CARD_INPUTS, lang="en")).structuredContent
    es = (await tool.fn(**CARD_INPUTS, lang="es")).structuredContent
    en2 = (await tool.fn(**CARD_INPUTS, lang="en")).structuredContent
    assert es["lang"] == "es" and en1["lang"] == en2["lang"] == "en"
    assert es["move"]["display"] == "Terremoto"
    # explicit "en" is honoured: names, verdicts and pickers are English again
    assert en2["move"]["display"] == en1["move"]["display"] == "Earthquake"
    assert en2["attacker"]["display"] == en1["attacker"]["display"]
    assert [v["headline"] for v in en2["variants"]] == [v["headline"] for v in en1["variants"]]
    assert not any(v.get("headline_local") for v in en2["variants"])
    assert en2["pickers"] == en1["pickers"] and en2["pickers"] != es["pickers"]


async def test_explicit_en_beats_localized_names(tool, mc_session):
    """'lang omitted' detects from names; an explicit 'en' always wins."""
    args = {**CHAMPS, "move_name": "Terremoto"}
    assert (await tool.fn(**args)).structuredContent["lang"] == "es"
    assert (await tool.fn(**args, lang="en")).structuredContent["lang"] == "en"


def _i18n_keys(html: str) -> set[str]:
    keys = set(re.findall(r'data-i18n(?:-aria)?="([a-z0-9_]+)"', html))
    keys |= set(re.findall(r'\bt\("([a-z0-9_]+)"', html))
    return keys


@pytest.mark.parametrize("card", ["damage-calc", "team-card", "speed-tiers"])
def test_every_label_key_exists_in_all_languages(card):
    html = load_card_html(card)
    table = strings()
    assert list(table) == list(LANGS)
    missing = {lang: sorted(k for k in _i18n_keys(html) if k not in table[lang]) for lang in LANGS}
    assert not any(missing.values()), missing


def test_static_labels_are_data_driven():
    raw = (UI_DIR / "damage-calc.html").read_text(encoding="utf-8")
    body = raw[raw.index("<body>"):raw.index("<script>")]
    # every visible static label/button/summary/option carries a key, so setLang restores it
    for tag in re.findall(r"<(?:summary|button|label|option|p class=\"label\")[^>]*>[^<]+<", body):
        assert "data-i18n" in tag, tag
    assert 'data-i18n="customize">Customize matchup</summary>' in body
    assert 'data-i18n-aria="rolls_group"' in body
    assert strings()["en"]["customize"] == "Customize matchup"


def test_language_switch_is_synchronous_and_token_guarded():
    html = load_card_html("damage-calc")
    handler = html[html.index('A.langSelect("lang"'):]
    handler = handler[:handler.index("}));")]
    # labels first (client-side, every one), then the explicit-lang tools/call
    assert handler.index("applyLanguage(code)") < handler.index("recalc({ lang: code })")
    apply = html[html.index("function applyLanguage"):html.index("function langNote")]
    assert "A.setLang(code)" in apply and "render()" in apply and "fillEditor(S.data, form)" in apply
    recalc = html[html.index("function recalc(opts)"):html.index('$("ed-recalc").addEventListener')]
    assert "var token = ++S.seq" in recalc
    assert recalc.count("if (token !== S.seq) return") == 2  # stale success and stale failure both ignored
    assert "opts.lang && S.busy && S.inflight" in recalc  # a language switch never waits behind a slow call
    assert "langNote()" in recalc  # failure keeps the new labels and says names update later
    assert "S.userLang && S.data" in html  # a replayed result can't flip the language back


# ------------------------------------------------------------- Bug 2: data behind the dropdowns
@pytest.mark.parametrize("name, expected", [
    ("Incineroar", ["blaze", "intimidate"]),
    ("Garchomp", ["sand-veil", "rough-skin"]),
    ("Kingambit", ["defiant", "supreme-overlord", "pressure"]),
    ("Milotic", ["marvel-scale", "competitive", "cute-charm"]),
    ("Urshifu-Rapid-Strike", ["unseen-fist"]),
    ("Mega Garchomp", ["sand-force"]),
    ("Mimikyu", ["disguise"]),
])
def test_offline_species_abilities(name, expected):
    assert species_abilities(name) == expected


def test_every_regulation_species_has_abilities_offline():
    raw = json.loads((Path(rt.__file__).resolve().parents[2] / "vgc_mcp_core/data/regulations.json").read_text(encoding="utf-8"))
    regs = raw.get("regulations", raw)
    names = {n for r in regs.values() if isinstance(r, dict) for n in r.get("legal_pokemon") or []}
    assert len(names) >= 232
    assert [n for n in names if not species_abilities(n)] == []


def test_item_list_covers_held_items_and_legal_mega_stones():
    cfg = get_regulation_config()
    for reg in ("reg_ma_champs", "reg_mb_champs", "reg_mc_champs"):
        values = {v for v, _ in rt.all_item_options(reg, True, "en")}
        legal = cfg.get_legal_mega_stones(reg)
        assert legal and len([v for v in values if is_mega_stone(v)]) == len(legal)  # every legal stone, nothing else
    mainline = {v for v, _ in rt.all_item_options("reg_i", False, "en")}
    for item in ("Choice Scarf", "Choice Specs", "Choice Band", "Focus Sash", "Covert Cloak", "Clear Amulet",
                 "Booster Energy", "Loaded Dice", "Safety Goggles", "Throat Spray", "Sitrus Berry", "Lum Berry",
                 "Mirror Herb", "Life Orb", "Assault Vest", "Mystic Water", "Kee Berry", "Maranga Berry",
                 "Griseous Core", "Adamant Crystal", "Lustrous Globe"):
        assert item in mainline, item
    assert not any(is_mega_stone(v) for v in mainline)


async def test_abilities_survive_a_stalled_smogon_and_pokeapi(team_manager, mc_session, monkeypatch):
    from tests.test_mcp_apps_v4 import make_api

    monkeypatch.setattr(rt, "OPTIONS_DEADLINE_S", 0.05)
    api = make_api()
    api.get_pokemon_abilities = AsyncMock(side_effect=RuntimeError("PokeAPI down"))
    smogon = AsyncMock()

    async def stall(*a, **k):
        await asyncio.sleep(60)

    smogon.get_pokemon_usage = AsyncMock(side_effect=stall)
    smogon.get_usage_stats = AsyncMock(return_value={"data": {}})
    tool = render_tool(api, team_manager, smogon)
    data = (await asyncio.wait_for(tool.fn(**CHAMPS), 5)).structuredContent
    abil = {side: [o["value"] for g in data["pickers"][f"{side}_ability"] for o in g["options"]]
            for side in ("attacker", "defender")}
    # no usage data, so slot order (1, 2, hidden) from the offline table
    assert abil == {"attacker": ["Sand Veil", "Rough Skin"], "defender": ["Blaze", "Intimidate"]}
    assert data["pickers"]["attacker_ability_known"] and data["pickers"]["defender_ability_known"]
    assert len(data["pickers"]["items_all"]) > 250  # the full list never waits on the network
    assert len([o for g in data["pickers"]["move"] for o in g["options"]]) > 1  # learnset survives Smogon


def test_pickers_are_unmistakable_dropdowns():
    html = load_card_html("damage-calc")
    assert 'A.el("button", "cb-btn")' in html and 'A.t("show_options")' in html  # chevron button
    assert re.search(r"\.cb-btn \{[^}]*width: 44px", html) and ".cb-btn::before" in html  # CSS chevron, no assets
    assert 'if (!open) show(""); });' in html  # focus / click open the full list, no typing needed
    assert 'A.t("n_options", { n: total })' in html  # "N options" hint
    assert 'A.t(total ? "no_match" : "no_options")' in html  # empty state
    assert "function selectField" in html and 'selectField(pre + "ability"' in html  # native <select> for abilities
    assert 'pickerField(pre + "item"' in html and 'A.combobox({ id: "ed-move"' in html
    assert "<link" not in html and "<script src" not in html  # zero external libs


# ------------------------------------------------------------- headless Chrome smoke test
def _chrome() -> str | None:
    for name in ("chrome", "google-chrome", "google-chrome-stable", "chromium", "chromium-browser", "msedge"):
        if shutil.which(name):
            return shutil.which(name)
    for p in (r"C:\Program Files\Google\Chrome\Application\chrome.exe",
              r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
              "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome"):
        if os.path.exists(p):
            return p
    return None


HARNESS = """<!doctype html><html><head><meta charset="utf-8"></head><body>
<pre id="out">pending</pre>
<iframe id="f" style="width:%(width)dpx;height:3000px;border:0"></iframe>
<script>
/* one payload per language x attacker item, so an edited item gets its own numbers */
var CARD = %(card)s, DATA = %(data)s, EN = %(labels)s, SPANISH = %(spanish)s, SCENARIO = %(scenario)s;
var f = document.getElementById("f"), calls = [], out = {scenario: SCENARIO}, sawEs = false;
function send(m) { f.contentWindow.postMessage(m, "*"); }
function sleep(ms) { return new Promise(function (r) { setTimeout(r, ms); }); }
window.addEventListener("message", function (ev) {
  var m = ev.data;
  if (!m || m.jsonrpc !== "2.0" || m.id === undefined || !m.method) return;
  if (m.method === "ui/initialize") {
    send({jsonrpc: "2.0", id: m.id, result: {hostCapabilities: {serverTools: {}}, hostContext: {}}});
    setTimeout(function () { send({jsonrpc: "2.0", method: "ui/notifications/tool-result", params: {structuredContent: DATA["en|cs|none"]}}); }, 20);
    setTimeout(run, 200);
  } else if (m.method === "tools/call") {
    var a = m.params.arguments; calls.push(a);
    if (a.lang === "es") sawEs = true;
    /* a host error for the switch back to English (earlier English recalcs succeed) */
    if (["en_fails", "edited_item_fails", "ko_goal_fails"].indexOf(SCENARIO) >= 0 && a.lang === "en" && sawEs) {
      setTimeout(function () { send({jsonrpc: "2.0", id: m.id, error: {code: -32000, message: "boom"}}); }, 30);
      return;
    }
    /* es answers slowly where a later switch must land while it is in flight */
    var slow = a.lang === "es" && (SCENARIO === "slow_es" || SCENARIO === "invalid_edit");
    setTimeout(function () { send({jsonrpc: "2.0", id: m.id, result: {structuredContent: DATA[a.lang + "|" + (a.attacker_item === "Life Orb" ? "lo" : "cs") + "|" + (a.solve_ko || "none")]}}); }, slow ? 600 : 50);
  } else send({jsonrpc: "2.0", id: m.id, result: {}});
});
function pick(lang) { var sel = f.contentDocument.getElementById("lang"); sel.value = lang; sel.dispatchEvent(new Event("change")); }
function shown(id) { var n = f.contentDocument.getElementById(id); return n.classList.contains("hidden") ? "" : n.textContent; }
/* Every string a user or screen reader meets: text, option labels, aria-labels, placeholders. */
/* whole words only: "neutra" must not match inside "Neutral" */
function letter(c) { return !!c && c.toLowerCase() !== c.toUpperCase(); }
function hasWord(x, w) {
  for (var i = x.indexOf(w); i >= 0; i = x.indexOf(w, i + 1)) {
    if (!letter(x.charAt(i - 1)) && !letter(x.charAt(i + w.length))) return true;
  }
  return false;
}
function spanishLeft(d, seen) {
  d.querySelectorAll("body *").forEach(function (n) {
    if (n.closest(".hidden") || n.tagName === "SCRIPT" || n.tagName === "STYLE") return;
    var strs = [n.getAttribute("aria-label"), n.getAttribute("placeholder"), n.getAttribute("label"), n.getAttribute("title")];
    n.childNodes.forEach(function (c) { if (c.nodeType === 3) strs.push(c.nodeValue); });
    if (n.tagName === "OPTION") strs.push(n.textContent);
    strs.forEach(function (x) {
      if (!x) return;
      SPANISH.forEach(function (w) { if (hasWord(x, w) && seen.indexOf(w) < 0) seen.push(w); });
    });
  });
  return seen;
}
async function run() {
  try {
    var d = f.contentDocument;
    if (SCENARIO === "slow_es") {
      pick("es");
      out.summary_es = d.getElementById("editor-summary").textContent;
      await sleep(100);
      pick("en");
      out.summary_en_now = d.getElementById("editor-summary").textContent;
      await sleep(1200);  /* the slow es response arrives after en */
    } else if (SCENARIO === "invalid_edit") {
      pick("es");
      await sleep(100);  /* es still in flight */
      d.getElementById("editor").open = true;
      var hp = d.getElementById("ed-defender-s0"); hp.value = "33"; hp.dispatchEvent(new Event("input"));
      pick("en");
      await sleep(1200);
      out.hp = d.getElementById("ed-defender-s0").value;
      out.recalc_disabled = d.getElementById("ed-recalc").disabled;
      out.busy = d.getElementById("app").getAttribute("aria-busy");
      out.note = shown("lang-note");
    } else if (SCENARIO === "ko_goal_fails") {  /* Codex repro: KO 100 percent in en, KO 15/16 in es, en fails */
      d.querySelectorAll("#ko-pills button")[0].click();
      await sleep(300);
      out.ko_en = d.getElementById("ko-out").textContent;
      pick("es");
      await sleep(300);
      d.querySelectorAll("#ko-pills button")[1].click();
      await sleep(300);
      out.ko_es = d.getElementById("ko-out").textContent;
      pick("en");
      await sleep(400);
      out.ko = d.getElementById("ko-out").textContent;
      out.pressed = Array.prototype.map.call(d.querySelectorAll("#ko-pills button"), function (b) { return b.getAttribute("aria-pressed"); });
      out.note = shown("lang-note");
      out.ko_sent = calls.map(function (c) { return c.lang + ":" + (c.solve_ko || "none"); });
    } else if (SCENARIO === "edited_item_fails") {  /* Codex repro: Scarf -> Life Orb, es ok, en fails */
      d.getElementById("editor").open = true;
      var cb = d.getElementById("ed-attacker-item").parentNode.querySelector(".cb-btn");
      cb.dispatchEvent(new MouseEvent("mousedown", {bubbles: true})); cb.click();
      Array.prototype.filter.call(d.querySelectorAll('#ed-attacker-item-lb [role="option"]'), function (o) { return o.textContent === "Life Orb"; })[0].click();
      pick("es");
      await sleep(400);
      out.range_es = d.getElementById("range").textContent;
      pick("en");
      await sleep(400);
      out.range = d.getElementById("range").textContent;
      out.item = d.getElementById("ed-attacker-item").value;
      out.note = shown("lang-note");
      out.items_sent = calls.map(function (c) { return c.attacker_item; });
    } else {  /* en_ok / en_fails: es finishes (sync pill now Spanish), then en */
      pick("es");
      await sleep(400);
      out.sync_es = d.getElementById("sync-badge").textContent;
      pick("en");
      await sleep(400);
      out.note = shown("lang-note");
    }
    out.langs = calls.map(function (c) { return c.lang; });
    if (SCENARIO === "edited_item_fails" || SCENARIO === "ko_goal_fails") {
      out.wrong = [];
      d.querySelectorAll("[data-i18n]").forEach(function (n) {
        if (n.textContent !== EN[n.getAttribute("data-i18n")]) out.wrong.push(n.getAttribute("data-i18n") + "=" + n.textContent);
      });
      throw "done";
    }
    out.wrong = [];
    d.querySelectorAll("[data-i18n]").forEach(function (n) {
      if (n.textContent !== EN[n.getAttribute("data-i18n")]) out.wrong.push(n.getAttribute("data-i18n") + "=" + n.textContent);
    });
    d.querySelectorAll("[data-i18n-aria]").forEach(function (n) {
      if (n.getAttribute("aria-label") !== EN[n.getAttribute("data-i18n-aria")]) out.wrong.push(n.getAttribute("data-i18n-aria"));
    });
    out.html_lang = d.documentElement.getAttribute("lang");
    out.move_name = d.querySelector("#move").textContent;
    out.sync = d.getElementById("sync-badge").textContent;
    d.getElementById("editor").open = true;
    await sleep(50);
    /* open every picker so its options are in the DOM for the scan */
    var seen = [], firsts = [];
    d.querySelectorAll(".cb").forEach(function (cb) {
      var b = cb.querySelector(".cb-btn"), input = cb.querySelector("input");
      b.dispatchEvent(new MouseEvent("mousedown", {bubbles: true})); b.click();
      var opts = cb.querySelectorAll('[role="option"]');
      if (input.id.indexOf("-item") > 0) firsts.push(opts.length ? opts[0].textContent : "");
      spanishLeft(d, seen);
      input.dispatchEvent(new KeyboardEvent("keydown", {key: "Escape", bubbles: true}));
    });
    out.item_first = firsts;
    out.spanish = spanishLeft(d, seen);
    if (SCENARIO !== "slow_es") throw "done";
    out.chevrons = d.querySelectorAll(".cb-btn").length;
    out.ability_options = ["attacker", "defender"].map(function (s) { return d.getElementById("ed-" + s + "-ability").options.length; });
    var btn = d.querySelector("#ed-attacker-item").parentNode.querySelector(".cb-btn");
    btn.dispatchEvent(new MouseEvent("mousedown", {bubbles: true})); btn.click();
    var list = d.getElementById("ed-attacker-item-lb");
    out.item_open = !list.classList.contains("hidden");
    out.item_options = list.querySelectorAll('[role="option"]').length;
    var pickOpt = Array.prototype.filter.call(list.querySelectorAll('[role="option"]'), function (o) { return o.textContent === "Life Orb"; })[0];
    if (pickOpt) pickOpt.click();
    var ab = d.getElementById("ed-defender-ability"); ab.value = "Blaze";
    var heights = [];
    d.querySelectorAll(".cb-input, .cb-btn, #ed-attacker-ability, #ed-defender-ability, #lang").forEach(function (n) { heights.push(n.getBoundingClientRect().height); });
    out.min_height = Math.min.apply(null, heights);
    out.overflow = d.documentElement.scrollWidth - d.documentElement.clientWidth;
    d.getElementById("ed-recalc").click();
    await sleep(300);
    var last = calls[calls.length - 1];
    out.recalc_item = last.attacker_item; out.recalc_ability = last.defender_ability; out.recalc_lang = last.lang;
  } catch (e) { if (e !== "done") out.error = String(e && e.stack || e); }
  document.getElementById("out").textContent = JSON.stringify(out);
}
f.srcdoc = CARD;
</script></body></html>"""


def _js(value: object) -> str:
    """JSON safe inside an inline <script> (the card itself contains "</script>")."""
    return json.dumps(value).replace("</", "<\\/")


def _no_sprites(data: dict) -> dict:
    """Offline: no Showdown sprite fetches, the card falls back to monograms."""
    data = json.loads(json.dumps(data))
    for side in ("attacker", "defender"):
        data[side]["sprite_urls"] = []
        data[side]["sprite_url"] = None
    return data


def _spanish_only(es: dict, en: dict) -> list[str]:
    """Strings that exist only in Spanish: card labels plus names in the es payload."""
    labels = strings()
    words = {v for k, v in labels["es"].items() if v != labels["en"].get(k)}
    for kind in ("move", "attacker_item", "defender_item", "attacker_ability", "defender_ability"):
        words |= {o["label"] for g in es["pickers"].get(kind) or [] for o in g["options"] if o["label"] != o["value"]}
    words |= {o["label"] for o in es["pickers"]["items_all"] if o["label"] != o["value"]}
    words |= {es[side]["display"] for side in ("attacker", "defender")} | {es["move"]["display"]}
    english = {w.lower() for w in labels["en"].values()} | {en[s]["display"].lower() for s in ("attacker", "defender")}
    selector = {labels[code]["lang_name"] for code in labels}  # each language named in its own language
    # placeholders, and short words ("PS") that also occur in English, are left out
    return sorted(w for w in words - selector if w.lower() not in english and len(w) >= 5 and "{" not in w)


KO_GOALS = ("none", "ohko_100", "ohko_93.75")


# single-target Earthquake: OHKO 100% needs 27 Atk SP, OHKO 15/16 only 24 (Codex's numbers)
KO_INPUTS = {**CARD_INPUTS, "is_spread": False}


async def _payloads(tool, base: dict = CARD_INPUTS) -> dict:
    """What the fake host answers: one payload per language x attacker item x KO goal."""
    out = {}
    for lang in ("en", "es"):
        for key, item in (("cs", "choice-scarf"), ("lo", "Life Orb")):
            for goal in KO_GOALS:
                args = {**base, "attacker_item": item, **({"solve_ko": goal} if goal != "none" else {})}
                out[f"{lang}|{key}|{goal}"] = _no_sprites((await tool.fn(**args, lang=lang)).structuredContent)
    return out


async def _run_harness(tool, scenario: str, width: int = 320) -> dict:
    chrome = _chrome()
    if not chrome:
        pytest.skip("no headless Chrome/Edge on this machine")
    data = await _payloads(tool, KO_INPUTS if scenario == "ko_goal_fails" else CARD_INPUTS)
    en, es = data["en|cs|none"], data["es|cs|none"]
    page = HARNESS % {
        "width": width, "card": _js(load_card_html("damage-calc")), "data": _js(data),
        "labels": _js(strings()["en"]), "spanish": _js(_spanish_only(es, en)), "scenario": _js(scenario),
    }
    with tempfile.TemporaryDirectory() as tmp:
        path = Path(tmp) / "harness.html"
        path.write_text(page, encoding="utf-8")
        try:
            proc = subprocess.run(
                [chrome, "--headless=new", "--disable-gpu", "--no-sandbox", "--no-first-run", "--disable-extensions",
                 f"--user-data-dir={Path(tmp) / 'profile'}", "--virtual-time-budget=15000", "--dump-dom", path.as_uri()],
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
            )
        except (OSError, subprocess.TimeoutExpired) as e:
            pytest.skip(f"headless browser unusable here: {e}")
    m = re.search(r'<pre id="out">(.*?)</pre>', proc.stdout, re.S)
    if not m or m.group(1) == "pending":
        pytest.skip("headless browser produced no result (sandbox / display restrictions)")
    out = json.loads(m.group(1).replace("&amp;", "&").replace("&lt;", "<").replace("&gt;", ">").replace("&quot;", '"'))
    assert "error" not in out, out.get("error")
    return out


def _all_english(out: dict) -> None:
    assert out["wrong"] == []  # every keyed label is English
    assert out["spanish"] == []  # and no Spanish string is left anywhere: text, options, aria-labels
    assert out["html_lang"] == "en"
    assert "Earthquake" in out["move_name"] and "Terremoto" not in out["move_name"]
    assert out["item_first"] == ["None", "None"]  # both item pickers


@pytest.mark.parametrize("width", [320, 1024])
async def test_headless_language_round_trip_and_dropdowns(tool, mc_session, width):
    out = await _run_harness(tool, "slow_es", width)
    labels = strings()
    assert out["summary_es"] == labels["es"]["customize"]
    assert out["summary_en_now"] == "Customize matchup"  # synchronous, before any server answer
    assert out["langs"][:2] == ["es", "en"]  # the en call is sent while es is in flight, explicitly
    _all_english(out)  # the late es response is ignored
    assert out["chevrons"] >= 4  # move, attacker item, defender item, speed target
    assert min(out["ability_options"]) >= 2
    assert out["item_open"] and out["item_options"] > 50
    assert out["min_height"] >= 43.5  # 44px targets (sub-pixel rounding)
    assert out["overflow"] <= 0  # no horizontal scroll at 320px or 1024px
    assert out["recalc_item"] == "Life Orb" and out["recalc_ability"] == "Blaze" and out["recalc_lang"] == "en"


@pytest.mark.parametrize("scenario", ["en_ok", "en_fails"])
async def test_headless_no_spanish_left_after_es_then_en(tool, mc_session, scenario):
    out = await _run_harness(tool, scenario)
    assert out["langs"] == ["es", "en"]
    assert out["sync_es"].startswith(strings()["es"]["synced"].split("{")[0])  # the pill really was Spanish
    _all_english(out)  # sync pill, None options, names: all English, even when the en call failed
    assert out["sync"].startswith("Synced to Claude")
    assert out["note"] == ("" if scenario == "en_ok" else strings()["en"]["names_later"])


async def test_headless_invalid_edit_drops_the_stale_response(tool, mc_session):
    """Codex repro: es in flight, HP 33 SP (invalid), switch to en; the late es answer must not land."""
    out = await _run_harness(tool, "invalid_edit")
    assert out["langs"] == ["es"]  # no call is sent with an invalid form
    _all_english(out)  # no "Terremoto" under the English selector
    assert out["hp"] == "33"  # the invalid edit stays (the es response would have reset it to 2)
    assert out["recalc_disabled"] and out["busy"] == "false"  # busy settled; an invalid form can't be sent
    assert out["note"] == strings()["en"]["names_later"]


async def test_headless_edited_item_survives_a_failed_return_switch(tool, mc_session):
    """Codex repro: Scarf -> Life Orb, switch to es (ok), back to en (call fails). The card must keep the
    Life Orb numbers, never restore the cached Choice Scarf result."""
    lo = base_variant((await tool.fn(**{**CARD_INPUTS, "attacker_item": "Life Orb"}, lang="en")).structuredContent)
    cs = base_variant((await tool.fn(**CARD_INPUTS, lang="en")).structuredContent)
    assert (lo["min_damage"], lo["max_damage"]) != (cs["min_damage"], cs["max_damage"])
    out = await _run_harness(tool, "edited_item_fails")
    assert out["langs"] == ["es", "en"] and out["items_sent"] == ["Life Orb", "Life Orb"]
    lo_range, cs_range = f"({lo['min_damage']}-{lo['max_damage']} /", f"({cs['min_damage']}-{cs['max_damage']} /"
    assert lo_range in out["range_es"]
    assert lo_range in out["range"] and cs_range not in out["range"]  # no rollback to the Scarf result
    assert out["item"] == "Life Orb"
    assert out["wrong"] == []  # English labels
    assert out["note"] == strings()["en"]["names_later"] and "results" in out["note"]


async def test_headless_solver_result_survives_a_failed_return_switch(tool, mc_session):
    """Codex repro: KO solver OHKO 100% cached in English, OHKO 15/16 solved in Spanish, back to English
    with a failed call. The 15/16 result and its pill stay; the cached 100% copy is never restored."""
    payloads = await _payloads(tool, KO_INPUTS)
    ko100, ko15 = payloads["en|cs|ohko_100"]["ko_solver"], payloads["es|cs|ohko_93.75"]["ko_solver"]
    assert ko100["spread"] != ko15["spread"]  # the goals need different Atk investment
    out = await _run_harness(tool, "ko_goal_fails")
    # the es switch re-runs the KO 100% solver; the en switch asks for the 15/16 now on screen
    assert out["ko_sent"] == ["en:ohko_100", "es:ohko_100", "es:ohko_93.75", "en:ohko_93.75"]
    # English shows the solver label ("27 Atk SPs ..."), Spanish the nature + spread
    assert ko100["label"] in out["ko_en"] and ko15["spread"] in out["ko_es"]
    assert ko15["label"] in out["ko"] and ko100["label"] not in out["ko"]  # no rollback to the 100% result
    assert out["pressed"] == ["false", "true", "false"]  # OHKO 15/16 stays selected
    assert out["wrong"] == []
    assert out["note"] == strings()["en"]["names_later"]
