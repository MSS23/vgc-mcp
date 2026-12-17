"""MCP Apps v3: versioned ui:// URIs, Champions SP vs EV spreads on the damage
card, and the in-card "Customize matchup" editor (tools/call round trip)."""

import asyncio
import hashlib
import re
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from mcp.server.fastmcp import FastMCP

from tests.test_mcp_apps_v2 import V2_BASES, V2_MOVES
from vgc_mcp.tools.render_tools import NATURE_OPTIONS, parse_spread, register_render_tools
from vgc_mcp.ui import CARDS, UI_ASSET_VERSION, load_card_html, resource_uri
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools import damage_handlers

UI_DIR = Path(__file__).resolve().parents[1] / "src" / "vgc_mcp" / "ui"
RENDER_TOOLS = {"render_damage_calc": "damage-calc", "render_team_card": "team-card", "render_spread_lab": "spread-lab", "render_speed_tiers": "speed-tiers"}

# Bump UI_ASSET_VERSION in src/vgc_mcp/ui/__init__.py whenever a card, bridge.js,
# base.css or i18n_strings.json (inlined into every card) changes, then record
# the new version and hash here.
RECORDED_UI = ("v13", "cf173728749559350e916d0f544a371d1b3554a4d6b930b89d5ffc8649abb878")


def ui_assets_hash() -> str:
    h = hashlib.sha256()
    for f in sorted(UI_DIR.glob("*")):
        if f.suffix in (".html", ".js", ".css") or f.name == "i18n_strings.json":
            h.update(f.name.encode())
            h.update(f.read_bytes().replace(b"\r\n", b"\n"))  # same hash on every OS checkout
    return h.hexdigest()


@pytest.fixture
def pokeapi():
    client = AsyncMock(spec=PokeAPIClient)

    async def base(name):
        return V2_BASES[name.lower()][0]

    async def types_of(name):
        return V2_BASES[name.lower()][1]

    async def move(name, user_name=None):
        return V2_MOVES[name.lower().replace(" ", "-")]

    async def abilities(name):
        return {"garchomp": ["sand-veil", "rough-skin"], "incineroar": ["blaze", "intimidate"]}.get(name, ["Intimidate"])

    client.get_base_stats = AsyncMock(side_effect=base)
    client.get_pokemon_types = AsyncMock(side_effect=types_of)
    client.get_move = AsyncMock(side_effect=move)
    client.get_pokemon_abilities = AsyncMock(side_effect=abilities)
    return client


@pytest.fixture
def tool(pokeapi, team_manager):
    mcp = FastMCP("test")
    register_render_tools(mcp, pokeapi, None, team_manager)
    return {t.name: t for t in mcp._tool_manager._tools.values()}["render_damage_calc"]


@pytest.fixture
def mc_session():
    get_regulation_config().set_session_regulation("reg_mc_champs")


@pytest.fixture
def reg_f_session():
    get_regulation_config().set_session_regulation("reg_f")


# The calc Claude ran on 1 Dec: calculate_damage_output said 198 HP, 152-180, 76.7-90.9%.
CHAMPS = dict(
    attacker_name="garchomp",
    defender_name="incineroar",
    move_name="earthquake",
    attacker_nature="adamant",
    attacker_spread="2/32/0/0/0/32",
    attacker_item="choice-scarf",
    attacker_ability="rough-skin",
    defender_nature="careful",
    defender_spread="28/0/2/0/10/26",
    defender_item="sitrus-berry",
    defender_ability="intimidate",
    is_spread=True,
    use_smogon_spreads=False,
    apply_intimidate=False,  # v4 auto-applies the defender's Intimidate; this pins the original no-drop calc
)


def base_variant(data):
    return next(v for v in data["variants"] if v["key"] == "crit0_hh0_screen0")


# ------------------------------------------------------------------ D1: URIs


def test_resource_uris_carry_the_asset_version():
    for card in CARDS:
        assert resource_uri(card) == f"ui://vgc-mcp/{card}/{UI_ASSET_VERSION}.html"


