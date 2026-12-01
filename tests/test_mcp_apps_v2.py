"""MCP Apps v2 polish: sprites + CSP, one percentage rule, real effectiveness,
no duplicated card data, mobile layout and accessibility markers."""

import asyncio
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from mcp import types
from mcp.server.fastmcp import FastMCP

from tests.test_mcp_apps import BASES, MOVES, PASTE
from vgc_mcp.tools.render_tools import (
    default_takeaway,
    effectiveness,
    fmt_pct,
    pct_of,
    register_render_tools,
    roll_pct,
    variant_headline,
)
from vgc_mcp.ui import CARDS, load_card_html, resource_uri
from vgc_mcp.ui.sprites import SPRITE_BASE, sprite_id, sprite_url, sprite_urls
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats

ORIGIN = "https://play.pokemonshowdown.com"
ANI = f"{ORIGIN}/sprites/ani/"
UI_DIR = Path(__file__).resolve().parents[1] / "src" / "vgc_mcp" / "ui"

V2_BASES = {
    **BASES,
    "garchomp": (BaseStats(hp=108, attack=130, defense=95, special_attack=80, special_defense=85, speed=102), ["Dragon", "Ground"]),
}
V2_MOVES = {
    **MOVES,
    "earthquake": Move(name="earthquake", power=100, type="ground", category=MoveCategory.PHYSICAL, accuracy=100, pp=10, priority=0, target="all-other-pokemon"),
}


@pytest.fixture
def tools(team_manager):
    client = AsyncMock(spec=PokeAPIClient)
    async def base(name):
        return V2_BASES[name.lower()][0]

    async def types_of(name):
        return V2_BASES[name.lower()][1]

    async def move(name, user_name=None):
        return V2_MOVES[name.lower()]

    client.get_base_stats = AsyncMock(side_effect=base)
    client.get_pokemon_types = AsyncMock(side_effect=types_of)
    client.get_move = AsyncMock(side_effect=move)
    client.get_pokemon_abilities = AsyncMock(return_value=["Rough Skin"])
    mcp = FastMCP("test")
    register_render_tools(mcp, client, None, team_manager)
    return {t.name: t for t in mcp._tool_manager._tools.values()}


GARCHOMP_EQ = dict(
    attacker_name="garchomp",
    defender_name="incineroar",
    move_name="earthquake",
    attacker_nature="jolly",
    attacker_spread="4/252/0/0/0/252",
    attacker_item="choice-scarf",
    attacker_ability="rough-skin",
    defender_nature="careful",
    defender_spread="252/4/0/0/252/0",
    defender_item="sitrus-berry",
    defender_ability="intimidate",
    is_spread=True,
    use_smogon_spreads=False,
)


# ------------------------------------------------------------- CSP


def _rpc(srv, request):
    handler = srv._mcp_server.request_handlers[type(request)]
    return asyncio.run(handler(request)).model_dump(by_alias=True, exclude_none=True, mode="json")


@pytest.mark.parametrize("which", ["full", "core"])
def test_csp_on_list_and_read(which):
    from vgc_mcp.server import mcp, mcp_core

    srv = mcp if which == "full" else mcp_core
    listing = _rpc(srv, types.ListResourcesRequest(method="resources/list"))
    listed = {r["uri"]: r for r in listing["resources"]}
    for card in CARDS:
        uri = resource_uri(card)
        read = _rpc(srv, types.ReadResourceRequest(
            method="resources/read", params=types.ReadResourceRequestParams(uri=uri),
        ))
        for meta in (listed[uri]["_meta"], read["contents"][0]["_meta"]):
            ui = meta["ui"]
            assert ui["csp"]["resourceDomains"] == [ORIGIN]
            assert "connectDomains" not in ui["csp"]
            assert ui["prefersBorder"] is True


# ---------------------------------------------------------- sprites


