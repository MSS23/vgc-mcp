"""No tool hands back a paste that names a Mega form.

A team sheet lists the base species holding its Mega Stone. Every case below
feeds a tool the Mega form name, then walks the whole result for paste strings.
"""

import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.damage_tools import register_damage_tools
from vgc_mcp.tools.import_export_tools import register_import_export_tools
from vgc_mcp.tools.preparation_tools import register_preparation_tools
from vgc_mcp.tools.render_tools import register_render_tools
from vgc_mcp.tools.spread_tools import register_spread_tools
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.team.manager import TeamManager

RAICHU = """Raichu-Mega-Y @ Raichunite Y
Ability: No Guard
SPs: 2 HP / 32 SpA / 32 Spe
Timid Nature
- Thunderbolt
- Protect"""
METAGROSS = """Metagross-Mega @ Metagrossite
Ability: Tough Claws
SPs: 32 HP / 32 Atk / 2 Spe
Adamant Nature
- Iron Head
- Protect"""
TEAM = RAICHU + "\n\n" + METAGROSS


def paste_strings(node, under_paste=False):
    """Every string stored under a key containing "paste", at any depth."""
    if hasattr(node, "structuredContent"):
        node = node.structuredContent
    if isinstance(node, str):
        return [node] if under_paste else []
    if isinstance(node, dict):
        return [s for k, v in node.items() for s in paste_strings(v, under_paste or "paste" in str(k).lower())]
    if isinstance(node, (list, tuple)):
        return [s for v in node for s in paste_strings(v, under_paste)]
    return []


def names_a_mega(paste: str) -> bool:
    return "-mega" in paste.lower() or any(line.startswith("Mega ") for line in paste.splitlines())


def test_the_check_itself_catches_both_spellings():
    found = paste_strings({"a": [{"showdown_paste": "x"}], "pokepaste": {"team": "y"}, "note": "Raichu-Mega-Y"})
    assert found == ["x", "y"]
    assert names_a_mega("Raichu-Mega-Y @ Raichunite Y") and names_a_mega("Mega Raichu Y\nTimid Nature")
    assert not names_a_mega("Raichu @ Raichunite Y\nAbility: Lightning Rod")


@pytest.fixture
def tools(live_champions_code):
    cfg = get_regulation_config()
    cfg.set_session_regulation(live_champions_code)

    api = AsyncMock(spec=PokeAPIClient)

    async def stats(name):
        return BaseStats(hp=80, attack=120, defense=100, special_attack=120, special_defense=90, speed=100)

    async def types(name):
        return ["Steel", "Psychic"] if "metagross" in name.lower() else ["Electric"]

    async def move(name, user_name=None):
        key = name.lower().replace(" ", "-")
        if key == "protect":
            return Move(name=key, type="Normal", category="status")
        special = key == "thunderbolt"
        return Move(name=key, type="Electric" if special else "Steel", category="special" if special else "physical",
                    power=90, accuracy=100)

    async def abilities(name):
        return ["clear-body"] if "metagross" in name.lower() else ["static"]

    api.get_base_stats.side_effect = stats
    api.get_pokemon_types.side_effect = types
    api.get_move.side_effect = move
    api.get_pokemon_abilities.side_effect = abilities

    fmt = cfg.get_smogon_formats(live_champions_code)[0]
    meta = {"format": fmt, "month": "2026-06", "rating": 1630,
            "source_url": f"https://www.smogon.com/stats/2026-06/chaos/{fmt}-1630.json"}
    usage = {"name": "Metagross-Mega", "usage_percent": 20, "items": {"Metagrossite": 90},
             "abilities": {"Tough Claws": 99}, "moves": {"Iron Head": 80, "Protect": 90}, "tera_types": {},
             "spreads": [{"nature": "Adamant", "sps": {"hp": 32, "attack": 32, "speed": 2}}], "_meta": meta}
    smogon = AsyncMock()
    smogon.requested_regulation = MagicMock(return_value=live_champions_code)
    smogon.get_usage_stats.return_value = {"data": {"Metagross-Mega": {"usage": .2}}, "_meta": meta}
    smogon.get_pokemon_usage.return_value = usage
    smogon.get_common_sets.return_value = {"pokemon": "Metagross-Mega", "_meta": meta}

    manager = TeamManager()
    mcp = FastMCP("no-mega")
    register_import_export_tools(mcp, api, manager)
    register_damage_tools(mcp, api)
    register_spread_tools(mcp, api)
    register_preparation_tools(mcp, api, smogon, manager)
    register_render_tools(mcp, api, None, manager)
    fns = {t.name: t.fn for t in mcp._tool_manager._tools.values()}

    def validated(name):  # benchmark dicts become models only through the MCP layer
        async def run(**args):
            out = await mcp.call_tool(name, args)
            return out[1] if isinstance(out, tuple) else json.loads(out[0].text)
        return run

    for name in ("verify_spread_benchmarks", "recommend_verified_spreads"):
        fns[name] = validated(name)
    try:
        yield fns
    finally:
        cfg.clear_session_override()