@pytest.mark.parametrize("which", ["full", "core"])
def test_every_render_tool_points_at_a_registered_versioned_resource(which):
    from vgc_mcp.server import mcp, mcp_core

    srv = mcp if which == "full" else mcp_core
    registered = {str(r.uri) for r in asyncio.run(srv.list_resources())}
    listed = {t.name: t for t in asyncio.run(srv.list_tools())}
    for name, card in RENDER_TOOLS.items():
        meta = listed[name].meta
        uri = meta["ui"]["resourceUri"]
        assert uri in registered and f"/{UI_ASSET_VERSION}.html" in uri
        assert meta["ui/resourceUri"] == uri
        assert "app" in meta["ui"]["visibility"]  # the card may call it back
    assert not any(u.startswith("ui://vgc-mcp/") and u.count("/") == 3 for u in registered)  # no unversioned v1/v2 URIs


def test_ui_asset_change_forces_a_version_bump():
    version, digest = RECORDED_UI
    current = ui_assets_hash()
    assert (UI_ASSET_VERSION, current) == (version, digest), (
        "ui/* assets changed: bump UI_ASSET_VERSION in src/vgc_mcp/ui/__init__.py "
        f"and set RECORDED_UI = ({UI_ASSET_VERSION!r}, {current!r}) in this test"
    )


# ------------------------------------------------------------- D2: SP vs EV


async def test_champions_sp_spreads_match_calculate_damage_output(tool, pokeapi, mc_session):
    result = await tool.fn(**CHAMPS)
    assert not result.isError, result.structuredContent
    data = result.structuredContent
    v = base_variant(data)
    assert data["defender"]["hp"] == 198
    assert (v["min_damage"], v["max_damage"]) == (152, 180)
    assert (v["min_percent"], v["max_percent"]) == (76.7, 90.9)
    assert data["spread_unit"] == "SP" and data["defender"]["spread_unit"] == "SP"
    assert data["regulation"]["code"] == "reg_mc_champs"
    direct = await damage_handlers.calculate_damage_output(
        pokeapi, None, attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
        attacker_nature="adamant", attacker_sps="2/32/0/0/0/32", attacker_item="choice-scarf",
        attacker_ability="rough-skin", defender_nature="careful", defender_sps="28/0/2/0/10/26",
        defender_item="sitrus-berry", defender_ability="intimidate", is_spread=True,
        use_smogon_spreads=False, num_defender_spreads=1,
    )
    assert direct["defender_hp"] == 198 and v["rolls"] == direct["all_rolls"]
    text = result.content[0].text
    assert "76.7%-90.9%" in text and "(198 HP)" in text
    assert "2/32/0/0/0/32 SP" in text and "spreads are Stat Points (SP)" in text


async def test_sp_suffix_and_nature_prefix(tool, mc_session):
    args = {**CHAMPS, "attacker_nature": None, "attacker_spread": "Adamant 2/32/0/0/0/32 SP",
            "defender_spread": "28/0/2/0/10/26 SP"}
    data = (await tool.fn(**args)).structuredContent
    v = base_variant(data)
    assert data["defender"]["hp"] == 198 and (v["min_damage"], v["max_damage"]) == (152, 180)
    assert data["attacker"]["nature"] == "Adamant"


async def test_champions_inferred_without_a_session(tool):
    # Garchomp + Incineroar infer the live Champions reg, like calculate_damage_output.
    data = (await tool.fn(**CHAMPS)).structuredContent
    assert data["spread_unit"] == "SP" and data["defender"]["hp"] == 198