@pytest.mark.parametrize("name, sid", [
    ("Urshifu-Rapid-Strike", "urshifu-rapidstrike"),
    ("urshifu-rapid-strike", "urshifu-rapidstrike"),
    ("Calyrex-Shadow", "calyrex-shadow"),
    ("Ogerpon-Hearthflame", "ogerpon-hearthflame"),
    ("ogerpon-wellspring-mask", "ogerpon-wellspring"),
    ("Landorus-Therian", "landorus-therian"),
    ("landorus-therian", "landorus-therian"),
    ("Charizard-Mega-X", "charizard-megax"),
    ("Mega Charizard Y", "charizard-megay"),
    ("Garchomp-Mega", "garchomp-mega"),
    ("Garchomp-Mega-Z", "garchomp-megaz"),
    ("Tatsugiri-Droopy", "tatsugiri-droopy"),
    ("tatsugiri-droopy", "tatsugiri-droopy"),
    ("Mr. Mime", "mrmime"),
    ("Mr. Mime-Galar", "mrmime-galar"),
    ("Flutter Mane", "fluttermane"),
    ("flutter-mane", "fluttermane"),
    ("Iron Hands", "ironhands"),
    ("Farfetch’d", "farfetchd"),
    ("Nidoran-F", "nidoranf"),
    ("indeedee-female", "indeedee-f"),
    ("indeedee-f", "indeedee-f"),
    ("Chi-Yu", "chiyu"),
    ("Kommo-o", "kommoo"),
    ("Incineroar", "incineroar"),
    ("tornadus-incarnate", "tornadus"),
])
def test_sprite_ids(name, sid):
    assert sprite_id(name) == sid
    assert sprite_url(name) == f"{ANI}{sid}.gif"
    assert sprite_urls(name)[1] == f"{SPRITE_BASE}{sid}.png"


def test_sprite_url_shape_and_empty():
    assert SPRITE_BASE.startswith(ORIGIN + "/sprites/")
    assert sprite_url("") is None and sprite_url(None) is None and sprite_url("!!") is None


async def test_every_card_payload_carries_sprite_urls(tools):
    dmg = (await tools["render_damage_calc"].fn(**GARCHOMP_EQ)).structuredContent
    assert dmg["attacker"]["sprite_url"] == f"{ANI}garchomp.gif"
    assert dmg["attacker"]["sprite_urls"] == sprite_urls("garchomp")
    assert dmg["defender"]["sprite_url"] == f"{ANI}incineroar.gif"
    team = (await tools["render_team_card"].fn(paste=PASTE, regulation="reg_f")).structuredContent
    assert [s["sprite_url"] for s in team["slots"]] == [f"{ANI}fluttermane.gif", f"{ANI}incineroar.gif"]
    spd = (await tools["render_speed_tiers"].fn(entries=[{"name": "flutter-mane"}, {"name": "amoonguss"}])).structuredContent
    assert all(e["sprite_url"] for e in spd["entries"])
    for view in spd["views"].values():
        assert all(e["sprite_url"].startswith(ANI) and len(e["sprite_urls"]) == 3 for e in view["order"])


# ------------------------------------------------------ percentages


def test_pct_helpers_truncate_like_the_engine():
    assert pct_of(166, 202) == 82.1  # 82.178 truncates, never 82.2
    assert fmt_pct(pct_of(1, 400)) == "0.2%"  # x.x5 edge: truncate, not round half-up
    assert roll_pct(1, 400) == "0.2%"
    assert variant_headline("Guaranteed 2HKO", "Earthquake", "Incineroar", 76.7, 90.9) == (
        "Guaranteed 2HKO: Earthquake does 76.7%-90.9% to Incineroar"
    )


async def test_headline_badge_and_text_agree(tools):
    result = await tools["render_damage_calc"].fn(**GARCHOMP_EQ)
    data, text = result.structuredContent, result.content[0].text
    hp = data["defender"]["hp"]
    for v in data["variants"]:
        lo, hi = fmt_pct(v["min_percent"]), fmt_pct(v["max_percent"])
        assert v["min_percent"] == pct_of(v["min_damage"], hp) and v["max_percent"] == pct_of(v["max_damage"], hp)
        assert v["range_label"] == f"{lo}-{hi}"
        assert f"{lo}-{hi}" in v["headline"]  # headline == badge range
        assert v["damage_label"].startswith(f"Damage: {lo}-{hi}")
        assert v["headline"] in text and v["damage_label"] in text and v["hp_left_label"] in text
        assert fmt_pct(pct_of(v["max_damage"], hp)) == roll_pct(v["max_damage"], hp)
    assert data["headline"] == next(v for v in data["variants"] if v["key"] == data["active_variant"])["headline"]


