"""Ground contact is side-specific. Doubles targeting is resolved before damage."""

from unittest.mock import AsyncMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.render_tools import register_render_tools
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.calc.damage import DamageModifiers, calculate_damage
from vgc_mcp_core.calc.outcomes import calculate_move_outcomes
from vgc_mcp_core.calc.priority import determine_turn_order, get_move_priority
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats, PokemonBuild
from vgc_mcp_core.tools.damage_handlers import calculate_damage_output


def mon(name="rillaboom", types=("Grass",), **kwargs):
    base = BaseStats(hp=100, attack=100, defense=100, special_attack=100, special_defense=100, speed=100)
    return PokemonBuild(name=name, types=list(types), base_stats=base, **kwargs)


PSYCHIC = DamageModifiers(terrain="psychic")
FAKE = Move(name="fake-out", type="Normal", category="physical", power=40)
FORCE = Move(name="expanding-force", type="Psychic", category="special", power=80)


@pytest.mark.parametrize("target,blocked", [
    (mon(), True),
    (mon("salamence", ["Dragon", "Flying"]), False),
    (mon(ability="Levitate"), False),
    (mon(item="Air Balloon"), False),
    (mon(item="Iron Ball", ability="Levitate"), True),
])
def test_terrain_blocks_only_priority_against_grounded_foes(target, blocked):
    hit = calculate_damage(mon(), target, FAKE, PSYCHIC)
    assert hit.defender_hp == 175
    assert (hit.max_damage == 0) == blocked
    assert ("Psychic Terrain" in hit.ko_chance) == blocked
    assert calculate_damage(mon(), target, FAKE.model_copy(update={"name": "tackle"}), PSYCHIC).min_damage > 0


def test_grounding_overrides_and_tera():
    flying = mon("salamence", ["Flying", "Dragon"])
    assert calculate_damage(mon(), flying, FAKE, DamageModifiers(terrain="psychic", defender_grounded=True)).max_damage == 0
    assert calculate_damage(mon(), mon(), FAKE, DamageModifiers(terrain="psychic", defender_grounded=False)).min_damage > 0
    mist = DamageModifiers(terrain="misty")
    dragon = Move(name="draco-meteor", type="Dragon", category="special", power=130)
    assert calculate_damage(mon(), flying, dragon, mist).rolls == calculate_damage(mon(), flying, dragon).rolls
    assert calculate_damage(mon(), mon(), dragon, mist).details["base_power"] == 65
    tera = DamageModifiers.from_scenario(terrain="psychic", defender_tera_type="Fire")
    assert calculate_damage(mon(), flying, FAKE, tera).max_damage == 0
    tera = DamageModifiers.from_scenario(terrain="psychic", defender_tera_type="Flying")
    assert calculate_damage(mon(), mon(), FAKE, tera).min_damage > 0


def test_lightning_rod_direct_target_retains_real_hp():
    electric = Move(name="thunderbolt", type="Electric", category="special", power=90)
    raichu = mon("raichu", ["Electric"], ability="Lightning Rod")
    result = calculate_damage(mon(), raichu, electric)
    assert result.max_damage == 0 and result.defender_hp == 175
    assert result.details["immunity_ability"] == "lightning-rod"
    assert calculate_damage(mon(ability="Mold Breaker"), raichu, electric).min_damage > 0


def test_expanding_force_grounded_spread_single_and_parental_bond():
    # Equal level-50 stats, no STAB. 80 * 1.5 * 1.3 = 156 BP. 70 base damage.
    single = DamageModifiers(terrain="psychic", multiple_targets=False)
    a, d = mon(), mon()
    assert calculate_damage(a, d, FORCE, PSYCHIC).max_damage == 52
    assert calculate_damage(a, d, FORCE, single).max_damage == 70
    assert calculate_damage(a, d, FORCE, DamageModifiers(terrain="psychic", is_doubles=False)).max_damage == 70
    assert calculate_damage(mon(ability="Levitate"), d, FORCE, PSYCHIC).max_damage == 37
    airborne = DamageModifiers(terrain="psychic", multiple_targets=True, attacker_grounded=False)
    assert calculate_damage(a, d, FORCE, airborne).max_damage == 37
    assert not calculate_move_outcomes(mon(ability="Parental Bond"), d, FORCE, PSYCHIC).parental_bond
    assert calculate_move_outcomes(mon(ability="Parental Bond"), d, FORCE, single).parental_bond


def test_grassy_terrain_checks_both_sides_independently():
    glide = Move(name="grassy-glide", type="Grass", category="physical", power=55, priority=1)
    assert calculate_damage(mon(), mon(), glide, PSYCHIC).min_damage > 0
    assert get_move_priority("Grassy Glide", terrain="grassy", grounded=False) == 0
    assert get_move_priority("Parting Shot", "Prankster") == get_move_priority("Encore", "Prankster") == 1
    order = determine_turn_order("A", "Grassy Glide", 100, "B", "Grassy Glide", 120,
                                 terrain="grassy", pokemon2_grounded=False)
    assert (order.pokemon1_priority, order.pokemon2_priority, order.first_mover) == (1, 0, "A")
    grass = DamageModifiers(terrain="grassy")
    for name in ("earthquake", "bulldoze", "magnitude", "high-horsepower"):
        move = Move(name=name, type="Ground", category="physical", power=100)
        result = calculate_damage(mon(), mon(), move, grass)
        assert result.details["base_power"] == (100 if name == "high-horsepower" else 50)


async def test_damage_output_and_card_terrain_defaults(team_manager):
    api = AsyncMock(spec=PokeAPIClient)
    api.get_base_stats.return_value = mon().base_stats
    api.get_pokemon_types.return_value = ["Grass"]
    api.get_pokemon_abilities.return_value = []
    api.get_move.return_value = FORCE
    args = dict(attacker_name="indeedee", defender_name="rillaboom", move_name="expanding-force",
                terrain="psychic", use_smogon_spreads=False, attacker_nature="serious", defender_nature="serious")
    auto = await calculate_damage_output(api, None, **args)
    single = await calculate_damage_output(api, None, **args, is_spread=False)
    assert auto["is_spread"] and not single["is_spread"]
    assert auto["damage"]["max"] < single["damage"]["max"]
    mcp = FastMCP("test")
    register_render_tools(mcp, api, None, team_manager)
    render = mcp._tool_manager._tools["render_damage_calc"].fn
    card = (await render(**args)).structuredContent
    assert card["move"]["is_spread"] and card["inputs"]["is_spread"] is None
    api.get_move.return_value = FAKE
    args.update(move_name="fake-out", attacker_name="incineroar")
    blocked = (await render(**args)).structuredContent
    assert all(v["max_damage"] == 0 and "Psychic Terrain" in v["blocked_reason"] for v in blocked["variants"])
    assert "Psychic Terrain" in blocked["headline"]
    localized = (await render(**args, lang="es")).structuredContent
    assert all("Campo Psíquico" in v["ko_local"] and "Campo Psíquico" in v["headline_local"]
               for v in localized["variants"])