async def test_explicit_ev_in_champions_converts_like_the_core_calc(tool, pokeapi, mc_session):
    args = {**CHAMPS, "attacker_spread": "4/252/0/0/0/252 EV", "defender_spread": "252/0/4/0/252/0 EV"}
    data = (await tool.fn(**args)).structuredContent
    direct = await damage_handlers.calculate_damage_output(
        pokeapi, None, attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
        attacker_nature="adamant", attacker_hp_evs=4, attacker_atk_evs=252, attacker_spe_evs=252,
        attacker_def_evs=0, attacker_spa_evs=0, attacker_spd_evs=0,
        attacker_item="choice-scarf", attacker_ability="rough-skin", defender_nature="careful",
        defender_hp_evs=252, defender_def_evs=4, defender_spd_evs=252, defender_atk_evs=0,
        defender_spa_evs=0, defender_spe_evs=0, defender_item="sitrus-berry",
        defender_ability="intimidate", is_spread=True, use_smogon_spreads=False, num_defender_spreads=1,
    )
    assert base_variant(data)["rolls"] == direct["all_rolls"]
    assert data["spread_unit"] == "SP"  # the engine built SP builds from the converted EVs


async def test_mainline_keeps_evs(tool, reg_f_session):
    args = {**CHAMPS, "attacker_spread": "4/252/0/0/0/252", "defender_spread": "252/0/4/0/252/0"}
    data = (await tool.fn(**args)).structuredContent
    assert data["spread_unit"] == "EV" and data["regulation"]["format_system"] == "mainline"
    assert data["defender"]["hp"] == 202  # 95 base, 252 EVs, 31 IVs
    assert data["tera_allowed"] is True
    assert data["spread_caps"] == {"unit": "EV", "per_stat": 252, "total": 508}


@pytest.mark.parametrize("spread, needle", [
    ("33/0/0/0/0/0 SP", "0-32 per stat"),
    ("32/32/32/0/0/0", "total 96 is above 66"),
    ("252/252/252/0/0/0", "total 756 is above 508"),
    ("4/300/0/0/0/0", "0-252 per stat"),
    ("Brave-ish 4/252/0/0/0/252", "must be six numbers"),
    ("Sassy2 1/2/3", "must be six numbers"),
    ("Hardyx 2/32/0/0/0/32", "unknown nature"),
])
async def test_bad_spreads_are_clear_errors(tool, mc_session, spread, needle):
    result = await tool.fn(**{**CHAMPS, "attacker_spread": spread})
    assert result.isError and needle in result.structuredContent["message"]


async def test_sp_in_mainline_is_rejected(tool, reg_f_session):
    result = await tool.fn(**{**CHAMPS, "attacker_spread": "2/32/0/0/0/32 SP"})
    assert result.isError and "mainline" in result.structuredContent["message"]


def test_parse_spread_units():
    assert parse_spread("2/32/0/0/0/32", champions=True)["unit"] == "SP"
    assert parse_spread("2/32/0/0/0/32", champions=False)["unit"] == "EV"
    assert parse_spread("4/252/0/0/0/252", champions=True)["unit"] == "EV"
    assert parse_spread("4/252/0/0/0/252 evs", champions=True)["unit"] == "EV"
    sp = parse_spread("Adamant 2 / 32 / 0 / 0 / 0 / 32 SPs", champions=True)
    assert sp == {"values": {"hp": 2, "attack": 32, "defense": 0, "special_attack": 0,
                             "special_defense": 0, "speed": 32}, "unit": "SP", "nature": "adamant"}


# ------------------------------------------------------------ D3: editor data


