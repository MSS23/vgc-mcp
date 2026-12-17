"""Weight-based moves (Low Kick, Grass Knot, Heavy Slam, Heat Crash).

PokeAPI lists their power as null, which used to read as a status move and
return 0 damage. The power now comes from the Pokemon weights.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.damage_tools import register_damage_tools
from vgc_mcp_core.models.move import Move, MoveCategory, weight_move_power
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config

_BASE_STATS = {
    "dragonite": BaseStats(
        hp=91, attack=134, defense=95,
        special_attack=100, special_defense=100, speed=80,
    ),
    "archaludon": BaseStats(
        hp=90, attack=105, defense=130,
        special_attack=125, special_defense=65, speed=85,
    ),
}
_TYPES = {"dragonite": ["dragon", "flying"], "archaludon": ["steel", "dragon"]}
_WEIGHTS_KG = {"dragonite": 210.0, "archaludon": 60.0}


@pytest.mark.parametrize(
    "target_kg, power",
    [(60, 80), (83, 80), (120, 100), (430, 120), (9.9, 20), (10, 40), (200, 120)],
)
@pytest.mark.parametrize("move", ["low-kick", "Grass Knot"])
def test_target_weight_power(move, target_kg, power):
    """Archaludon 60 kg, Incineroar 83 kg, Kingambit 120 kg, Heatran 430 kg."""
    assert weight_move_power(move, None, target_kg) == power


@pytest.mark.parametrize(
    "attacker_kg, defender_kg, power",
    [(942.9, 60, 120), (942.9, 210, 100), (300, 100, 80), (120, 60, 60), (60, 60, 40)],
)
def test_weight_ratio_power(attacker_kg, defender_kg, power):
    """Mega Metagross (942.9 kg) Heavy Slam: 15.7x Archaludon, 4.49x Dragonite."""
    assert weight_move_power("heavy-slam", attacker_kg, defender_kg) == power
    assert weight_move_power("heat-crash", attacker_kg, defender_kg) == power


def test_unknown_weight_or_other_move_gives_none():
    assert weight_move_power("low-kick", 210, None) is None
    assert weight_move_power("heavy-slam", None, 60) is None
    assert weight_move_power("close-combat", 210, 60) is None


def _tools(weights):
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda n, *a, **k: _BASE_STATS[n])
    api.get_pokemon_types = AsyncMock(side_effect=lambda n, *a, **k: _TYPES[n])
    api.get_pokemon_abilities = AsyncMock(return_value=["Multiscale"])
    api.get_weight_kg = AsyncMock(side_effect=lambda n, *a, **k: weights.get(n))
    api.get_move = AsyncMock(return_value=Move(
        name="low-kick", type="Fighting", category=MoveCategory.PHYSICAL,
        power=None, accuracy=100, pp=20, makes_contact=True,
    ))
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
    register_damage_tools(mcp, api, smogon=None)
    return captured


@pytest.fixture
def champions_session():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_ma_champs")
    try:
        yield cfg
    finally:
        cfg.clear_session_override()


def _low_kick(weights):
    return asyncio.run(_tools(weights)["calculate_damage_output"](
        attacker_name="dragonite",
        defender_name="archaludon",
        move_name="low-kick",
        attacker_nature="adamant",
        attacker_sps="25/32/1/0/4/4",
        attacker_item="life-orb",
        use_smogon_spreads=False,
    ))


def test_dragonite_low_kick_into_archaludon_is_80_bp(champions_session):
    res = _low_kick(_WEIGHTS_KG)
    assert "error" not in res
    assert res["base_power"] == 80
    assert min(res["all_rolls"]) > 0
    assert "Status move" not in res["transparent_output"]
    assert "| 80 | Fighting |" in res["transparent_output"]


def test_missing_weight_warns_instead_of_silent_zero(champions_session):
    res = _low_kick({"dragonite": 210.0})
    assert "Weight unavailable" in res["warning"]
    assert max(res["all_rolls"]) == 0


@pytest.mark.parametrize(
    "attacker_kg, defender_kg, power",
    [
        # Exact multiples: float division gives 2.9999999999999996 for 150.6 / 50.2.
        (150.6, 50.2, 80), (152.1, 50.7, 80),
        (100.4, 50.2, 60), (200.8, 50.2, 100), (251.0, 50.2, 120),
        # One hectogram under each threshold keeps the lower power.
        (100.3, 50.2, 40), (150.5, 50.2, 60), (200.7, 50.2, 80), (250.9, 50.2, 100),
    ],
)
def test_weight_ratio_thresholds_are_exact(attacker_kg, defender_kg, power):
    assert weight_move_power("heavy-slam", attacker_kg, defender_kg) == power
    assert weight_move_power("heat-crash", attacker_kg, defender_kg) == power


def test_base_species_holding_its_stone_keeps_base_form_stats_and_weight(champions_session):
    """The calc does not Mega Evolve a base-species build: only "dragonite" stats
    exist in this fake PokeAPI, so asking for the Mega's would be an error. The
    weight follows the same form; name the Mega ("dragonite-mega") to calc as it."""
    from vgc_mcp_core.calc.effective_speed import mega_form
    from vgc_mcp_core.tools.build_helpers import attach_weights

    assert mega_form("dragonite", "dragoninite") == "dragonite-mega"
    res = asyncio.run(_tools({**_WEIGHTS_KG, "dragonite-mega": 999.0})["calculate_damage_output"](
        attacker_name="dragonite", defender_name="archaludon", move_name="low-kick",
        attacker_nature="adamant", attacker_sps="25/32/1/0/4/4", attacker_item="dragoninite",
        use_smogon_spreads=False,
    ))
    assert "error" not in res and res["base_power"] == 80

    api = MagicMock()
    api.get_weight_kg = AsyncMock(side_effect=lambda n: {"dragonite": 210.0, "dragonite-mega": 999.0}[n])
    build = MagicMock(item="dragoninite")
    build.name = "dragonite"
    asyncio.run(attach_weights(api, ["heavy-slam"], build))
    assert build.weight_kg == 210.0