async def test_percentages_match_engine_range_string(tools, monkeypatch):
    from vgc_mcp_core.tools import damage_handlers

    seen = []
    real = damage_handlers.calculate_damage_output

    async def spy(*a, **k):
        r = await real(*a, **k)
        seen.append(r)
        return r

    monkeypatch.setattr(damage_handlers, "calculate_damage_output", spy)
    data = (await tools["render_damage_calc"].fn(**GARCHOMP_EQ)).structuredContent
    engine = {round(float(x), 1) for r in seen for x in re.findall(r"([\d.]+)%", r["damage"]["range"])}
    for v in data["variants"]:
        assert v["min_percent"] in engine and v["max_percent"] in engine


def test_card_js_mirrors_the_python_rule():
    html = load_card_html("damage-calc")
    assert "Math.floor((d / hp) * 1000) / 10" in html
    assert "Math.round" not in html
    assert ".toFixed(1)" in html


# --------------------------------------------------- effectiveness


def test_effectiveness_labels():
    assert effectiveness(2)["label"] == "super effective"
    assert effectiveness(4)["text"] == "Super effective (4x)"
    assert effectiveness(0.5)["label"] == "not very effective"
    assert effectiveness(1)["label"] == "neutral"
    assert effectiveness(0)["label"] == "immune"


async def test_default_takeaway_uses_real_effectiveness(tools):
    data = (await tools["render_damage_calc"].fn(**GARCHOMP_EQ)).structuredContent
    assert data["effectiveness"]["label"] == "super effective"
    assert data["effectiveness"]["multiplier"] == 2
    assert data["takeaway_source"] == "server"
    assert "super effective (2x)" in data["takeaway"]
    assert "neutral" not in data["takeaway"]
    active = next(v for v in data["variants"] if v["key"] == data["active_variant"])
    assert active["ko_label"] in data["takeaway"]
    text = (await tools["render_damage_calc"].fn(**GARCHOMP_EQ)).content[0].text
    assert "**Effectiveness:** Super effective (2x)" in text


def test_default_takeaway_immune():
    v = {"ko_label": "Immune (0 damage)", "min_percent": 0, "max_percent": 0}
    assert default_takeaway("Earthquake", "Talonflame", True, effectiveness(0), v) == "Talonflame is immune to Earthquake."


def test_render_code_has_no_hardcoded_neutral():
    for path in [*UI_DIR.glob("*.html"), UI_DIR / "bridge.js", UI_DIR.parent / "tools" / "render_tools.py"]:
        src = path.read_text(encoding="utf-8")
        assert "is neutral" not in src, path


# ---------------------------------------------------- no duplicates


async def test_no_duplicate_spread_item_or_ability(tools):
    result = await tools["render_damage_calc"].fn(**GARCHOMP_EQ)
    data, text = result.structuredContent, result.content[0].text
    for side in ("attacker", "defender"):
        mon = data[side]
        assert "spread_line" not in mon
        assert mon["item"] not in (mon["spread"] + mon["nature"])
    assert data["attacker"]["item"] == "Choice Scarf" and data["attacker"]["ability"] == "Rough Skin"
    assert data["attacker"]["nature"] == "Jolly"
    # Garchomp + Incineroar auto-detect Champions, so EVs come back as SPs.
    assert data["attacker"]["spread"] in {"4/252/0/0/0/252", "0/32/0/0/0/32 SP"}
    lines = text.splitlines()
    atk = next(line for line in lines if line.startswith("**Attacker:**"))
    dfn = next(line for line in lines if line.startswith("**Defender:**"))
    assert atk.count("Choice Scarf") == 1 and atk.count("Rough Skin") == 1
    assert dfn.count("Sitrus Berry") == 1 and dfn.count("Intimidate") == 1
    move = next(line for line in lines if line.startswith("**Move:**"))
    assert "Spread" not in move and "spread" not in move
    fence = text.split("```")  # v4: the Pokepaste code block has its own "- Move" lines
    variant_lines = [line for line in (fence[0] + fence[-1]).splitlines() if line.startswith("- ")]
    assert len(variant_lines) == 8
    for line in variant_lines:
        assert line.count("Spread (0.75x)") == 1
    html = load_card_html("damage-calc")
    assert '"Spread (0.75x)"' not in html  # only from the engine's modifier list