async def test_structured_content_has_everything_the_editor_needs(tool, mc_session):
    data = (await tool.fn(**CHAMPS)).structuredContent
    inp = data["inputs"]
    assert inp["attacker_spread"] == "2/32/0/0/0/32 SP" and inp["defender_spread"] == "28/0/2/0/10/26 SP"
    assert inp["attacker_nature"] == "Adamant" and inp["defender_item"] == "Sitrus Berry"
    assert inp["use_smogon_spreads"] is False and inp["is_spread"] is True
    assert data["spread_caps"] == {"unit": "SP", "per_stat": 32, "total": 66}
    assert data["tera_allowed"] is False  # Champions: Mega Evolution, no Tera
    assert len(data["natures"]) == 25 and {"name": "Adamant", "plus": "Atk", "minus": "SpA"} in data["natures"]
    assert data["move_options"][0] == "Earthquake" and len(data["move_options"]) <= 12
    atk_items = data["item_options"]["attacker"]
    assert atk_items[0] == "Choice Scarf" and "Garchompite" in atk_items and "Garchompite Z" in atk_items
    assert "Sitrus Berry" in atk_items and "Focus Sash" in atk_items
    assert not any("ite" in i and i.startswith("Garchomp") for i in data["item_options"]["defender"])
    assert data["ability_options"]["attacker"][:2] == ["Rough Skin", "Sand Veil"]
    assert "Intimidate" in data["ability_options"]["defender"]
    # Option lists are affordances, not results: they stay out of the text fallback.
    assert "Focus Sash" not in (await tool.fn(**CHAMPS)).content[0].text


async def test_round_trip_with_the_cards_inputs(tool, mc_session):
    first = (await tool.fn(**CHAMPS)).structuredContent
    again = await tool.fn(**first["inputs"])
    assert not again.isError
    second = again.structuredContent
    assert [v["rolls"] for v in second["variants"]] == [v["rolls"] for v in first["variants"]]
    assert second["inputs"] == first["inputs"]


async def test_round_trip_mainline_with_tera(tool, reg_f_session):
    args = {**CHAMPS, "attacker_spread": "4/252/0/0/0/252", "defender_spread": "252/0/4/0/252/0",
            "attacker_tera_type": "ground"}
    first = (await tool.fn(**args)).structuredContent
    second = (await tool.fn(**first["inputs"])).structuredContent
    assert base_variant(second)["rolls"] == base_variant(first)["rolls"]


async def test_editor_edits_reach_the_engine(tool, mc_session):
    """The card sends spreads with a unit suffix, 'None' for no item and display names."""
    base = (await tool.fn(**CHAMPS)).structuredContent
    edited = {**base["inputs"], "attacker_item": "None", "attacker_stage": -1, "defender_spread": "32/0/32/0/2/0 SP",
              "attacker_ability": "Sand Veil", "takeaway": ""}
    data = (await tool.fn(**edited)).structuredContent
    assert data["attacker"]["item"] is None and data["defender"]["hp"] == 202
    assert base_variant(data)["max_damage"] < base_variant(base)["max_damage"]
    assert data["takeaway_source"] == "server"


def test_nature_options_cover_all_25():
    assert len({n["name"] for n in NATURE_OPTIONS}) == 25
    assert sum(n["plus"] is None for n in NATURE_OPTIONS) == 5


def test_description_mentions_the_editor(tool):
    desc = tool.description  # v4 wording: editor, solver modes, follow-up guidance
    assert "editor" in desc and "solve_survival" in desc
    assert "ui/update-model-context" in desc and "Stat Points" in desc
    assert len(desc) <= 700  # core profile limit (tests/server/test_core_descriptions.py)


# ------------------------------------------------------------ D3: card + bridge


def test_bridge_call_tool_contract():
    html = load_card_html("damage-calc")
    assert '"tools/call"' in html and "callTool:" in html
    assert "TOOL_TIMEOUT_MS" in html and "pending[m.id]" in html  # id-matched responses with a timeout
    assert "result.isError" in html and "m.error" in html
    assert "hostCapabilities" in html and "serverTools" in html  # capability detection
    assert 'e.code = "unsupported"' in html and 't.code = "timeout"' in html


def test_editor_markup():
    html = load_card_html("damage-calc")
    assert '<details class="editor box" id="editor">' in html and ">Customize matchup</summary>" in html
    assert 'id="ed-recalc">Recalculate</button>' in html
    assert 'class="alert hidden" role="alert"' in html
    assert 'aria-busy' in html
    for control in ("ed-move", "ed-weather", "ed-terrain", "ed-target", '"nature"', '"item"', '"ability"',
                    '"stage"', '"tera"', '"-1 " + t("int_toggle")', "spread_caps", "per_stat"):
        assert control in html, control
    assert '"recalc with: "' in html
    assert "For your edited matchup" in html  # model takeaway never presented as the edited result


