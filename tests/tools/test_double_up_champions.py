"""Full-profile double targets use the same Champions stats and rolls as Spread Lab."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.damage_tools import register_damage_tools
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config

FIELDS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
BASES = {
    "incineroar": (95, 115, 90, 80, 90, 60),
    "sneasler": (80, 130, 60, 40, 80, 120),
    "rillaboom": (100, 125, 90, 60, 70, 85),
    "milotic": (95, 60, 79, 100, 125, 81),
}
TYPES = {"incineroar": ["fire", "dark"], "sneasler": ["fighting", "poison"], "rillaboom": ["grass"],
         "milotic": ["water"]}
SETS = {
    "incineroar": ("18/0/23/0/1/24", "jolly", "chople-berry", "intimidate"),
    "sneasler": ("2/32/0/0/0/32", "adamant", "white-herb", "unburden"),
    "rillaboom": ("32/32/0/0/0/2", "adamant", "miracle-seed", "grassy-surge"),
}
INPUTS = dict(defender_name="incineroar", attacker1_name="sneasler", move1_name="close-combat",
              attacker2_name="rillaboom", move2_name="wood-hammer", terrain="grassy")
ROLES = ("defender", "attacker1", "attacker2")
CUSTOM = {f"{role}_{param}": value for role, fields in zip(ROLES, SETS.values())
          for param, value in zip(("sps", "nature", "item", "ability"), fields)}


@pytest.fixture
def server(monkeypatch):
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_mc_champs")
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda name: BaseStats(**dict(zip(FIELDS, BASES[name]))))
    api.get_pokemon_types = AsyncMock(side_effect=TYPES.__getitem__)
    def move(name, **kwargs):
        if name == "scald":
            return Move(name=name, type="water", category="special", power=80)
        return Move(name=name, type="fighting" if name == "close-combat" else "grass", category="physical", power=120)

    api.get_move = AsyncMock(side_effect=move)

    def usage(name):
        sps, nature, item, ability = SETS[name]
        spread = dict(sps=dict(zip(FIELDS, map(int, sps.split("/")))), format_system="champions", nature=nature)
        return dict(spreads=[spread], items={item: 100}, abilities={ability: 100}, _meta={"month": "2026-11"})

    smogon = MagicMock()
    smogon.get_pokemon_usage = AsyncMock(side_effect=usage)
    server = FastMCP("double-up")
    from vgc_mcp_core.tools import damage_handlers

    monkeypatch.setattr(damage_handlers, "_smogon_client", None)
    register_damage_tools(server, api, smogon)
    try:
        yield server
    finally:
        cfg.clear_session_override()


@pytest.fixture
def tool(server):
    return server._tool_manager._tools["survive_double_up"].fn


@pytest.mark.parametrize("item,boost", [("leftovers", 2), ("white-herb", 2), ("clear-amulet", 0)])
async def test_competitive_matches_single_damage_tool(tool, server, item, boost):
    milotic = dict(attacker1_name="milotic", attacker1_sps="32/0/0/32/0/2",
                   attacker1_ability="competitive", attacker1_item=item, attacker1_nature="modest")
    pair = await tool(**(INPUTS | CUSTOM | milotic | {"move1_name": "scald"}), use_smogon_spreads=False)
    single = await server._tool_manager._tools["calculate_damage_output"].fn(
        move_name="scald", terrain="grassy", apply_defender_intimidate=True, use_smogon_spreads=False,
        **{k.replace("attacker1", "attacker"): v for k, v in milotic.items()},
        **{k: v for k, v in (INPUTS | CUSTOM).items() if k.startswith("defender_")},
    )
    assert pair["attacks"][0]["attack_stage"] == boost
    assert pair["attacks"][0]["damage_max"] == max(single["all_rolls"])
    assert pair["attacks"][1]["attack_stage"] == -1


@pytest.mark.parametrize("common", [True, False])
async def test_full_profile_uses_all_three_sp_spreads(tool, common):
    result = await tool(**INPUTS, use_smogon_spreads=common, **({} if common else CUSTOM))
    assert result["defender_hp"] == 188
    assert [hit["damage_max"] for hit in result["attacks"]] == [121, 60]
    assert result["hp_remaining"]["min"] == 7
    assert result["roll_pairs_survived"] == result["roll_pairs_total"] == 256
    assert result["survival_chance"] == "100.0%"
    assert result["defender_spread"]["hp_sps"] == 18
    assert "hp_evs" not in result["defender_spread"]
    for role, (spread, *_) in zip(ROLES, SETS.values()):
        assert f"{spread} SP" in result["spreads_used"][role]
    assert "SPs: 18 HP / 23 Def / 1 SpD / 24 Spe" in result["showdown_paste"]
    assert result["data_source"] == ({"month": "2026-11"} if common else None)


async def test_faster_spread_loses_two_pairs_after_chip(tool):
    faster = dict(CUSTOM, defender_sps="16/0/23/0/1/26")
    result = await tool(**INPUTS, **faster, prior_damage=5, use_smogon_spreads=False)
    assert result["defender_hp"] == 186
    assert result["roll_pairs_survived"] == 254
    assert result["survival_chance"] == "99.22%"
    assert result["verdict"] == "MIGHT SURVIVE"
    assert result["survives_min_roll"] and not result["survives_max_roll"]


@pytest.mark.parametrize("changes", [
    {"attacker1_sps": "0/33/0/0/0/0"},
    {"attacker2_sps": "32/32/0/0/0/3"},
    {"defender_sps": "18/23/24"},
    {"defender_sps": ""},
    {"defender_hp_evs": 12},
    {"defender_tera_type": "ghost"},
    {"prior_damage": 188},
    {"defender_ability": "stamina"},
])
async def test_invalid_spreads_or_unsupported_interactions_are_actionable(tool, changes):
    result = await tool(**INPUTS, **(CUSTOM | changes), use_smogon_spreads=False)
    assert not result["success"] and result["error"] == "invalid_parameter"


async def test_mainline_keeps_evs_and_rejects_sps(tool):
    get_regulation_config().set_session_regulation("reg_h")
    rejected = await tool(**INPUTS, **CUSTOM, use_smogon_spreads=False)
    assert rejected["error"] == "invalid_parameter"
    custom = {k: v for k, v in CUSTOM.items() if not k.endswith("_sps")}
    result = await tool(**INPUTS, **custom, use_smogon_spreads=False, defender_hp_evs=140,
                        defender_def_evs=180, defender_spd_evs=4, attacker1_atk_evs=252, attacker2_atk_evs=252)
    assert result["format_system"] == "mainline"
    assert result["defender_hp"] == 188
    assert result["defender_spread"]["hp_evs"] == 140
    assert "EVs: 140 HP / 180 Def / 4 SpD" in result["showdown_paste"]
    assert [hit["damage_max"] for hit in result["attacks"]] == [121, 60]


async def test_champions_partial_ev_override_keeps_unmodified_sps(tool):
    result = await tool(**INPUTS, defender_hp_evs=124)
    assert result["defender_hp"] == 186
    assert "16/0/23/0/1/24 SP" in result["spreads_used"]["defender"]
