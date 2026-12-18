"""Weight-based moves in the calc paths outside calculate_damage_output.

Each tool family must fetch the weights (attach_weights) before its damage
call, or Low Kick reads as "N/A (weight unavailable)" / 0 damage.
"""

import asyncio
import json
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.breakpoint_tools import register_breakpoint_tools
from vgc_mcp.tools.damage_tools import register_damage_tools
from vgc_mcp.tools.delta_tools import register_delta_tools
from vgc_mcp.tools.matchup_tools import register_matchup_tools
from vgc_mcp.tools.multicalc_tools import register_multicalc_tools
from vgc_mcp.tools.team_matchup_tools import register_team_matchup_tools
from vgc_mcp.tools.tournament_tools import register_tournament_tools
from vgc_mcp_core.calc.matchup import create_threat_pokemon
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.team.manager import TeamManager

_STATS = BaseStats(
    hp=91, attack=134, defense=95, special_attack=100, special_defense=100, speed=80,
)
# Kingambit weighs 120 kg: Low Kick into it is 100 BP.
_WEIGHTS_KG = {"dragonite": 210.0, "kingambit": 120.0}


def _api(weights=_WEIGHTS_KG):
    """Fake PokeAPI: every species has Dragonite's stats, every move is Low Kick.

    Kingambit is Dark/Steel (4x weak), everything else Fighting (STAB)."""
    api = MagicMock()
    api.get_base_stats = AsyncMock(return_value=_STATS)
    api.get_pokemon_types = AsyncMock(
        side_effect=lambda n, *a, **k: ["dark", "steel"] if n == "kingambit" else ["fighting"]
    )
    api.get_pokemon_abilities = AsyncMock(return_value=["inner-focus"])
    api.get_weight_kg = AsyncMock(side_effect=lambda n, *a, **k: weights.get(n))
    api.get_move = AsyncMock(return_value=Move(
        name="low-kick", type="Fighting", category=MoveCategory.PHYSICAL,
        power=None, accuracy=100, pp=20, makes_contact=True,
    ))
    return api


def _tools(register, *args, **kwargs):
    mcp = FastMCP("test")
    captured = {}
    orig = mcp.tool

    def patched(*a, **k):
        decorator = orig(*a, **k)

        def wrap(fn):
            captured[fn.__name__] = fn
            return decorator(fn)

        return wrap

    mcp.tool = patched
    register(mcp, *args, **kwargs)
    return captured


def _matrix_cell(weights):
    tools = _tools(register_multicalc_tools, _api(weights), None)
    res = asyncio.run(tools["calculate_team_coverage_matrix"](
        team_pokemon=[{"name": "dragonite", "move": "low-kick"}],
        meta_threats=["kingambit"],
        use_smogon_spreads=False,
    ))
    assert "error" not in res
    return res["coverage_matrix"][0][0]


def test_coverage_matrix_low_kick_gets_real_damage():
    """4x STAB 100 BP Low Kick is a KO verdict, not a 0-damage "Resists"."""
    cell = _matrix_cell(_WEIGHTS_KG)
    assert "KO" in cell
    assert "weight unavailable" not in cell
    assert _matrix_cell({}) != cell


def test_ko_breakpoint_low_kick_is_achievable():
    """4x-weak-free neutral hit: only reachable when Low Kick has a power."""
    api = _api()
    tools = _tools(register_breakpoint_tools, api, None)
    res = asyncio.run(tools["find_breakpoint"](
        pokemon_name="dragonite", benchmark_type="ko",
        target_pokemon="kingambit", target_move="low-kick",
    ))
    assert res.get("success") is True
    assert any(o["achievable"] for o in res["options"])
    api.get_weight_kg.assert_any_await("kingambit")


def test_survival_breakpoint_low_kick_uses_defender_weight():
    """Without the weight every roll is 0 and 0 investment 'survives'."""
    api = _api()
    tools = _tools(register_breakpoint_tools, api, None)
    res = asyncio.run(tools["find_breakpoint"](
        pokemon_name="kingambit", benchmark_type="survive",
        target_pokemon="dragonite", target_move="low-kick",
    ))
    api.get_weight_kg.assert_any_await("kingambit")
    first = res["options"][0]
    assert not (first["achievable"] and first.get("sp_cost", first.get("ev_cost")) == 0)


def test_delta_low_kick_from_threat_has_damage():
    tools = _tools(register_delta_tools, _api(), None)
    res = asyncio.run(tools["compare_build_changes"](
        pokemon_name="kingambit",
        before={"nature": "adamant"},
        after={"nature": "impish"},
        threats=["dragonite"],
        threat_moves={"dragonite": "low-kick"},
        as_attacker=False,
    ))
    text = json.dumps(res)
    assert "error" not in text.lower()
    assert "weight unavailable" not in text
    assert res["deltas"][0]["before"]["min_pct"] > 0