def test_recalc_updates_model_context_after_success():
    html = load_card_html("damage-calc")
    call = html.index('A.callTool("render_damage_calc"')
    render_at = html.index("render();", call)
    ctx = html.index("pushState(", call)
    catch = html.index(".catch(function (err)", call)
    assert render_at < ctx < catch
    assert "use_smogon_spreads: false" in html and "d.spread_caps.unit" in html


def test_card_stays_safe():
    for card in CARDS:
        html = load_card_html(card)
        assert "innerHTML" not in html and "outerHTML" not in html and "insertAdjacentHTML" not in html
        assert not re.search(r"<[a-z][^>]*\son[a-z]+\s*=", html, re.I)
        assert "eval(" not in html and "new Function" not in html


# ------------------------------------------------------------ addendum A: sprites

# Checked with live HEAD requests on 1 Dec 2026 (tests stay offline): the ani,
# gen5 and dex sets share one id; ani/dex lack some newer formes, gen5 has all.
VERIFIED_SPRITES = [
    # name, showdown id, ani .gif, gen5 .png, dex .png
    ("Garchomp", "garchomp", True, True, True),
    ("Garchomp-Mega", "garchomp-mega", True, True, True),
    ("Garchomp-Mega-Z", "garchomp-megaz", False, True, False),
    ("Absol-Mega-Z", "absol-megaz", False, True, False),
    ("Lucario-Mega-Z", "lucario-megaz", False, True, False),
    ("Charizard-Mega-X", "charizard-megax", True, True, True),
    ("Basculegion", "basculegion", True, True, True),
    ("basculegion-female", "basculegion-f", True, True, True),
    ("Urshifu-Rapid-Strike", "urshifu-rapidstrike", True, True, False),
    ("Incineroar", "incineroar", True, True, True),
    ("Baxcalibur-Mega", "baxcalibur-mega", False, True, False),
    ("Golisopod-Mega", "golisopod-mega", False, True, False),
    ("Mr. Mime-Galar", "mrmime-galar", True, True, False),
    ("Ogerpon-Wellspring", "ogerpon-wellspring", False, True, True),
]


@pytest.mark.parametrize("name, sid, ani, gen5, dex", VERIFIED_SPRITES)
def test_sprite_chain_uses_verified_ids(name, sid, ani, gen5, dex):
    from vgc_mcp.ui.sprites import sprite_id, sprite_url, sprite_urls

    origin = "https://play.pokemonshowdown.com/sprites"
    assert sprite_id(name) == sid
    assert sprite_urls(name) == [f"{origin}/ani/{sid}.gif", f"{origin}/gen5/{sid}.png", f"{origin}/dex/{sid}.png"]
    assert sprite_url(name) == sprite_urls(name)[0]
    assert gen5  # the chain always reaches a set that has every verified form


@pytest.mark.parametrize("card", list(CARDS))
def test_cards_walk_the_sprite_chain(card):
    html = load_card_html(card)
    assert "sprite_urls || " in html  # cards pass the whole chain
    assert "i < chain.length" in html and "img.src = chain[i]" in html  # error listener advances
    assert "prefers-reduced-motion: reduce" in html  # PNGs first when motion is reduced
    assert "object-fit: contain" in html and ".sprite { width: 56px; height: 56px" in html


@pytest.mark.parametrize("which", ["full", "core"])
def test_sprite_origin_in_csp_on_list_and_read(which):
    from vgc_mcp.server import mcp, mcp_core

    srv = mcp if which == "full" else mcp_core
    listed = {str(r.uri): r for r in asyncio.run(srv.list_resources())}
    for card in CARDS:
        assert listed[resource_uri(card)].meta["ui"]["csp"]["resourceDomains"] == ["https://play.pokemonshowdown.com"]


# ------------------------------------------------------- addendum B: survival solver


