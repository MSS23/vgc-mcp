"""Spread tools compare natures by total points and apply the defender's Intimidate."""

import itertools
from unittest.mock import AsyncMock, MagicMock

import pytest

from vgc_mcp_core.calc.damage import calculate_damage
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats, Nature, StatPointSpread
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools import spread_champions as sch
from vgc_mcp_core.tools.build_helpers import build_pokemon
from vgc_mcp_core.tools.spread_benchmark_handlers import design_spread_with_benchmarks
from vgc_mcp_core.tools.spread_survival_handlers import (
    optimize_dual_survival_spread,
    optimize_multi_survival_spread,
)

_BASE = {
    "rillaboom": BaseStats(hp=100, attack=125, defense=90, special_attack=60, special_defense=70, speed=85),
    "incineroar": BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
    "sneasler": BaseStats(hp=80, attack=130, defense=60, special_attack=40, special_defense=80, speed=120),
    "milotic": BaseStats(hp=95, attack=60, defense=79, special_attack=100, special_defense=125, speed=81),
}
_TYPES = {"rillaboom": ["grass"], "incineroar": ["fire", "dark"], "sneasler": ["fighting", "poison"],
          "milotic": ["water"]}
_MOVES = {
    "flare-blitz": Move(name="flare-blitz", type="fire", category=MoveCategory.PHYSICAL, power=120, accuracy=100),
    "close-combat": Move(name="close-combat", type="fighting", category=MoveCategory.PHYSICAL, power=120,
                         accuracy=100),
    "ice-beam": Move(name="ice-beam", type="ice", category=MoveCategory.SPECIAL, power=90, accuracy=100),
}
FLARE = {"survive_pokemon": "incineroar", "survive_move": "flare-blitz", "survive_pokemon_ability": "blaze"}
CC = {"survive_pokemon": "sneasler", "survive_move": "close-combat", "survive_pokemon_ability": "unburden"}


@pytest.fixture
def api():
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda n, *a, **k: _BASE[n])
    api.get_pokemon_types = AsyncMock(side_effect=lambda n, *a, **k: _TYPES[n])
    api.get_pokemon_abilities = AsyncMock(side_effect=lambda n, *a, **k: {"incineroar": ["intimidate"]}.get(n, []))
    api.get_move = AsyncMock(side_effect=lambda n, *a, **k: _MOVES[n])
    return api


@pytest.fixture(params=["reg_md_champs", "reg_f"])
def regulation(request):
    cfg = get_regulation_config()
    cfg.set_session_regulation(request.param)
    yield request.param
    cfg.clear_session_override()


@pytest.fixture
def champions():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_md_champs")
    yield
    cfg.clear_session_override()


async def test_bulk_nature_is_the_cheapest(api, regulation):
    async def cost(nature):
        r = await design_spread_with_benchmarks(api, None, "rillaboom", nature=nature, **FLARE)
        return r, (r.get("minimum_investment") or {}).get("total", 9999)

    costs = {n.value: (await cost(n.value))[1] for n in Nature}
    auto, total = await cost(None)
    assert auto["nature"] == "impish"
    assert total == min(costs.values()) < costs["careful"]
    assert "fewest points" in auto["nature_selection_reasoning"]


async def test_offense_keeps_the_attack_nature(api, regulation):
    r = await design_spread_with_benchmarks(api, None, "rillaboom", prioritize="offense",
                                            survive_pokemon="milotic", survive_move="ice-beam",
                                            survive_pokemon_ability="competitive")
    assert r["nature"] == "adamant"


async def test_an_explicit_nature_is_kept(api, regulation):
    r = await design_spread_with_benchmarks(api, None, "rillaboom", nature="careful", **FLARE)
    assert r["nature"] == "careful" and "nature_comparison" not in r


@pytest.mark.parametrize("item,lives", [(None, True), ("white-herb", False), ("clear-amulet", False)])
async def test_champions_design_applies_intimidate(api, champions, item, lives):
    r = await design_spread_with_benchmarks(api, None, "incineroar", survive_pokemon_item=item, **CC)
    assert r["verified"] is lives
    if lives:
        assert r["benchmarks"]["survival"]["intimidate_stage"] == -1


async def test_champions_dual_and_multi_apply_intimidate(api, champions):
    async def dual(ability):
        return await optimize_dual_survival_spread(
            api, None, "incineroar", ability=ability, survive_hit1_attacker="sneasler",
            survive_hit1_move="close-combat", survive_hit1_ability="unburden",
            survive_hit2_attacker="milotic", survive_hit2_move="ice-beam")

    async def multi(ability):
        return await optimize_multi_survival_spread(api, None, "incineroar", ability=ability, threats=[
            {"attacker": "sneasler", "move": "close-combat", "ability": "unburden"},
            {"attacker": "milotic", "move": "ice-beam"},
            {"attacker": "rillaboom", "move": "flare-blitz"}])

    for run in (dual, multi):
        assert (await run("intimidate"))["verdict"] == "SUCCESS"
        assert (await run("blaze")).get("verdict") != "SUCCESS"


async def test_mainline_dual_picks_the_lowest_total(api):
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_f")

    async def run(nature):
        r = await optimize_dual_survival_spread(
            api, None, "rillaboom", nature=nature, survive_hit1_attacker="incineroar",
            survive_hit1_move="flare-blitz", survive_hit2_attacker="milotic", survive_hit2_move="ice-beam",
            outspeed_pokemon="incineroar", outspeed_pokemon_evs=252)
        return r

    try:
        assert (await run(None))["nature"] != "jolly"
    finally:
        cfg.clear_session_override()


@pytest.mark.parametrize("nature", [Nature.IMPISH, Nature.CAREFUL])
async def test_split_search_matches_the_full_grid(api, champions, nature):
    threats = [await sch._prepare_single_threat_build(api, None, a, m, "adamant", 32, "none", ability, None)
               for a, m, ability in (("incineroar", "flare-blitz", "blaze"), ("milotic", "ice-beam", "competitive"))]
    args = ("rillaboom", _BASE["rillaboom"], _TYPES["rillaboom"], nature)
    found = sch._find_champions_survival_allocation(*args, threats, None, "overgrow", None, 66)
    grid = range(0, 33)

    def lives(hp, df, sd):
        me = build_pokemon(name=args[0], base_stats=args[1], types=args[2], nature=nature, champions=True,
                           spread=StatPointSpread(hp=hp, defense=df, special_defense=sd), ability="overgrow")
        return all(calculate_damage(t["attacker"], me, t["move"], t["modifiers"]).survival_percent >= 93.75
                   for t in threats)

    assert found is not None
    total = found["total_sp"]
    assert lives(found["hp_sp"], found["def_sp"], found["spd_sp"])
    assert not any(lives(hp, df, total - 1 - hp - df) for hp, df in itertools.product(grid, grid)
                   if 0 <= total - 1 - hp - df <= 32)


async def test_champions_top_roll_can_still_ko(api, champions):
    result = await design_spread_with_benchmarks(api, None, "rillaboom", nature="careful", **FLARE)
    hit = result["benchmarks"]["survival"]
    assert hit["verified"] and hit["survival_pct"] == 93.75
    assert hit["max_percent"] > 100 and not hit["guaranteed_survival"]
    assert hit["hp_remaining"] == "0.0%"
    assert "93.75% survival" in result["headline"]
