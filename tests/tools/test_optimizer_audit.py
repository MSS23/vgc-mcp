"""User-facing optimizer invariants: legal budgets and honest stat preservation."""

from unittest.mock import AsyncMock

import pytest

from tests.tools.test_meta_data_tools import _limitless, _pokeapi, _smogon, _tools
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats, Nature, get_nature_modifier
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools import meta_spread_handlers as meta
from vgc_mcp_core.tools.spread_champions import _prepare_single_threat_build
from vgc_mcp_core.tools.spread_handlers import suggest_nature_optimization


@pytest.fixture
def champions():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_md_champs")
    yield
    cfg.clear_session_override()


async def test_meta_reserves_speed_before_searching_bulk(champions, monkeypatch):
    _limitless()
    original = meta._find_champions_survival_allocation
    seen = []

    def checked(*args, **kwargs):
        budget = args[8]
        speed = kwargs["speed_sps"]
        seen.append(speed)
        assert budget + speed == 66
        return original(*args, **kwargs)

    monkeypatch.setattr(meta, "_find_champions_survival_allocation", checked)
    api = _pokeapi()
    original_stats = api.get_base_stats.side_effect

    async def slower(name):
        stats = await original_stats(name)
        return stats.model_copy(update={"speed": 85}) if name == "sneasler" else stats

    api.get_base_stats.side_effect = slower
    result = await _tools(_smogon(set()), api)["optimise_spread_vs_meta"](
        pokemon="sneasler", nature="jolly", item="Choice Scarf", top_n=3)
    assert "error" not in result, result
    assert any(seen)
    assert sum(result["recommended_sps"].values()) == 66
    assert min(result["recommended_sps"].values()) >= 0


async def test_meta_compares_natures_and_keeps_explicit_choice(champions, monkeypatch):
    _limitless()
    tool = _tools(_smogon(set()), _pokeapi())["optimise_spread_vs_meta"]
    threat = AsyncMock(wraps=meta._threat)
    monkeypatch.setattr(meta, "_threat", threat)
    result = await tool(pokemon="sneasler", item="Choice Scarf", top_n=3)
    comparison = result["nature_comparison"]
    assert threat.await_count == len(result["opponents"]) == 3
    assert result["covered_count"] == max(r["final_covered_count"] for r in comparison)
    assert len(comparison) == 4
    assert (result["benchmark_coverage_count"], -result["minimum_investment"]["total"]) == max(
        (r["covered_count"], -r["minimum_points"]) for r in comparison if r["final_covered_count"] == result["covered_count"])
    explicit = await tool(pokemon="sneasler", nature="careful", top_n=1)
    assert explicit["nature"] == "Careful"
    assert "nature_comparison" not in explicit


@pytest.mark.parametrize("reg,points", [("reg_md_champs", 32), ("reg_f", 252)])
@pytest.mark.parametrize("moves", [None, ["tackle"]])
async def test_nature_savings_never_reduce_stats(reg, points, moves):
    cfg = get_regulation_config()
    cfg.set_session_regulation(reg)
    api = AsyncMock()
    api.get_base_stats.return_value = BaseStats(
        hp=80, attack=135, defense=80, special_attack=135, special_defense=80, speed=100)
    api.get_pokemon_types.return_value = ["normal"]
    try:
        for nature in Nature:
            result = await suggest_nature_optimization(
                api, "testmon", nature.value, atk_evs=points, spa_evs=points, moves=moves)
            if result.get("optimization_found"):
                assert all(result["suggested_stats"][s] >= value
                           for s, value in result["current_stats"].items()), result
    finally:
        cfg.clear_session_override()


async def test_champions_threat_preserves_full_spread_and_body_press(champions):
    api = _pokeapi()
    api.get_move = AsyncMock(return_value=Move(
        name="body-press", type="fighting", category="physical", power=80, accuracy=100))
    spec = await _prepare_single_threat_build(
        api, None, "incineroar", "body-press", "impish", "32/0/32/0/2/0", "none", "blaze", None)
    assert spec["attacker"].sps.model_dump() == {
        "hp": 32, "attack": 0, "defense": 32, "special_attack": 0, "special_defense": 2, "speed": 0}
    assert spec["sps"] == 32
    scalar = await _prepare_single_threat_build(
        api, None, "incineroar", "body-press", "impish", 32, "none", "blaze", None)
    assert scalar["attacker"].sps.defense == 32
    for spread in ({"hp": 32, "def": 32, "spd": 2}, "252/0/252/0/4/0"):
        explicit = await _prepare_single_threat_build(
            api, None, "incineroar", "body-press", "impish", spread, "none", "blaze", None)
        assert explicit["attacker"].sps.defense == 32
        assert explicit["attacker"].sps.hp == 32


async def test_sp_nature_search_matches_independent_integer_oracle(champions):
    api = AsyncMock()
    base = BaseStats(hp=80, attack=30, defense=150, special_attack=100, special_defense=90, speed=60)
    api.get_base_stats.return_value = base
    api.get_pokemon_types.return_value = ["normal"]
    result = await suggest_nature_optimization(api, "testmon", "serious", def_evs=32)
    targets = {stat: value + 20 + (32 if stat == "defense" else 0)
               for stat, value in base.model_dump().items() if stat != "hp"}
    costs = []
    for nature in Nature:
        allocation = []
        for stat, target in targets.items():
            modifier = round(get_nature_modifier(nature, stat) * 10)
            needed = next((sp for sp in range(33) if (getattr(base, stat) + sp + 20) * modifier // 10 >= target), None)
            if needed is None:
                break
            allocation.append(needed)
        else:
            costs.append(sum(allocation))
    assert result["optimization_found"]
    assert result["suggested_total_sps"] == min(costs)
    assert all(result["suggested_stats"][stat] >= value for stat, value in targets.items())


async def test_champions_threat_hyphenates_smogon_item_and_ability(champions, monkeypatch):
    from vgc_mcp_core.formats.showdown import pokemon_build_to_showdown
    from vgc_mcp_core.tools import spread_common

    async def sourced(*args, **kwargs):
        return {"nature": "adamant", "sps": None, "evs": None, "item": "choicescarf", "ability": "roughskin"}

    monkeypatch.setattr(spread_common, "_get_common_spread", sourced)
    api = _pokeapi()
    api.get_move = AsyncMock(return_value=Move(
        name="earthquake", type="ground", category="physical", power=100, accuracy=100))
    spec = await _prepare_single_threat_build(api, None, "garchomp", "earthquake", None, None, None, None, None)
    assert (spec["item"], spec["ability"]) == ("choice-scarf", "rough-skin")
    paste = pokemon_build_to_showdown(spec["attacker"])
    assert "@ Choice Scarf" in paste and "Ability: Rough Skin" in paste