# -------------------------------------------------------- HTML / CSS


@pytest.mark.parametrize("card", list(CARDS))
def test_card_markup_rules(card):
    html = load_card_html(card)
    assert "@media (max-width: 520px)" in html
    assert re.search(r"min-height:\s*44px", html)
    assert "(pointer: coarse)" in html
    assert "aria-pressed" in html or "aria-expanded" in html
    assert 'addEventListener("error"' in html  # sprite fallback, attached in JS
    assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", html, re.I)  # no inline on*= handlers
    assert "innerHTML" not in html
    assert "width: 100%" in html and "max-width: 720px" not in html
    assert 'referrerpolicy", "no-referrer"' in html and 'loading = "lazy"' in html
    assert "u.indexOf(SPRITE_PREFIX) === 0" in html
    assert f'SPRITE_PREFIX = "{ORIGIN}/sprites/"' in html


def test_damage_card_specifics():
    html = load_card_html("damage-calc")
    assert "What-if toggles" in html and "Applied modifiers" in html
    # v4: labels come from the inlined i18n table (English shown here), so "HP left: " is built in JS
    assert '"hp_left":"HP left"' in html and 't("hp_left") + ": "' in html
    assert '"damage":"Damage"' in html and 't("damage") + ": "' in html
    assert "repeat(4, minmax(0, 1fr))" in html and "repeat(8, minmax(0, 1fr))" in html
    assert 'aria-label", t("roll_aria"' in html and '"roll_aria":"Roll {i} of 16: {d} damage, {p}"' in html


def test_team_and_speed_specifics():
    team = load_card_html("team-card")
    assert 'aria-expanded' in team and "auto-fit" in team and "updateModelContext" in team
    speed = load_card_html("speed-tiers")
    for label in ("Normal", "Tailwind", "Trick Room"):
        assert f'"{label}"' in speed
    assert "aria-pressed" in speed


def _lum(hex_color):
    rgb = [int(hex_color[i:i + 2], 16) / 255 for i in (1, 3, 5)]
    lin = [c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4 for c in rgb]
    return 0.2126 * lin[0] + 0.7152 * lin[1] + 0.0722 * lin[2]


def _contrast(a, b):
    hi, lo = sorted((_lum(a), _lum(b)), reverse=True)
    return (hi + 0.05) / (lo + 0.05)


def test_token_pairs_pass_wcag_aa_in_both_themes():
    css = (UI_DIR / "base.css").read_text(encoding="utf-8")
    light = css[css.index(":root {"):css.index(':root[data-theme="dark"]')]
    dark = css[css.index(':root[data-theme="dark"]'):css.index("* { box-sizing")]
    for block in (light, dark):
        tokens = dict(re.findall(r"--([a-z-]+):\s*(#[0-9a-f]{6})", block))
        pairs = [(k[:-3], k) for k in tokens if k.endswith("-bg") and k[:-3] + "-fg" in tokens]
        assert len(pairs) >= 6
        for prefix, bg in pairs:
            assert _contrast(tokens[bg], tokens[prefix + "-fg"]) >= 4.5, (prefix, block[:30])


def test_type_badges_pass_wcag_aa():
    css = (UI_DIR / "base.css").read_text(encoding="utf-8")
    for name, body in re.findall(r"\.type-([a-z]+) \{([^}]*)\}", css):
        bg = re.search(r"background:\s*(#[0-9a-f]{6})", body).group(1)
        own = re.search(r"color:\s*(#[0-9a-f]{6})", body)
        fg = own.group(1) if own else "#111111"  # .type default text colour
        assert _contrast(bg, fg) >= 4.5, name