def test_team_matchup_fetches_team_weights_for_threat_low_kick():
    """Kingambit's threat set carries Low Kick; its power is the team member's weight."""
    api = _api()
    manager = MagicMock()
    manager.get_pokemon_by_name = MagicMock(return_value=None)
    tools = _tools(register_team_matchup_tools, api, None, manager)
    res = asyncio.run(tools["analyze_team_matchup"](
        team_pokemon=["dragonite", "garchomp", "pelipper", "sneasler", "gengar", "milotic"],
        vs_meta=True, format="reg_h",
    ))
    assert "error" not in res
    assert api.get_weight_kg.await_count == 6


def test_paste_bulk_keeps_threat_low_kick_row():
    """PokeAPI power is null for Low Kick: the row used to be dropped."""
    smogon = MagicMock()
    smogon.get_usage_stats = AsyncMock(return_value={"data": {"dragonite": {"usage": 0.5}}})
    smogon.get_pokemon_usage = AsyncMock(return_value={
        "moves": {"low-kick": 60.0}, "abilities": {"inner-focus": 100.0}, "items": {},
        "spreads": [{"nature": "adamant", "evs": {"attack": 252}}],
    })
    tools = _tools(register_tournament_tools, MagicMock(), _api(), smogon)
    res = asyncio.run(tools["analyze_paste_bulk"](
        pokemon_paste="Kingambit @ Leftovers\nAbility: Defiant\nEVs: 252 HP\nAdamant Nature\n- Protect",
        top_threats=3,
    ))
    text = json.dumps(res)
    assert "low-kick" in text
    assert "weight unavailable" not in text
    assert '"min_pct": 0' not in text


def test_transparent_output_formats_resolved_ability():
    """Raichu-Mega-Y with no ability given resolves to No Guard, shown formatted."""
    api = _api()
    api.get_move = AsyncMock(return_value=Move(
        name="thunderbolt", type="Electric", category=MoveCategory.SPECIAL,
        power=90, accuracy=100, pp=15,
    ))
    res = asyncio.run(_tools(register_damage_tools, api, smogon=None)["calculate_damage_output"](
        attacker_name="raichu-mega-y", defender_name="dragonite",
        move_name="thunderbolt", use_smogon_spreads=False,
    ))
    assert "error" not in res
    assert "**Ability:** No Guard" in res["transparent_output"]
    assert "no-guard" not in res["transparent_output"]
    assert res["attacker_ability"] == "no-guard"


def test_paste_bulk_warns_when_a_weight_is_missing():
    """No weight: the Low Kick row is skipped with a warning, never 0-0% 'Survives'."""
    smogon = MagicMock()
    smogon.get_usage_stats = AsyncMock(return_value={"data": {"dragonite": {"usage": 0.5}}})
    smogon.get_pokemon_usage = AsyncMock(return_value={
        "moves": {"low-kick": 60.0}, "abilities": {"inner-focus": 100.0}, "items": {},
        "spreads": [{"nature": "adamant", "evs": {"attack": 252}}],
    })
    tools = _tools(register_tournament_tools, MagicMock(), _api({}), smogon)
    res = asyncio.run(tools["analyze_paste_bulk"](
        pokemon_paste="Kingambit @ Leftovers\nAbility: Defiant\nEVs: 252 HP\nAdamant Nature\n- Protect",
        top_threats=3,
    ))
    assert res.get("success") is True
    assert '"min_pct": 0' not in json.dumps(res)
    assert "0-0%" not in res["formatted_report"]
    assert any("low-kick" in w and "weight" in w for w in res["warnings"])
    assert "weight" in res["formatted_report"]


@pytest.mark.parametrize("me, target, benchmark", [
    ("dragonite", "kingambit", "ko"), ("kingambit", "dragonite", "survive"),
])
def test_breakpoint_errors_when_a_weight_is_missing(me, target, benchmark):
    """No weight: a structured error, not 'not achievable' or 0 investment."""
    tools = _tools(register_breakpoint_tools, _api({}), None)
    res = asyncio.run(tools["find_breakpoint"](
        pokemon_name=me, benchmark_type=benchmark,
        target_pokemon=target, target_move="low-kick",
    ))
    assert res.get("success") is False
    assert "weight" in json.dumps(res).lower()
    assert "options" not in res


def test_display_keeps_apostrophe_lowercase():
    from vgc_mcp_core.tools.damage_handlers import _display

    assert _display("Dragon's Maw") == "Dragon's Maw"
    assert _display("flutter-mane") == "Flutter Mane"


if __name__ == "__main__":
    pytest.main([__file__, "-q"])


@pytest.mark.parametrize("tool", ["analyze_matchup", "find_threats_to_team", "full_matchup_report"])
def test_matchup_tools_fetch_team_weights(tool):
    """Kingambit's threat set carries Low Kick; its power is the team member's weight."""
    manager = TeamManager()
    manager.add_pokemon(create_threat_pokemon("kingambit"))
    api = _api()
    tools = _tools(register_matchup_tools, manager, api)
    args = {"threat_name": "kingambit"} if tool == "analyze_matchup" else {}
    res = asyncio.run(tools[tool](**args))
    assert "error" not in res
    assert manager.team.pokemon[0].weight_kg == 120.0