async def _survives(pokeapi, sps=None, evs=None, **over):
    kwargs = dict(attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
                  attacker_item="choice-scarf", attacker_ability="rough-skin", defender_nature="careful",
                  defender_item="sitrus-berry", defender_ability="intimidate", use_smogon_spreads=False,
                  num_defender_spreads=1)
    kwargs.update(over)
    if sps:
        kwargs["defender_sps"] = sps
    for stat, v in (evs or {}).items():
        kwargs[f"defender_{stat}_evs"] = v
    r = await damage_handlers.calculate_damage_output(pokeapi, None, **kwargs)
    return r["damage"]["max"] < r["defender_hp"]


SINGLE = {**CHAMPS, "is_spread": False, "defender_spread": "0/0/0/0/0/0", "solve_survival": True}


async def test_survival_solver_champions_sps(tool, pokeapi, mc_session):
    sv = (await tool.fn(**SINGLE)).structuredContent["survival"]
    assert sv["survives"] and (sv["hp"], sv["defense"], sv["unit"], sv["stat"]) == (19, 32, "SP", "Def")
    assert sv["spread"] == "19/0/32/0/0/0" and sv["spread_input"] == "19/0/32/0/0/0 SP"
    assert sv["label"].startswith("19 HP / 32 Def SPs (Careful) -> survives 100% (")
    atk = dict(attacker_nature="adamant", attacker_sps="2/32/0/0/0/32")
    assert await _survives(pokeapi, sps="19/0/32/0/0/0", **atk)
    assert not await _survives(pokeapi, sps="18/0/32/0/0/0", **atk)  # one HP point less
    assert not await _survives(pokeapi, sps="19/0/31/0/0/0", **atk)  # one Def point less


async def test_survival_solver_matches_find_survival_evs(tool, pokeapi, mc_session):
    sv = (await tool.fn(**SINGLE)).structuredContent["survival"]
    fs = await damage_handlers.find_survival_evs(
        pokeapi, None, attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
        attacker_nature="adamant", attacker_evs="2/32/0/0/0/32", attacker_item="choice-scarf",
        defender_nature="careful", target_survival_chance=100, use_smogon_spreads=False,
        defender_ability="intimidate", attacker_ability="rough-skin", apply_defender_intimidate=False,
    )
    assert "19 HP / 32 Def SP" in fs["headline"] and (sv["hp"], sv["defense"]) == (19, 32)


async def test_survival_solver_mainline_evs(tool, pokeapi, reg_f_session):
    args = {**SINGLE, "attacker_spread": "4/252/0/0/0/252", "defender_spread": "0/0/0/0/76/0"}
    sv = (await tool.fn(**args)).structuredContent["survival"]
    assert sv["survives"] and sv["unit"] == "EV" and sv["budget"] == 508 - 76
    hp, dv = sv["hp"], sv["defense"]
    atk = dict(attacker_nature="adamant", attacker_hp_evs=4, attacker_atk_evs=252, attacker_spe_evs=252)
    evs = {"hp": hp, "def": dv, "spd": 76}
    assert await _survives(pokeapi, evs=evs, **atk)
    assert not await _survives(pokeapi, evs={**evs, "hp": hp - 8}, **atk)  # next lower HP step
    assert not await _survives(pokeapi, evs={**evs, "def": dv - 8}, **atk)  # next lower Def step
    assert sv["label"] == (f"{hp} HP / {dv} Def EVs (Careful) -> survives 100% "
                           f"({sv['min_percent']:.1f}%-{sv['max_percent']:.1f}%)")


async def test_survival_solver_reports_impossible_within_budget(tool, mc_session):
    result = await tool.fn(**{**SINGLE, "defender_spread": "0/0/0/0/10/26"})
    sv = result.structuredContent["survival"]
    assert sv["survives"] is False and sv["budget"] == 30 and "Can't survive" in sv["label"]
    assert "**Survive this hit:** Can't survive" in result.content[0].text


