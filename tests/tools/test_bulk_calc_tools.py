"""Tests for bulk offensive damage calculation tools."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.bulk_calc_tools import _parse_ev_string, register_bulk_calc_tools
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats


@pytest.fixture
def mock_pokeapi():
    """Create a mock PokeAPI client."""
    client = AsyncMock(spec=PokeAPIClient)
    client.get_base_stats = AsyncMock(return_value=BaseStats(
        hp=100, attack=130, defense=100,
        special_attack=63, special_defense=60, speed=97
    ))
    client.get_pokemon_types = AsyncMock(return_value=["Fighting", "Water"])
    client.get_pokemon_abilities = AsyncMock(return_value=["Unseen Fist"])
    client.get_move = AsyncMock(return_value=Move(
        name="close-combat", type="fighting", category=MoveCategory.PHYSICAL,
        power=120, accuracy=100, makes_contact=True,
    ))
    return client


@pytest.fixture
def mock_smogon():
    """Create a mock Smogon client."""
    client = AsyncMock()
    # A plain method: left as an AsyncMock it returns a never-awaited coroutine.
    client.requested_regulation = MagicMock(return_value="reg_h")
    client.get_pokemon_usage = AsyncMock(return_value={
        "name": "urshifu-rapid-strike",
        "usage_percent": 15.0,
        "moves": {"surging-strikes": 90, "close-combat": 80},
        "items": {"Choice Scarf": 40},
        "abilities": {"Unseen Fist": 99},
        "spreads": [{"nature": "Adamant", "evs": {"hp": 4, "attack": 252, "speed": 252}}],
    })
    client.get_usage_stats = AsyncMock(return_value={
        "_meta": {"total_battles": 1000},
        "data": {
            "Incineroar": {"usage": 22.0},
            "Flutter Mane": {"usage": 18.0},
        }
    })
    return client


@pytest.fixture
def tools(mock_pokeapi, mock_smogon):
    """Register bulk calc tools and return functions."""
    mcp = FastMCP("test")
    register_bulk_calc_tools(mcp, mock_pokeapi, mock_smogon)
    return {t.name: t for t in mcp._tool_manager._tools.values()}


class TestParseEvString:
    """Tests for _parse_ev_string helper."""

    def test_valid_string(self):
        result = _parse_ev_string("4/252/0/0/0/252")
        assert result["hp"] == 4
        assert result["attack"] == 252
        assert result["speed"] == 252

    def test_invalid_format(self):
        with pytest.raises(ValueError):
            _parse_ev_string("252/252")

    def test_all_zeros(self):
        result = _parse_ev_string("0/0/0/0/0/0")
        assert all(v == 0 for v in result.values())


class TestCalculateBulkOffensiveCalcs:
    """Tests for calculate_bulk_offensive_calcs."""

    async def test_missing_attacker(self, tools, mock_pokeapi):
        """Test with missing attacker Pokemon."""
        mock_pokeapi.get_base_stats = AsyncMock(side_effect=Exception("Not found"))
        fn = tools["calculate_bulk_offensive_calcs"].fn
        result = await fn(
            attacker_name="fakemon",
            move_names=["moonblast"],
            defender_names=["incineroar"]
        )
        assert "error" in result

    async def test_empty_moves(self, tools):
        """Test with no moves specified."""
        fn = tools["calculate_bulk_offensive_calcs"].fn
        result = await fn(
            attacker_name="urshifu-rapid-strike",
            move_names=[],
            defender_names=["incineroar"]
        )
        assert "error" in result or isinstance(result, dict)


class TestExportDamageReport:
    """Tests for export_damage_report."""

    async def test_missing_attacker(self, tools, mock_pokeapi):
        """Test with missing attacker."""
        mock_pokeapi.get_base_stats = AsyncMock(side_effect=Exception("Not found"))
        fn = tools["export_damage_report"].fn
        result = await fn(
            attacker_name="fakemon",
            move_names=["moonblast"],
            defender_names=["incineroar"]
        )
        assert "error" in result


@pytest.mark.parametrize("tool_name", ["calculate_bulk_offensive_calcs", "export_damage_report"])
async def test_format_resolved_before_top_meta_fetch(tools, mock_smogon, monkeypatch, tool_name):
    """The top-20 list and each target's spread must come from the same format."""
    import vgc_mcp.tools.bulk_calc_tools as mod

    order = []
    calls = []
    monkeypatch.setattr(
        mod, "detect_champions_format",
        lambda *a, **k: calls.append(a) or order.append("detect") or False,
    )
    original = mod._get_top_meta_pokemon

    async def tracked(*a, **k):
        order.append("top_meta")
        return await original(*a, **k)

    monkeypatch.setattr(mod, "_get_top_meta_pokemon", tracked)
    result = await tools[tool_name].fn(attacker_name="urshifu-rapid-strike", move_names=["close-combat"])
    assert result.get("error") is None, result
    assert order[:2] == ["detect", "top_meta"]
    # Current regulation decides, not a guess from the attacker's name.
    assert calls[0] == ()
