"""MCP Apps: three render tools, their ui:// cards, and the data/UI split."""

import asyncio
import re
from unittest.mock import AsyncMock

import pytest
from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult

from vgc_mcp.tools.render_tools import (
    build_speed_views,
    ko_odds,
    parse_spread,
    register_render_tools,
    roll_pct,
)
from vgc_mcp.ui import CARDS, UI_MIME_TYPE, load_card_html, resource_uri
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats, EVSpread, Nature, PokemonBuild
from vgc_mcp_core.tools import damage_handlers

RENDER_TOOLS = {
    "render_damage_calc": "damage-calc",
    "render_team_card": "team-card",
    "render_spread_lab": "spread-lab", "render_speed_tiers": "speed-tiers",
}

BASES = {
    "incineroar": (BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60), ["Fire", "Dark"]),
    "flutter-mane": (BaseStats(hp=55, attack=55, defense=55, special_attack=135, special_defense=135, speed=135), ["Ghost", "Fairy"]),
    "amoonguss": (BaseStats(hp=114, attack=85, defense=70, special_attack=85, special_defense=80, speed=30), ["Grass", "Poison"]),
    "koraidon": (BaseStats(hp=100, attack=135, defense=115, special_attack=85, special_defense=100, speed=135), ["Fighting", "Dragon"]),
}
MOVES = {
    "moonblast": Move(name="moonblast", power=95, type="fairy", category=MoveCategory.SPECIAL, accuracy=100, pp=15, priority=0),
    "flare-blitz": Move(name="flare-blitz", power=120, type="fire", category=MoveCategory.PHYSICAL, accuracy=100, pp=15, priority=0),
}


@pytest.fixture
def pokeapi():
    client = AsyncMock(spec=PokeAPIClient)

    async def base(name):
        return BASES[name.lower()][0]

    async def types(name):
        return BASES[name.lower()][1]

    async def move(name, user_name=None):
        return MOVES[name.lower()]

    async def abilities(name):
        return ["Intimidate"]

    client.get_base_stats = AsyncMock(side_effect=base)
    client.get_pokemon_types = AsyncMock(side_effect=types)
    client.get_move = AsyncMock(side_effect=move)
    client.get_pokemon_abilities = AsyncMock(side_effect=abilities)
    return client


@pytest.fixture
def server(pokeapi, team_manager):
    mcp = FastMCP("test")
    register_render_tools(mcp, pokeapi, None, team_manager)
    return mcp


@pytest.fixture
def tools(server):
    return {t.name: t for t in server._tool_manager._tools.values()}


# --------------------------------------------------------------- resources


@pytest.mark.parametrize("which", ["full", "core"])
def test_ui_resources_on_both_servers(which):
    from vgc_mcp.server import mcp, mcp_core

    srv = mcp if which == "full" else mcp_core
    listed = {str(r.uri): r for r in asyncio.run(srv.list_resources())}
    for card in CARDS:
        uri = resource_uri(card)
        assert uri in listed
        assert listed[uri].mimeType == UI_MIME_TYPE
        contents = list(asyncio.run(srv.read_resource(uri)))
        assert contents[0].mime_type == "text/html;profile=mcp-app"
        assert contents[0].content == load_card_html(card)


@pytest.mark.parametrize("card", list(CARDS))
def test_card_html_is_self_contained(card):
    html = load_card_html(card)
    assert html.startswith("<!DOCTYPE html>")
    assert "</html>" in html
    # A user-initiated link out of a disconnected template loads no remote assets.
    navigation = '<a class="btn" href="https://vgc-mcp.onrender.com/example" target="_blank" rel="noopener noreferrer">'
    assert html.count(navigation) == int(card == "spread-lab")
    assert not re.search(r"""(src|href)\s*=\s*["']?https?://""", html.replace(navigation, ""), re.I)
    assert "@import" not in html and "fetch(" not in html
    for marker in ("ui/initialize", "ui/update-model-context", "ui/notifications/size-changed",
                   "ui/notifications/initialized", "ui/notifications/tool-result",
                   "ui/notifications/tool-input", "ui/notifications/host-context-changed",
                   "ui/notifications/tool-cancelled", "ui/resource-teardown", '"ping"',
                   "2026-01-26", "ev.source !== host"):
        assert marker in html, marker
    # Placeholders were inlined and data is only ever rendered as text.
    assert "/*VGC_" not in html and "__VGC_VERSION__" not in html
    assert "innerHTML" not in html and "insertAdjacentHTML" not in html and "document.write" not in html
    assert "textContent" in html