MATCHUP = dict(attacker_name="raichu-mega-y", defender_name="metagross-mega", move_name="thunderbolt",
               attacker_nature="timid", defender_nature="adamant", use_smogon_spreads=False)
SURVIVE = [{"kind": "survive", "opponent_paste": RAICHU, "move": "thunderbolt"}]

# tool -> arguments. The two export tools run after TEAM is imported.
CASES = {
    "export_team_to_paste": {},
    "export_pokemon_to_paste": {"slot": 1},
    "calculate_damage_output": dict(MATCHUP, attacker_sps="2/0/0/32/0/32", defender_sps="32/32/0/0/0/2",
                                    attacker_item="raichunite-y", defender_item="metagrossite"),
    "render_damage_calc": dict(MATCHUP, attacker_spread="2/0/0/32/0/32", defender_spread="32/32/0/0/0/2",
                               attacker_item="raichunite-y", defender_item="metagrossite"),
    "find_survival_evs": dict(attacker_name="raichu-mega-y", defender_name="metagross-mega", move_name="thunderbolt",
                              attacker_nature="timid", attacker_item="raichunite-y", defender_nature="adamant"),
    "design_spread_with_benchmarks": dict(
        pokemon_name="metagross-mega", nature="adamant", survive_pokemon="raichu-mega-y", survive_move="thunderbolt",
        survive_pokemon_ability="no-guard", survive_pokemon_item="raichunite-y", outspeed_pokemon="raichu-mega-y",
        outspeed_pokemon_evs=0, item="metagrossite", ability="tough-claws"),
    "suggest_spread": dict(pokemon_name="metagross-mega", role="offensive", item="metagrossite"),
    "optimize_bulk": dict(pokemon_name="metagross-mega", nature="adamant", item="metagrossite"),
    "verify_spread_benchmarks": dict(pokemon_paste=METAGROSS, benchmarks=SURVIVE),
    "recommend_verified_spreads": dict(pokemon_paste=METAGROSS, benchmarks=SURVIVE),
    "prepare_team": dict(team_paste=TEAM, meta_limit=1),
}


@pytest.mark.parametrize("tool", sorted(CASES))
async def test_tool_pastes_never_name_a_mega(tools, tool):
    if tool.startswith("export_"):
        imported = await tools["import_showdown_team"](paste=TEAM)
        assert "error" not in imported, imported
    result = await tools[tool](**CASES[tool])
    if isinstance(result, str):
        result = json.loads(result)
    pastes = paste_strings(result)
    assert pastes, f"{tool} returned no paste to check: {str(result)[:300]}"
    bad = [p for p in pastes if names_a_mega(p)]
    assert not bad, f"{tool} wrote a Mega form name:\n" + "\n--\n".join(bad)
