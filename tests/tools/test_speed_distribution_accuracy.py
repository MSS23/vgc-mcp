"""Usage display cutoffs must never change the probability of winning a Speed check."""

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import pytest

from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.rules.regulation_loader import RegulationConfig
from vgc_mcp_core.tools import speed_handlers


def chaos(spreads, species="Rillaboom", fmt="gen9championsvgc2026regmc"):
    client = SmogonStatsClient(MagicMock(), RegulationConfig())
    client.get_usage_stats = AsyncMock(return_value={
        "data": {species: {"Spreads": spreads}},
        "_meta": {"format": fmt, "rating": 1630, "month": "2026-10"},
    })
    return client


async def test_distribution_aggregates_every_positive_spread_before_rounding():
    # 11 common rows at 105 plus 30 tiny rows at 108. The latter would
    # individually round to 0.0%, and the eleventh common row is off-screen.
    smogon = chaos({
        **{f"Adamant:{hp}/0/0/0/0/0": 9 for hp in range(11)},
        **{f"Adamant:{hp}/0/0/0/0/3": 0.03 for hp in range(30)},
        "Jolly:0/0/0/0/0/32": 0.1,
    })
    display = await smogon.get_pokemon_usage("rillaboom")
    assert len(display["spreads"]) == 10
    result = await smogon.get_speed_distribution("rillaboom", 85)
    rows = result["distribution"]
    assert [row["speed"] for row in rows] == [105, 108, 150]
    assert [row["usage"] for row in rows] == pytest.approx([99, 0.9, 0.1])
    assert result["stats"]["spread_count"] == 42
    assert result["stats"]["iqr_low"] == result["stats"]["iqr_high"] == 105


async def test_distribution_preserves_form_aliases_and_mainline_ev_formula():
    smogon = chaos({
        "Modest:0/0/0/0/0/4": 2,
        "Timid:0/0/0/0/0/252": 1,
        "Quiet:0/0/0/0/0/0": 1,
        "Malformed": 10,
        "Modest:0/0/0/0/0/0": 0,
    }, "Landorus", "gen9vgc2026regi")
    result = await smogon.get_speed_distribution("landorus-incarnate", 101)
    assert result["pokemon"] == "Landorus"
    assert result["distribution"] == [
        {"speed": 108, "usage": 25},
        {"speed": 122, "usage": 50},
        {"speed": 168, "usage": 25},
    ]
    assert result["stats"]["iqr_low"] == 108
    assert result["stats"]["median"] == result["stats"]["iqr_high"] == 122
    assert await smogon.get_speed_distribution("landorus-therian", 91) is None


@pytest.mark.parametrize(("speed", "expected"), [
    (108, (45.15, 3.07, 51.78)),
    (110, (48.22, 0.0, 51.78)),  # between tiers, no partial wins against 114
    (114, (48.22, 51.78, 0.0)),
])
async def test_exact_speed_odds_and_scarf_scenarios(monkeypatch, speed, expected):
    smogon = chaos({
        "Adamant:0/0/0/0/0/0": 4515,
        "Adamant:0/0/0/0/0/3": 307,
        "Adamant:0/0/0/0/0/9": 5178,
    })
    pokeapi = MagicMock()
    pokeapi.get_base_stats = AsyncMock(return_value=SimpleNamespace(speed=85))
    profile = {"items": {"Choice Scarf": 10}, "basis": "sets", "data_source": {}, "source_line": ""}
    monkeypatch.setattr(speed_handlers, "meta_speed_profile", AsyncMock(return_value=profile))
    result = await speed_handlers.analyze_outspeed_probability(
        pokeapi, smogon, pokemon_name="incineroar", target_pokemon="rillaboom", speed_stat=speed,
    )
    result = await speed_handlers.outspeed_contract(result, smogon)
    assert result["speed_data_source"] == "smogon"
    assert result["data_source"]["rating"] == 1630
    smogon.get_usage_stats.assert_awaited_once()
    assert result["used_interpolation"] is False
    keys = ("outspeed_percent", "tie_percent", "outsped_by_percent")
    assert tuple(result[k] for k in keys) == expected
    scarf, plain = result["scenarios"]
    assert tuple(plain[k] for k in keys) == expected
    assert tuple(scarf[k] for k in keys) == (0, 0, 100)


async def test_benchmarks_rank_by_combined_usage_and_show_a_real_champions_spread(monkeypatch):
    from vgc_mcp_core.api import pokeapi
    from vgc_mcp_core.calc.speed import get_competitive_speed_benchmarks

    client = AsyncMock()
    client.get_base_stats.return_value = SimpleNamespace(speed=85)
    monkeypatch.setattr(pokeapi, "PokeAPIClient", lambda: client)
    smogon = chaos({
        "Brave:0/0/0/0/0/0": 2,
        "Adamant:0/0/0/0/0/0": 42,
        "Adamant:0/0/0/0/0/3": 32,
        "Impish:0/0/0/0/0/3": 24,
    })
    result = await get_competitive_speed_benchmarks(smogon, top_n_speeds=1)
    assert result["rillaboom"] == [{
        "speed": 108, "nature": "Adamant", "sps": 3, "usage": 56, "spread_desc": "Adamant 3 SP Spe",
    }]
