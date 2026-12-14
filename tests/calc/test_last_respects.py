"""Last Respects scales with fainted allies; Champions STAB never mentions Tera."""

from unittest.mock import AsyncMock, MagicMock

import pytest

from vgc_mcp_core.calc.damage import calculate_damage
from vgc_mcp_core.calc.modifiers import DamageModifiers
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats, EVSpread, Nature, PokemonBuild, StatPointSpread
from vgc_mcp_core.tools import damage_handlers

BASCULEGION = BaseStats(hp=120, attack=112, defense=65, special_attack=80, special_defense=75, speed=78)
LAST_RESPECTS = Move(name="last-respects", type="ghost", category=MoveCategory.PHYSICAL, power=50, accuracy=100)
INCINEROAR = BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60)


def _mon(name, base, types, fmt="mainline", ability=None):
    kwargs = {"sp_spread": StatPointSpread()} if fmt == "champions" else {"evs": EVSpread()}
    return PokemonBuild(name=name, base_stats=base, nature=Nature.ADAMANT, types=types,
                        ability=ability, format_system=fmt, **kwargs)


@pytest.mark.parametrize("fainted,bp", [(0, 50), (1, 100), (3, 200), (5, 300)])
def test_bp_is_50_plus_50_per_fainted_ally(fainted, bp):
    attacker = _mon("basculegion", BASCULEGION, ["water", "ghost"])
    defender = _mon("incineroar", INCINEROAR, ["fire", "dark"])
    result = calculate_damage(attacker, defender, LAST_RESPECTS, DamageModifiers(fainted_party_count=fainted))
    assert result.details["base_power"] == bp


def test_champions_adaptability_stab_label_has_no_tera():
    defender = _mon("incineroar", INCINEROAR, ["fire", "dark"])
    champ = _mon("basculegion", BASCULEGION, ["water", "ghost"], "champions", "adaptability")
    main = _mon("basculegion", BASCULEGION, ["water", "ghost"], "mainline", "adaptability")
    mods = DamageModifiers(attacker_ability="adaptability")
    champ_mods = calculate_damage(champ, defender, LAST_RESPECTS, mods).details.get("modifiers_applied", [])
    main_mods = calculate_damage(main, defender, LAST_RESPECTS, mods).details.get("modifiers_applied", [])
    assert "STAB (2.0x - Adaptability)" in champ_mods
    assert not any("Tera" in m for m in champ_mods)
    assert "STAB (2.0x - Tera/Adaptability)" in main_mods


def _api():
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda n: BASCULEGION if "bascul" in n else INCINEROAR)
    api.get_pokemon_types = AsyncMock(side_effect=lambda n: ["water", "ghost"] if "bascul" in n else ["fire", "dark"])
    api.get_pokemon_abilities = AsyncMock(return_value=["adaptability"])
    api.get_move = AsyncMock(return_value=LAST_RESPECTS)
    return api


async def _calc(monkeypatch, **kwargs):
    async def none(*a, **k):
        return None

    async def empty(*a, **k):
        return []

    monkeypatch.setattr(damage_handlers, "_shared_get_common_spread", none)
    monkeypatch.setattr(damage_handlers, "_shared_get_common_spreads", empty)
    return await damage_handlers.calculate_damage_output(
        _api(), None, attacker_name="basculegion", defender_name="incineroar", move_name="last-respects",
        attacker_nature="adamant", defender_nature="careful", attacker_sps="2/32/0/0/0/32",
        defender_sps="32/0/2/0/32/0", attacker_ability="adaptability", defender_ability="intimidate",
        **kwargs,
    )


async def test_tool_uses_fainted_allies_and_labels_it(monkeypatch):
    one = await _calc(monkeypatch, fainted_allies=1)
    zero = await _calc(monkeypatch, fainted_allies=0)
    assert one["move_note"] == "Last Respects at 100 BP (1 fainted ally)."
    assert zero["move_note"] == "Last Respects at 50 BP (0 fainted allies)."
    assert "last_respects_scaling" not in one
    assert one["damage"]["max"] > zero["damage"]["max"]


async def test_tool_without_fainted_allies_shows_scaling(monkeypatch):
    result = await _calc(monkeypatch)
    assert result["move_note"].startswith("Last Respects at 50 BP (0 fainted allies)")
    rows = result["last_respects_scaling"]
    assert [r["fainted_allies"] for r in rows] == [0, 1, 2, 3]
    assert [r["base_power"] for r in rows] == [50, 100, 150, 200]
    with_two = await _calc(monkeypatch, fainted_allies=2)
    assert rows[2]["damage"] == f"{with_two['damage']['min']}-{with_two['damage']['max']}"


async def test_fainted_allies_out_of_range(monkeypatch):
    result = await _calc(monkeypatch, fainted_allies=6)
    assert result["error"] == "invalid_parameter"