def test_size_reports_start_only_after_initialized():
    js = load_card_html("damage-calc")
    start = js.index("start: function")
    initialized = js.index('notify("ui/notifications/initialized"', start)
    watch = js.index("watchSize();", start)
    assert initialized < watch
    assert js.count("watchSize();") == 1


def test_damage_headline_follows_active_variant():
    assert "v.headline || d.headline" in load_card_html("damage-calc")


# ------------------------------------------------------------ tool linkage


def test_render_tools_link_their_card():
    from vgc_mcp.server import mcp

    listed = {t.name: t for t in asyncio.run(mcp.list_tools())}
    for name, card in RENDER_TOOLS.items():
        meta = listed[name].meta
        assert meta["ui"]["resourceUri"] == resource_uri(card)
        assert meta["ui"]["visibility"] == ["model", "app"]
        assert meta["ui/resourceUri"] == resource_uri(card)


def test_no_data_tool_carries_ui_meta():
    from vgc_mcp.server import mcp

    for tool in asyncio.run(mcp.list_tools()):
        meta = tool.meta or {}
        has_ui = "ui" in meta or "ui/resourceUri" in meta
        assert has_ui == (tool.name in RENDER_TOOLS), tool.name


def test_render_tools_in_core_and_full_profiles():
    from vgc_mcp.profiles import CORE_TOOLS
    from vgc_mcp.server import mcp, mcp_core

    full = {t.name for t in asyncio.run(mcp.list_tools())}
    core = {t.name for t in asyncio.run(mcp_core.list_tools())}
    assert set(RENDER_TOOLS) <= CORE_TOOLS
    assert set(RENDER_TOOLS) <= core <= full


@pytest.mark.parametrize("name", list(RENDER_TOOLS))
def test_descriptions_explain_when_to_call(tools, name):
    desc = tools[name].description
    assert "interactive" in desc.lower()
    assert "MCP Apps" in desc and "Claude" in desc and "ChatGPT" in desc
    assert "AFTER the underlying data/calc work" in desc
    assert "Do not repeat the card's contents" in desc


# ------------------------------------------------------------ damage card


DAMAGE_ARGS = dict(
    attacker_name="flutter-mane",
    defender_name="incineroar",
    move_name="moonblast",
    attacker_nature="timid",
    attacker_spread="0/0/0/252/4/252",
    defender_nature="careful",
    defender_spread="252/0/4/0/252/0",
    use_smogon_spreads=False,
    takeaway="Two Moonblasts take it down.",
)


async def test_damage_card_precomputes_eight_variants(tools):
    result = await tools["render_damage_calc"].fn(**DAMAGE_ARGS)
    assert isinstance(result, CallToolResult) and not result.isError
    data = result.structuredContent
    variants = {v["key"]: v for v in data["variants"]}
    assert len(variants) == 8
    for v in variants.values():
        assert len(v["rolls"]) == 16
        assert v["min_damage"] == min(v["rolls"]) and v["max_damage"] == max(v["rolls"])
        assert v["ko_label"]
    base = variants["crit0_hh0_screen0"]
    assert variants["crit1_hh0_screen0"]["max_damage"] > base["max_damage"]
    assert variants["crit0_hh1_screen0"]["max_damage"] > base["max_damage"]
    assert variants["crit0_hh0_screen1"]["max_damage"] < base["max_damage"]
    # Crits ignore screens.
    assert variants["crit1_hh0_screen1"]["rolls"] == variants["crit1_hh0_screen0"]["rolls"]
    assert data["screen_label"] == "Light Screen"
    assert data["active_variant"] == "crit0_hh0_screen0"
    assert data["defender"]["hp"] > 0 and data["attacker"]["types"] == ["Ghost", "Fairy"]
    assert data["takeaway"] == "Two Moonblasts take it down."