async def test_survival_solver_uses_the_active_variant(tool, mc_session):
    sv = (await tool.fn(**{**SINGLE, "helping_hand": True})).structuredContent["survival"]
    assert sv["variant"] == "crit0_hh1_screen0" and "(HH)" in sv["note"]


async def test_no_solver_unless_asked(tool, mc_session):
    data = (await tool.fn(**CHAMPS)).structuredContent
    assert "survival" not in data and "solve_survival" not in data["inputs"]


def test_survive_apply_and_ask_markup():
    html = load_card_html("damage-calc")
    assert 'id="sv-solve">Survive this hit</button>' in html
    assert 'id="sv-apply">Apply spread</button>' in html
    assert 'id="sv-ask">Ask Claude to optimize</button>' in html
    assert "args.solve_survival = true" in html and 'A.callTool("render_damage_calc", args)' in html
    apply_at = html.index('$("sv-apply").addEventListener')
    assert html.index("recalc({ applied: true })", apply_at) > apply_at
    assert '"ui/message"' in html and 'role: "user"' in html  # spec 2026-01-26 ui/message
    assert "accept a message from the card" in html  # a rejected ui/message falls back to text


def test_model_context_carries_the_full_state():
    html = load_card_html("damage-calc")
    start = html.index("function fullState()")
    body = html[start:html.index("function pushState", start)]
    for key in ("regulation:", "spread_unit:", "attacker:", "defender:", "move:", "field:", "inputs:",
                "toggles:", "active_variant:", "result:", "survival:"):
        assert key in body, key
    assert html.count("pushState(") >= 3  # toggles and recalc/solve/apply, plus the definition


# ------------------------------------------------- review fixes (Codex on bace18f)

REVIEW_BASES = {
    **V2_BASES,
    "gardevoir": (BaseStats(hp=68, attack=65, defense=65, special_attack=125, special_defense=115, speed=80),
                  ["Psychic", "Fairy"]),
}
REVIEW_MOVES = {
    **V2_MOVES,
    "psyshock": Move(name="psyshock", power=80, type="psychic", category=MoveCategory.SPECIAL, accuracy=100, pp=10, priority=0),
}


@pytest.fixture
def review_api():
    client = AsyncMock(spec=PokeAPIClient)

    async def base(name):
        return REVIEW_BASES[name.lower()][0]

    async def types_of(name):
        return REVIEW_BASES[name.lower()][1]

    async def move(name, user_name=None):
        return REVIEW_MOVES[name.lower().replace(" ", "-")]

    client.get_base_stats = AsyncMock(side_effect=base)
    client.get_pokemon_types = AsyncMock(side_effect=types_of)
    client.get_move = AsyncMock(side_effect=move)
    client.get_pokemon_abilities = AsyncMock(return_value=["regenerator"])
    return client


def _render(api, team_manager, smogon=None):
    mcp = FastMCP("test")
    register_render_tools(mcp, api, smogon, team_manager)
    return {t.name: t for t in mcp._tool_manager._tools.values()}["render_damage_calc"]


GARDEVOIR = dict(attacker_name="gardevoir", defender_name="amoonguss", attacker_nature="modest",
                 attacker_spread="0/0/0/32/0/0", attacker_item="None", attacker_ability="trace",
                 defender_nature="calm", defender_spread="0/0/0/0/0/0", defender_item="None",
                 defender_ability="regenerator", use_smogon_spreads=False)


async def test_psyshock_solver_invests_defense(review_api, team_manager, mc_session):
    tool = _render(review_api, team_manager)
    data = (await tool.fn(**GARDEVOIR, move_name="psyshock", solve_survival=True)).structuredContent
    sv = data["survival"]
    assert data["move"]["defending_stat"] == "Def"
    assert sv["survives"] and sv["stat"] == "Def" and sv["spread"].split("/")[4] == "0"
    # the reviewer's spread: 32 Def alone survives (170 max vs 189 HP)
    checked = (await tool.fn(**{**GARDEVOIR, "defender_spread": "0/0/32/0/0/0"}, move_name="psyshock")).structuredContent
    v = base_variant(checked)
    assert checked["defender"]["hp"] == 189 and v["max_damage"] < 189
    assert int(sv["hp"]) + int(sv["defense"]) <= 32


