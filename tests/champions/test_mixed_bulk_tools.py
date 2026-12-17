"""Independent SP-grid checks for mixed bulk and its relative marginal gains."""

from fractions import Fraction
from unittest.mock import AsyncMock

import pytest

from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools.spread_handlers import analyze_bulk_diminishing_returns, optimize_bulk

BASES = {
    "incineroar": BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
    "hariyama": BaseStats(hp=144, attack=120, defense=60, special_attack=40, special_defense=60, speed=50),
}


@pytest.fixture
def api():
    config = get_regulation_config()
    config.set_session_regulation("reg_md_champs")
    client = AsyncMock()
    client.get_base_stats.side_effect = BASES.__getitem__
    client.get_pokemon_types.return_value = ["Fighting"]
    try:
        yield client
    finally:
        config.clear_session_override()


@pytest.mark.parametrize("species", BASES)
@pytest.mark.parametrize("nature,total,bias", [
    ("serious", 66, 0.5), ("careful", 38, 0.5), ("impish", 38, 0.75),
    ("serious", 32, 1.0), ("serious", 32, 0.0), ("serious", 0, 0.5),
])
async def test_bulk_uses_best_legal_weighted_harmonic_split(api, species, nature, total, bias):
    result = await optimize_bulk(api, species, nature, total, bias, item="leftovers", include_analysis=True)
    spread = result["optimal_spread"]
    base = BASES[species]
    weight = Fraction(bias)

    def reference(h, d, s):
        hp = base.hp + 75 + h
        defense = (base.defense + 20 + d) * (11 if nature == "impish" else 10) // 10
        special = (base.special_defense + 20 + s) * (11 if nature == "careful" else 10) // 10
        return hp / (weight / defense + (1 - weight) / special)

    optimum = max(reference(h, d, total - h - d)
                  for h in range(33) for d in range(33) if 0 <= total - h - d <= 32)
    allocation = (spread["hp_sps"], spread["def_sps"], spread["spd_sps"])
    assert sum(allocation) == total
    assert all(0 <= sp <= 32 for sp in allocation)
    assert reference(*allocation) == optimum
    assert result["bulk_scores"]["total_bulk"] == pytest.approx(float(optimum), abs=0.00051)
    assert result["hp_optimization"]["hp_stat"] == spread["final_hp"]


async def test_hp_investment_depends_on_species(api):
    inc = (await optimize_bulk(api, "incineroar", "serious"))["optimal_spread"]
    hari = (await optimize_bulk(api, "hariyama", "serious"))["optimal_spread"]
    assert (inc["hp_sps"], inc["def_sps"], inc["spd_sps"]) == (32, 17, 17)
    assert (hari["hp_sps"], hari["def_sps"], hari["spd_sps"]) == (4, 31, 31)


async def test_item_breaks_tie_without_losing_bulk_or_sp(api):
    # At 63 SP both 220 x 111 and 222 x 110 give the same mixed bulk.
    plain = await optimize_bulk(api, "hariyama", "serious", 63, include_analysis=True)
    berry = await optimize_bulk(api, "hariyama", "serious", 63, item="sitrus-berry", include_analysis=True)
    assert plain["bulk_scores"]["total_bulk"] == berry["bulk_scores"]["total_bulk"] == 24420
    assert plain["optimal_spread"]["hp_sps"] == 3
    assert berry["optimal_spread"]["hp_sps"] == 1
    assert berry["optimal_spread"]["def_sps"] == berry["optimal_spread"]["spd_sps"] == 31


async def test_returns_show_relative_marginal_gains_and_rounding(api):
    result = await analyze_bulk_diminishing_returns(api, "incineroar", "impish")
    assert result["format_system"] == "champions"
    hp = result["marginal_gains"]["hp"]
    assert hp[0]["mixed_bulk_gain_pct"] == pytest.approx(100 / 170, abs=0.0001)
    assert hp[0]["mixed_bulk_gain_pct"] > hp[1]["mixed_bulk_gain_pct"]
    assert hp[-1]["sps"] == 32 and hp[-1]["gain"] == 0
    defense = result["marginal_gains"]["defense"]
    assert next(row for row in defense if row["sps"] == 9)["gain"] == 2


async def test_mainline_returns_remain_in_evs(api):
    get_regulation_config().set_session_regulation("reg_f")
    result = await analyze_bulk_diminishing_returns(api, "incineroar", "serious")
    assert result["marginal_gains"]["hp"][-1]["evs"] == 252


async def test_invalid_bias_has_actionable_error(api):
    result = await optimize_bulk(api, "incineroar", "serious", defense_bias=1.2)
    assert "defense_bias" in result["message"]