async def test_damage_card_matches_the_data_tool(tools, pokeapi):
    data = (await tools["render_damage_calc"].fn(**DAMAGE_ARGS, helping_hand=True)).structuredContent
    direct = await damage_handlers.calculate_damage_output(
        pokeapi, None, attacker_name="flutter-mane", defender_name="incineroar",
        move_name="moonblast", attacker_nature="timid", attacker_spa_evs=252,
        attacker_spd_evs=4, attacker_spe_evs=252, defender_nature="careful",
        defender_hp_evs=252, defender_def_evs=4, defender_spd_evs=252,
        use_smogon_spreads=False, num_defender_spreads=1, helping_hand=True,
    )
    active = next(v for v in data["variants"] if v["key"] == data["active_variant"])
    assert data["active_variant"] == "crit0_hh1_screen0"
    assert active["rolls"] == direct["all_rolls"]
    assert active["ko_label"] == direct["ko_chance"]


async def test_damage_text_fallback_has_every_number(tools):
    result = await tools["render_damage_calc"].fn(**DAMAGE_ARGS)
    text = result.content[0].text
    data = result.structuredContent
    for v in data["variants"]:
        assert f"{v['min_damage']}-{v['max_damage']}" in text
        hp = data["defender"]["hp"]
        assert ", ".join(f"{r} ({roll_pct(r, hp)})" for r in v["rolls"]) in text
        assert v["label"] in text and v["headline"] in text
        assert f"HP left: {v['hp_left_min_percent']:.1f}%-{v['hp_left_max_percent']:.1f}%" in text
        assert v["hp_left_label"] in text and v["damage_label"] in text
        for m in v["modifiers"]:
            assert m in text
    assert "Ghost/Fairy" in text and "Fire/Dark" in text
    assert "Two Moonblasts take it down." in text


async def test_damage_variants_carry_their_own_headline(tools):
    data = (await tools["render_damage_calc"].fn(**DAMAGE_ARGS)).structuredContent
    variants = {v["key"]: v for v in data["variants"]}
    assert variants["crit0_hh0_screen0"]["headline"] == data["headline"]
    assert all(v["headline"] for v in variants.values())
    base = variants["crit0_hh0_screen0"]
    assert base["hp_left_min_percent"] == round(max(0, 100 - base["max_percent"]), 1)


async def test_damage_card_physical_uses_reflect(tools):
    data = (await tools["render_damage_calc"].fn(
        attacker_name="incineroar", defender_name="amoonguss", move_name="flare-blitz",
        attacker_nature="adamant", attacker_spread="252/252/0/0/4/0",
        defender_nature="bold", defender_spread="252/0/252/0/4/0", use_smogon_spreads=False,
    )).structuredContent
    assert data["screen_label"] == "Reflect"
    assert any("Reflect" in v["label"] for v in data["variants"])


async def test_damage_card_bad_spread_is_structured_error(tools):
    result = await tools["render_damage_calc"].fn(**{**DAMAGE_ARGS, "attacker_spread": "252/252"})
    assert result.isError and result.structuredContent["success"] is False


def test_ko_odds():
    assert ko_odds([50] * 16, 100) == (0.0, 100.0)
    assert ko_odds([100] * 16, 100) == (100.0, 100.0)
    assert ko_odds([40] * 16, 100) == (0.0, 0.0)


def test_roll_pct_matches_card_rounding():
    # Truncated to 0.1 like calc/damage.py and Showdown (card: Math.floor).
    assert roll_pct(84, 177) == "47.4%"
    assert roll_pct(1, 400) == "0.2%"
    assert roll_pct(200, 100) == "200.0%"


def test_parse_spread():
    assert parse_spread("4/252/0/0/0/252")["values"]["attack"] == 252
    assert parse_spread(None) is None
    with pytest.raises(ValueError):
        parse_spread("4/252/0/0/0/300")


# -------------------------------------------------------------- team card


PASTE = """Flutter Mane @ Choice Specs
Ability: Protosynthesis
Tera Type: Fairy
EVs: 4 HP / 252 SpA / 252 Spe
Timid Nature
- Moonblast
- Shadow Ball
- Dazzling Gleam
- Protect

Incineroar @ Sitrus Berry
Ability: Intimidate
Tera Type: Ghost
EVs: 252 HP / 4 Atk / 252 SpD
Careful Nature
- Fake Out
- Flare Blitz
- Knock Off
- Parting Shot
"""