async def test_normal_special_move_solver_invests_spdef(review_api, team_manager, mc_session):
    tool = _render(review_api, team_manager)
    data = (await tool.fn(**{**GARDEVOIR, "attacker_name": "flutter-mane", "attacker_ability": "protosynthesis"},
                          move_name="moonblast", solve_survival=True)).structuredContent
    assert data["move"]["defending_stat"] == "SpD" and data["survival"]["stat"] == "SpD"
    if data["survival"]["survives"]:
        assert data["survival"]["spread"].split("/")[2] == "0"


async def test_psyshock_defender_stage_hits_defense(review_api, team_manager, mc_session):
    tool = _render(review_api, team_manager)
    args = {**GARDEVOIR, "defender_spread": "0/0/32/0/0/0", "move_name": "psyshock"}
    flat = base_variant((await tool.fn(**args)).structuredContent)
    boosted = base_variant((await tool.fn(**args, defender_stage=2)).structuredContent)
    assert boosted["max_damage"] < flat["max_damage"]
    direct = await damage_handlers.calculate_damage_output(
        review_api, None, attacker_name="gardevoir", defender_name="amoonguss", move_name="psyshock",
        attacker_nature="modest", attacker_sps="0/0/0/32/0/0", attacker_ability="trace",
        defender_nature="calm", defender_sps="0/0/32/0/0/0", defender_ability="regenerator",
        use_smogon_spreads=False, num_defender_spreads=1, defender_defense_stage=2,
    )
    assert boosted["rolls"] == direct["all_rolls"]


async def test_stalled_smogon_does_not_stall_the_card(review_api, team_manager, mc_session, monkeypatch):
    import vgc_mcp.tools.render_tools as rt

    monkeypatch.setattr(rt, "OPTIONS_DEADLINE_S", 0.05)
    smogon = AsyncMock()

    async def stall(*a, **k):
        await asyncio.sleep(60)

    smogon.get_pokemon_usage = AsyncMock(side_effect=stall)
    smogon.get_usage_stats = AsyncMock(return_value={"data": {}})  # a plain dict: no unawaited mock coroutines
    tool = _render(review_api, team_manager, smogon)
    started = asyncio.get_running_loop().time()
    result = await asyncio.wait_for(tool.fn(**GARDEVOIR, move_name="psyshock"), 5)
    assert asyncio.get_running_loop().time() - started < 2
    data = result.structuredContent
    assert not result.isError and data["move_options"] == ["Psyshock"]
    # v5: abilities come from the offline table, so a stalled Smogon no longer empties them
    assert data["ability_options"]["attacker"] == ["Trace", "Synchronize", "Telepathy"]


def test_roll_inspect_keeps_the_full_matchup():
    html = load_card_html("damage-calc")
    start = html.index("S.roll = i;")
    handler = html[start:html.index("rl.appendChild(b);", start)]
    assert "fullState()" in handler and "inspected_roll" in handler
    assert "A.updateModelContext(" in handler and "st.structured" in handler
    # edit -> inspect: the roll handler builds on fullState, which reads the current S.data/inputs
    assert "var d = S.data, v = active(), inp = d.inputs || {};" in html


def test_stage_label_follows_the_stat_hit():
    assert "d.move.defending_stat ||" in load_card_html("damage-calc")


def test_megas_filed_under_a_forme_resolve_to_showdown_ids():
    from vgc_mcp.ui.sprites import sprite_id

    assert sprite_id("Mega Meowstic") == sprite_id("meowstic-male-mega") == "meowstic-mmega"
    assert sprite_id("meowstic-female-mega") == "meowstic-fmega"
    assert sprite_id("Mega Tatsugiri") == "tatsugiri-curlymega"