def _rule(css, selector):
    return re.search(re.escape(selector) + r" \{([^}]*)\}", css).group(1)


def test_monograms_pass_wcag_aa_in_both_themes():
    """Monograms carry their own colours (never the page's), so dark mode can't wash them out."""
    css = (UI_DIR / "base.css").read_text(encoding="utf-8")
    mono = _rule(css, ".mono")
    mono_bg = re.search(r"background:\s*(#[0-9a-f]{6})", mono).group(1)
    mono_fg = re.search(r"color:\s*(#[0-9a-f]{6})", mono).group(1)
    assert _contrast(mono_bg, mono_fg) >= 4.5  # no-type fallback
    # .type-* overrides come after .mono, so they win at equal specificity.
    assert css.index(".mono {") < css.index(".type-normal {")
    for name, body in re.findall(r"\.type-([a-z]+) \{([^}]*)\}", css):
        bg = re.search(r"background:\s*(#[0-9a-f]{6})", body).group(1)
        own = re.search(r"color:\s*(#[0-9a-f]{6})", body)
        assert _contrast(bg, own.group(1) if own else mono_fg) >= 4.5, name


async def test_server_takeaway_follows_each_variant(tools):
    result = await tools["render_damage_calc"].fn(**GARCHOMP_EQ)
    data, text = result.structuredContent, result.content[0].text
    assert data["takeaway_source"] == "server"
    takeaways = {v["key"]: v["takeaway"] for v in data["variants"]}
    for v in data["variants"]:
        assert v["ko_label"] in v["takeaway"] and v["range_label"] in v["takeaway"]
        assert f"takeaway: {v['takeaway']}" in text
    assert data["takeaway"] == takeaways[data["active_variant"]]
    assert takeaways["crit1_hh1_screen0"] != takeaways["crit0_hh0_screen0"]
    html = load_card_html("damage-calc")
    assert 'd.takeaway_source === "server"' in html and "v.takeaway" in html


async def test_model_takeaway_is_labelled_as_the_opening_calc(tools):
    result = await tools["render_damage_calc"].fn(**GARCHOMP_EQ, takeaway="EQ 2HKOs.")
    data, text = result.structuredContent, result.content[0].text
    assert data["takeaway_source"] == "model" and data["takeaway"] == "EQ 2HKOs."
    assert all("takeaway" not in v for v in data["variants"])
    assert "**Takeaway (for None):** EQ 2HKOs." in text
    assert "About the opening calc (" in load_card_html("damage-calc")


async def test_speed_rows_carry_types(tools):
    result = await tools["render_speed_tiers"].fn(entries=[{"name": "garchomp"}, {"name": "incineroar"}])
    data, text = result.structuredContent, result.content[0].text
    rows = {e["name"]: e for e in data["entries"]}
    assert rows["garchomp"]["types"] == ["Dragon", "Ground"]
    for view in data["views"].values():
        assert all(e["types"] for e in view["order"])
    assert "Garchomp [Dragon/Ground]" in text and "Incineroar [Fire/Dark]" in text
    assert "A.sprite(e.display, e.sprite_urls || e.sprite_url, e.types, true)" in load_card_html("speed-tiers")


async def test_speed_ladder_survives_type_lookup_failure(team_manager):
    client = AsyncMock(spec=PokeAPIClient)

    async def base(name):
        return V2_BASES[name.lower()][0]

    client.get_base_stats = AsyncMock(side_effect=base)
    client.get_pokemon_types = AsyncMock(side_effect=RuntimeError("PokeAPI down"))
    mcp = FastMCP("test")
    register_render_tools(mcp, client, None, team_manager)
    tool = {x.name: x for x in mcp._tool_manager._tools.values()}["render_speed_tiers"]
    result = await tool.fn(entries=[{"name": "garchomp", "nature": "jolly", "speed_investment": 32}, {"name": "incineroar"}])
    assert not result.isError
    data = result.structuredContent
    assert [e["types"] for e in data["entries"]] == [[], []]
    assert [e["name"] for e in data["views"]["normal"]["order"]] == ["garchomp", "incineroar"]
    assert "Garchomp: " in result.content[0].text