async def test_team_card_from_paste(tools):
    result = await tools["render_team_card"].fn(paste=PASTE, notes="Specs Mane + Incin", regulation="reg_f")
    assert not result.isError
    data = result.structuredContent
    assert data["source"] == "paste"
    assert data["regulation"]["code"] == "reg_f"
    assert data["legality"]["valid"] is True
    mane, incin = data["slots"]
    assert mane["item"] == "Choice Specs" and mane["ability"] == "Protosynthesis"
    assert mane["tera_type"] == "Fairy" and mane["mega_stone"] is None
    assert mane["spread"] == "4/0/0/252/0/252" and mane["spread_unit"] == "EV"
    assert mane["nature"] == "Timid" and len(mane["moves"]) == 4
    assert incin["types"] == ["Fire", "Dark"]
    text = result.content[0].text
    for s in data["slots"]:
        assert s["display"] in text and s["spread"] in text
        assert f"Type: {'/'.join(s['types'])}" in text
        for m in s["moves"]:
            assert m in text
    assert "Legal" in text and "Specs Mane + Incin" in text


async def test_team_card_legality_matches_validator(tools):
    paste = PASTE + "\nKoraidon @ Life Orb\nAbility: Orichalcum Pulse\nEVs: 252 Atk\nJolly Nature\n- Collision Course\n"
    data = (await tools["render_team_card"].fn(paste=paste, regulation="reg_f")).structuredContent
    assert data["legality"]["valid"] is False
    assert data["legality"]["violations"]


async def test_team_card_rejects_more_than_six(tools):
    one = "Amoonguss @ Rocky Helmet\nAbility: Regenerator\nEVs: 252 HP\nBold Nature\n- Spore\n"
    result = await tools["render_team_card"].fn(paste="\n".join([one] * 7), regulation="reg_f")
    assert result.isError
    assert "at most 6" in result.structuredContent["message"]


async def test_team_card_uses_session_team(tools, team_manager):
    base, types = BASES["amoonguss"]
    team_manager.add_pokemon(PokemonBuild(
        name="amoonguss", base_stats=base, types=types, nature=Nature.BOLD,
        evs=EVSpread(hp=252, defense=252, special_defense=4), item="rocky-helmet",
        ability="regenerator", moves=["spore", "rage-powder"],
    ))
    data = (await tools["render_team_card"].fn(regulation="reg_f")).structuredContent
    assert data["source"] == "session"
    assert data["slots"][0]["item"] == "Rocky Helmet"
    assert data["slots"][0]["moves"] == ["Spore", "Rage Powder"]


async def test_team_card_without_team_errors(tools):
    result = await tools["render_team_card"].fn()
    assert result.isError


# ------------------------------------------------------------- speed card


async def test_speed_views_order(tools):
    result = await tools["render_speed_tiers"].fn(
        entries=[
            {"name": "incineroar", "nature": "careful", "speed_investment": 0},
            {"name": "flutter-mane", "nature": "timid", "speed_investment": 252, "side": "opponent"},
            {"name": "amoonguss", "nature": "relaxed", "speed_investment": 0},
        ],
        your_pokemon="incineroar",
        reasoning="Tailwind lets Incineroar move first.",
    )
    assert not result.isError
    data = result.structuredContent
    order = {k: [e["name"] for e in v["order"]] for k, v in data["views"].items()}
    assert order["normal"] == ["flutter-mane", "incineroar", "amoonguss"]
    assert order["trick_room"] == ["amoonguss", "incineroar", "flutter-mane"]
    normal = {e["name"]: e for e in data["views"]["normal"]["order"]}
    tail = {e["name"]: e for e in data["views"]["tailwind"]["order"]}
    assert normal["flutter-mane"]["effective_speed"] == 205
    assert tail["incineroar"]["effective_speed"] == 2 * normal["incineroar"]["effective_speed"]
    assert tail["flutter-mane"]["effective_speed"] == 205  # opponent side: no Tailwind
    assert "Tailwind" in tail["incineroar"]["tags"]
    assert normal["incineroar"]["is_yours"]
    assert normal["flutter-mane"]["vs_you"] == "Moves before you"
    trick = {e["name"]: e for e in data["views"]["trick_room"]["order"]}
    assert trick["amoonguss"]["vs_you"] == "Moves before you"
    text = result.content[0].text
    assert "Tailwind lets Incineroar move first." in text
    for view in data["views"].values():
        assert view["label"] in text
        for e in view["order"]:
            assert f"{e['display']}" in text and str(e["effective_speed"]) in text


