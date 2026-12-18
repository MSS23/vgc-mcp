"""The paste readers outside import_showdown_team treat both Mega styles as one set.

A team sheet writes "Metagross @ Metagrossite / Ability: Clear Body"; the other
style names the form ("Metagross-Mega" / "Ability: Tough Claws"). prepare_team,
render_team_card and the tournament tools must build the same member from both.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.preparation_tools import register_preparation_tools
from vgc_mcp.tools.render_tools import register_render_tools
from vgc_mcp.tools.tournament_tools import _parsed_to_build, register_tournament_tools
from vgc_mcp_core.formats.showdown import PasteFormatError, parse_showdown_pokemon
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.team.manager import TeamManager
from vgc_mcp_core.tools.preparation_handlers import battle_form, hydrate_paste

BODY = """
Level: 50
SPs: 32 HP / 32 Atk / 2 Spe
Adamant Nature
- Iron Head
- Protect"""
SHEET = "Metagross @ Metagrossite\nAbility: Clear Body" + BODY
FORM = "Metagross-Mega @ Metagrossite\nAbility: Tough Claws" + BODY
WRONG = "Raichu @ Metagrossite\nAbility: Static" + BODY
PLAIN = "Raichu @ Life Orb\nAbility: Static" + BODY

BASE = BaseStats(hp=80, attack=135, defense=130, special_attack=95, special_defense=90, speed=70)
MEGA = BaseStats(hp=80, attack=145, defense=150, special_attack=105, special_defense=110, speed=110)


class FakeAPI:
    """Offline PokeAPI stand-in. Names in `missing` cannot be fetched."""

    def __init__(self, missing=()):
        self.missing = set(missing)

    async def get_base_stats(self, name):
        key = name.lower().replace(" ", "-")
        if key in self.missing:
            raise KeyError(name)
        return MEGA if "-mega" in key else BASE

    async def get_pokemon_types(self, name):
        return ["steel", "psychic"] if "metagross" in name.lower() else ["electric"]

    async def get_move(self, name, user_name=None):
        key = name.lower().replace(" ", "-")
        if key == "protect":
            return Move(name=key, type="Normal", category="status")
        return Move(name=key, type="Steel", category="physical", power=80, accuracy=100)

    async def get_pokemon_abilities(self, name):
        return ["clear-body"] if "metagross" in name.lower() else ["static"]


@pytest.fixture
def champs(live_champions_code):
    get_regulation_config().set_session_regulation(live_champions_code)
    return live_champions_code


def _member(build):
    return build.name, build.item, build.ability, build.base_stats


def _is_mega_metagross(build):
    assert build.name == "metagross-mega"
    assert build.item.lower() == "metagrossite"
    assert build.ability.lower().replace(" ", "-") == "tough-claws"
    assert build.base_stats == MEGA


# --- 1. hydrate_paste (prepare_team's paste input) -------------------------

async def test_hydrate_paste_builds_one_member_from_both_styles(champs):
    sheet = (await hydrate_paste(SHEET, FakeAPI(), champs))[0]
    form = (await hydrate_paste(FORM, FakeAPI(), champs))[0]
    assert _member(sheet) == _member(form)
    _is_mega_metagross(sheet)
    assert sheet.base_ability == "Clear Body"
    assert await battle_form(sheet, FakeAPI()) is sheet  # already the Mega: nothing applied twice


async def test_hydrate_paste_wrong_stone_and_plain_set(champs):
    with pytest.raises(PasteFormatError):  # a ValueError, which the tools report as a structured error
        await hydrate_paste(WRONG, FakeAPI(), champs)
    plain = (await hydrate_paste(PLAIN, FakeAPI(), champs))[0]
    assert (plain.name, plain.item, plain.ability, plain.base_ability) == ("Raichu", "Life Orb", "Static", None)
    assert plain.base_stats == BASE


async def test_hydrate_paste_keeps_the_set_when_the_mega_cannot_be_fetched(champs):
    build = (await hydrate_paste(SHEET, FakeAPI(missing={"metagross-mega"}), champs))[0]
    assert (build.name, build.ability, build.base_stats) == ("Metagross", "Clear Body", BASE)


@pytest.fixture
def prepare_team(champs):
    cfg = get_regulation_config()
    fmt = cfg.get_smogon_formats(champs)[0]
    meta = {"format": fmt, "month": "2026-06", "rating": 1630,
            "source_url": f"https://www.smogon.com/stats/2026-06/chaos/{fmt}-1630.json"}
    usage = {"name": "Raichu", "usage_percent": 20, "items": {"Life Orb": 90},
             "abilities": {"Static": 99}, "moves": {"Iron Head": 80, "Protect": 90}, "tera_types": {},
             "spreads": [{"nature": "Adamant", "sps": {"hp": 32, "attack": 32, "speed": 2}}], "_meta": meta}
    smogon = AsyncMock()
    smogon.requested_regulation = MagicMock(return_value=champs)
    smogon.get_usage_stats.return_value = {"data": {"Raichu": {"usage": .2}}, "_meta": meta}
    smogon.get_pokemon_usage.return_value = usage
    mcp = FastMCP("readers")
    register_preparation_tools(mcp, FakeAPI(), smogon, TeamManager())
    return mcp._tool_manager._tools["prepare_team"].fn


async def test_prepare_team_calculates_the_mega_and_exports_a_team_sheet(prepare_team):
    sheet = await prepare_team(team_paste=SHEET, meta_limit=1)
    form = await prepare_team(team_paste=FORM, meta_limit=1)
    assert "error" not in sheet, sheet
    assert sheet["showdown_paste"].startswith("Metagross @ Metagrossite\nAbility: Clear Body\n")
    tier = next(t for t in sheet["speed_tiers"] if "metagross" in t["pokemon"].lower())
    assert tier["pokemon"] == "metagross-mega"
    assert tier["speed"] == 132  # base 110 Speed with 2 SPs; base Metagross (70) would be 92
    assert tier == next(t for t in form["speed_tiers"] if "metagross" in t["pokemon"].lower())


async def test_prepare_team_fills_a_team_sheet_mega_from_base_species_usage(champs):
    """Chaos data lists "Metagross": "metagross-mega" must fall back to it."""
    fmt = get_regulation_config().get_smogon_formats(champs)[0]
    meta = {"format": fmt, "month": "2026-06", "rating": 1630,
            "source_url": f"https://www.smogon.com/stats/2026-06/chaos/{fmt}-1630.json"}
    usage = {"name": "Metagross", "usage_percent": 20, "items": {"Metagrossite": 90},
             "abilities": {"Clear Body": 99}, "moves": {"Iron Head": 80, "Protect": 90}, "tera_types": {},
             "spreads": [{"nature": "Adamant", "sps": {"hp": 31, "attack": 30, "speed": 5}}], "_meta": meta}

    async def exact_usage(name, *a, **k):  # like the real client: exact species only
        return usage if name.lower() == "metagross" else None

    smogon = AsyncMock()
    smogon.requested_regulation = MagicMock(return_value=champs)
    smogon.get_usage_stats.return_value = {"data": {"Metagross": {"usage": .2}}, "_meta": meta}
    smogon.get_pokemon_usage.side_effect = exact_usage
    mcp = FastMCP("readers")
    register_preparation_tools(mcp, FakeAPI(), smogon, TeamManager())
    res = await mcp._tool_manager._tools["prepare_team"].fn(
        team_paste="Metagross @ Metagrossite\nAbility: Clear Body\nLevel: 50\nAdamant Nature\n- Iron Head\n- Protect",
        meta_limit=1,
    )
    assert "error" not in res, res
    text = json.dumps(res, default=str)
    assert "from the most common" in text
    assert "neutral default" not in text


# --- 2. render_team_card ---------------------------------------------------

@pytest.fixture
def team_card(champs):
    mcp = FastMCP("readers")
    register_render_tools(mcp, FakeAPI(), None, TeamManager())
    return mcp._tool_manager._tools["render_team_card"].fn


async def test_render_team_card_reads_both_styles_alike(team_card, champs):
    sheet = (await team_card(paste=SHEET, regulation=champs)).structuredContent
    form = (await team_card(paste=FORM, regulation=champs)).structuredContent
    assert sheet == form
    slot = sheet["slots"][0]
    assert (slot["species"], slot["item"], slot["ability"]) == ("metagross-mega", "Metagrossite", "Tough Claws")
    assert sheet["pokepaste"].startswith("Metagross @ Metagrossite\nAbility: Clear Body\n")


async def test_render_team_card_wrong_stone_is_a_structured_error(team_card, champs):
    result = await team_card(paste=WRONG, regulation=champs)
    assert result.isError
    assert result.structuredContent["error"] == "invalid_parameter"


# --- 3. and 4. tournament tools --------------------------------------------

async def test_tournament_build_reads_both_styles_alike():
    sheet = await _parsed_to_build(parse_showdown_pokemon(SHEET), FakeAPI())
    form = await _parsed_to_build(parse_showdown_pokemon(FORM), FakeAPI())
    assert _member(sheet) == _member(form)
    _is_mega_metagross(sheet)
    assert sheet.base_ability == "Clear Body"
    assert await _parsed_to_build(parse_showdown_pokemon(WRONG), FakeAPI()) is None  # a bad set, as before
    plain = await _parsed_to_build(parse_showdown_pokemon(PLAIN), FakeAPI())
    assert (plain.name, plain.item, plain.ability, plain.base_stats) == ("Raichu", "Life Orb", "Static", BASE)
    kept = await _parsed_to_build(parse_showdown_pokemon(SHEET), FakeAPI(missing={"metagross-mega"}))
    assert (kept.name, kept.base_stats) == ("Metagross", BASE)


async def test_analyze_paste_bulk_reads_both_styles_alike(champs):
    smogon = AsyncMock()
    smogon.get_usage_stats.return_value = {"data": {}}
    mcp = FastMCP("readers")
    register_tournament_tools(mcp, pokepaste=None, pokeapi=FakeAPI(), smogon=smogon)
    bulk = mcp._tool_manager._tools["analyze_paste_bulk"].fn
    sheet = await bulk(pokemon_paste=SHEET, top_threats=1)
    assert sheet["pokemon"] == "metagross-mega"
    assert sheet["final_stats"]["defense"] == 170  # base 150 Defense: the Mega's
    assert sheet == await bulk(pokemon_paste=FORM, top_threats=1)
    bad = await bulk(pokemon_paste=WRONG, top_threats=1)
    assert bad["error"] == "invalid_parameter", bad
