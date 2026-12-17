"""White Herb and Clear Amulet cancel the defender's Intimidate in every tool that applies it."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools import breakpoint_tools, delta_tools, multicalc_tools
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools import damage_handlers as dh
from vgc_mcp_core.tools.spread_benchmark_handlers import design_spread_with_benchmarks
from vgc_mcp_core.tools.spread_survival_handlers import (
    optimize_dual_survival_spread,
    optimize_multi_survival_spread,
)

_BASE = {
    "garchomp": BaseStats(hp=108, attack=130, defense=95, special_attack=80, special_defense=85, speed=102),
    "incineroar": BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
}
_TYPES = {"garchomp": ["dragon", "ground"], "incineroar": ["fire", "dark"]}
_MOVE = Move(name="dragon-claw", type="dragon", category=MoveCategory.PHYSICAL, power=80, accuracy=100)
STRONG = _MOVE.model_copy(update={"type": "ground"})  # super effective, so the drop changes the KO verdict
ATK = {"nature": "adamant", "evs": {"attack": 252}, "ability": "rough-skin"}


@pytest.fixture(autouse=True)
def mainline_session():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_h")
    yield
    cfg.clear_session_override()


@pytest.fixture
def api():
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda n, *a, **k: _BASE[n])
    api.get_pokemon_types = AsyncMock(side_effect=lambda n, *a, **k: _TYPES[n])
    api.get_pokemon_abilities = AsyncMock(return_value=["rough-skin"])
    api.get_move = AsyncMock(return_value=_MOVE)
    return api


def _tool(register, api, name):
    mcp = FastMCP("test")
    register(mcp, api)
    return mcp._tool_manager._tools[name].fn


def _handler(fn, **extra):
    async def run(api, item, ability, monkeypatch):
        return await fn(api, None, attacker_name="garchomp", defender_name="incineroar", move_name="dragon-claw",
                        attacker_nature="adamant", attacker_item=item, attacker_ability="rough-skin",
                        defender_ability=ability, use_smogon_spreads=False, **extra)
    return run


async def _double_up(api, item, ability, monkeypatch):
    hits = {f"{k}{i}{rest}": v for i in (1, 2) for (k, rest), v in {
        ("attacker", "_name"): "garchomp", ("move", "_name"): "dragon-claw", ("attacker", "_nature"): "adamant",
        ("attacker", "_item"): item, ("attacker", "_ability"): "rough-skin"}.items()}
    return await dh.survive_double_up(api, None, defender_name="incineroar", defender_ability=ability,
                                      use_smogon_spreads=False, **hits)


async def _breakpoint(api, item, ability, monkeypatch):
    async def own_ability(name, user_override=None, **kwargs):
        return (user_override or ability), "test"
    monkeypatch.setattr(breakpoint_tools, "resolve_ability", own_ability)
    api.get_move = AsyncMock(return_value=STRONG)
    return await _tool(breakpoint_tools.register_breakpoint_tools, api, "find_breakpoint")(
        pokemon_name="incineroar", benchmark_type="survive", target_pokemon="garchomp", target_move="dragon-claw",
        target_spread_overrides={**ATK, "item": item})


async def _offensive_coverage(api, item, ability, monkeypatch):
    api.get_pokemon_abilities = AsyncMock(return_value=[ability])
    return await _tool(multicalc_tools.register_multicalc_tools, api, "calculate_offensive_coverage")(
        attacker_name="garchomp", attacker_move="dragon-claw", defender_names=["incineroar"],
        attacker_nature="adamant", attacker_evs=ATK["evs"], attacker_item=item, attacker_ability="rough-skin")


async def _defensive_threats(api, item, ability, monkeypatch):
    return await _tool(multicalc_tools.register_multicalc_tools, api, "calculate_defensive_threats")(
        defender_name="incineroar", defender_nature="careful", defender_evs={"hp": 252}, defender_ability=ability,
        attacker_configs=[{"name": "garchomp", "move": "dragon-claw", "item": item, **ATK}])


async def _team_matrix(api, item, ability, monkeypatch):
    api.get_move = AsyncMock(return_value=STRONG)
    api.get_pokemon_abilities = AsyncMock(return_value=[ability])
    return await _tool(multicalc_tools.register_multicalc_tools, api, "calculate_team_coverage_matrix")(
        team_pokemon=[{"name": "garchomp", "move": "dragon-claw", "item": item, **ATK}], meta_threats=["incineroar"])


async def _build_changes(api, item, ability, monkeypatch):
    async def spread(smogon, name):
        return {**ATK, "item": item}
    monkeypatch.setattr(delta_tools, "get_common_spread", spread)
    build = {"nature": "careful", "ability": ability, "evs": {"hp": 252}}
    return await _tool(delta_tools.register_delta_tools, api, "compare_build_changes")(
        pokemon_name="incineroar", before=build, after={**build, "evs": {"hp": 252, "defense": 100}},
        threats=["garchomp"], threat_moves={"garchomp": "dragon-claw"}, as_attacker=False)


async def _benchmark_spread(api, item, ability, monkeypatch):
    return await design_spread_with_benchmarks(
        api, None, "incineroar", nature="careful", survive_pokemon="garchomp", survive_move="dragon-claw",
        survive_pokemon_ability="rough-skin", survive_pokemon_item=item, ability=ability)


async def _dual_survival(api, item, ability, monkeypatch):
    hits = {f"survive_hit{i}_{k}": v for i in (1, 2) for k, v in
            {"nature": "adamant", "evs": 252, "item": item, "ability": "rough-skin"}.items()}
    return await optimize_dual_survival_spread(
        api, None, "incineroar", survive_hit1_attacker="garchomp", survive_hit1_move="dragon-claw",
        survive_hit2_attacker="garchomp", survive_hit2_move="dragon-claw", nature="careful", ability=ability, **hits)


async def _multi_survival(api, item, ability, monkeypatch):
    threat = {"attacker": "garchomp", "move": "dragon-claw", "nature": "adamant", "evs": 252, "item": item,
              "ability": "rough-skin"}
    return await optimize_multi_survival_spread(
        api, None, "incineroar", threats=[threat] * 3, nature="careful", ability=ability)


def numbers(value):
    """Every number and damage string in a response, so labels, item names and run time don't matter."""
    if isinstance(value, dict):
        return [n for k, v in value.items() if "ability" not in k and k != "time_ms" for n in numbers(v)]
    if isinstance(value, (list, tuple)):
        return [n for v in value for n in numbers(v)]
    if isinstance(value, str):
        return [value] if "%" in value and len(value) < 24 else []
    return [value] if isinstance(value, (int, float)) and not isinstance(value, bool) else []


@pytest.mark.parametrize("run", [
    _handler(dh.find_survival_evs), _handler(dh.survive_multiple_hits), _handler(dh.find_bulk_to_survive_hits),
    _double_up, _breakpoint, _offensive_coverage, _defensive_threats, _team_matrix, _build_changes,
    _benchmark_spread, _dual_survival, _multi_survival,
], ids=["survival_evs", "multiple_hits", "bulk_to_survive_hits", "double_up", "breakpoint", "offensive_coverage",
        "defensive_threats", "team_matrix", "build_changes", "benchmark_spread", "dual_survival",
        "multi_survival"])
async def test_item_cancels_intimidate(run, api, monkeypatch):
    async def result(item, ability):
        out = await run(api, item, ability, monkeypatch)
        assert "error" not in out, out
        return numbers(out)

    no_drop = await result("sitrus-berry", "blaze")
    assert await result("sitrus-berry", "intimidate") != no_drop  # the drop is visible in this tool
    for item in ("white-herb", "clear-amulet"):
        assert await result(item, "intimidate") == no_drop, item