async def test_speed_modifiers_and_ties(tools):
    data = (await tools["render_speed_tiers"].fn(entries=[
        {"name": "flutter-mane", "nature": "timid", "speed_investment": 252, "item": "Choice Scarf"},
        {"name": "koraidon", "nature": "jolly", "speed_investment": 252, "paralyzed": True},
        {"name": "incineroar", "speed": 100},
        {"name": "amoonguss", "speed": 100, "stage": 1, "speed_boost": True},
    ])).structuredContent
    rows = {e["name"]: e for e in data["entries"]}
    assert rows["flutter-mane"]["normal_speed"] == 307 and "Scarf" in rows["flutter-mane"]["tags"]
    assert rows["koraidon"]["normal_speed"] == 102 and "Paralysis" in rows["koraidon"]["tags"]
    assert rows["amoonguss"]["normal_speed"] == 225
    assert {"+1 Spe", "Booster"} <= set(rows["amoonguss"]["tags"])


def test_speed_tie_flag():
    rows = [
        {"name": n, "display": n, "base_speed": 1, "stat_speed": s, "normal_speed": s,
         "tailwind_speed": s * 2, "tags": [], "side": "ally", "is_yours": n == "a"}
        for n, s in (("a", 100), ("b", 100), ("c", 50))
    ]
    order = build_speed_views(rows)["normal"]["order"]
    assert [e["tie"] for e in order] == [True, True, False]
    assert order[1]["vs_you"] == "Speed tie with you"


# -------------------------------------------------------------------- XSS


XSS = "<script>alert(1)</script><img src=x onerror=alert(2)>"


async def test_user_text_never_reaches_the_html(tools, server):
    team = await tools["render_team_card"].fn(paste=PASTE, notes=XSS, regulation="reg_f")
    dmg = await tools["render_damage_calc"].fn(**{**DAMAGE_ARGS, "takeaway": XSS})
    spd = await tools["render_speed_tiers"].fn(entries=[{"name": "amoonguss"}], reasoning=XSS)
    # The value travels as data only; the card HTML is static.
    assert team.structuredContent["notes"] == XSS
    assert dmg.structuredContent["takeaway"] == XSS
    assert spd.structuredContent["reasoning"] == XSS
    for card in CARDS:
        contents = list(await server.read_resource(resource_uri(card)))
        assert "alert(" not in contents[0].content
        assert "<script>alert" not in contents[0].content


async def test_call_tool_returns_structured_and_text(server):
    out = await server.call_tool("render_speed_tiers", {"entries": [{"name": "amoonguss"}]})
    assert isinstance(out, CallToolResult)
    assert out.structuredContent["card"] == "speed_tiers"
    assert out.content[0].type == "text" and "Amoonguss" in out.content[0].text


async def test_spread_lab_compares_one_opponent_across_builds(tools):
    from vgc_mcp_core.models.preparation import BenchmarkSpec

    paste = "Incineroar\nAbility: Blaze\nSPs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Flare Blitz"
    target = "Amoonguss\nAbility: Regenerator\nSPs: 2 SpD\nModest Nature"
    result = await tools["render_spread_lab"].fn(
        pokemon_paste=paste, compare_pastes=[paste.replace("Adamant", "Jolly")],
        benchmarks=[BenchmarkSpec(kind="outspeed", opponent_paste=target),
                    BenchmarkSpec(kind="ko", opponent_paste=target, move="flare-blitz", required_probability=1)],
        regulation="Reg MD",
    )
    assert not result.isError, result.content
    builds = result.structuredContent["builds"]
    assert all(b["types"] == ["Fire", "Dark"] for b in builds)
    for goal in result.structuredContent["goals"]:
        assert goal["opponent_types"] == ["Grass", "Poison"]
        assert goal["sprite_urls"][0].endswith("/ani/amoonguss.gif")
    assert len(builds) >= 3
    assert builds[1]["stats"]["speed"] > builds[0]["stats"]["speed"]
    assert all(b["verified"] for b in builds[2:])
    assert len({b["benchmarks"][1]["opponent_showdown_paste"] for b in builds}) == 1
    assert all(b["showdown_paste"] in result.content[0].text for b in builds)
