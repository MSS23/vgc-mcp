"""Exercise the Claude workflow with real damage rolls and a fixed ladder sample."""

from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.render_tools import register_render_tools
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.models.preparation import BenchmarkSpec
from vgc_mcp_core.rules.regulation_loader import RegulationConfig

INCIN = ("Incineroar @ Chople Berry\nAbility: Intimidate\nSPs: 18 HP / 23 Def / 1 SpD / 24 Spe\n"
         "Jolly Nature\n- Fake Out\n- Parting Shot")
SNEASLER = "Sneasler @ White Herb\nAbility: Unburden\nSPs: 2 HP / 32 Atk / 32 Spe\nAdamant Nature\n- Close Combat"
RILLA = "Rillaboom @ Miracle Seed\nAbility: Grassy Surge\nSPs: 32 HP / 32 Atk / 2 Spe\nAdamant Nature\n- Wood Hammer"


@pytest.fixture
def render():
    stats = {
        "incineroar": ([95, 115, 90, 80, 90, 60], ["Fire", "Dark"]),
        "sneasler": ([80, 130, 60, 40, 80, 120], ["Fighting", "Poison"]),
        "rillaboom": ([100, 125, 90, 60, 70, 85], ["Grass"]),
    }
    fields = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda name: BaseStats(**dict(zip(fields, stats[name.lower()][0]))))
    api.get_pokemon_types = AsyncMock(side_effect=lambda name: stats[name.lower()][1])
    api.get_move = AsyncMock(side_effect=lambda name, **kw: Move(
        name=name, category="physical", power=120, type="grass" if name == "wood-hammer" else "fighting"))
    smogon = SmogonStatsClient(MagicMock(), RegulationConfig())
    smogon.get_usage_stats = AsyncMock(return_value={
        "data": {"Rillaboom": {"Spreads": {"Adamant:0/0/0/0/0/8": 65, "Adamant:0/0/0/0/0/9": 6,
                                         "Adamant:0/0/0/0/0/10": 9, "Adamant:0/0/0/0/0/20": 20}}},
        "_meta": {"format": "gen9championsvgc2026regmc", "month": "2026-11", "rating": 1630}})
    server = FastMCP("test")
    register_render_tools(server, api, smogon, MagicMock())
    return server._tool_manager._tools["render_spread_lab"].fn


def goals():
    return [
        BenchmarkSpec(kind="survive", opponent_paste=paste, move=move, probability=100,
                      pair_id="lead", conditions={"terrain": "grassy"})
        for paste, move in [(SNEASLER, "close-combat"), (RILLA, "wood-hammer")]
    ] + [BenchmarkSpec(kind="outspeed", opponent_name="rillaboom", required_percentile=65)]


async def test_card_entry_share_and_recheck(render):
    result = await render(pokemon_paste=INCIN, regulation="Reg MC", benchmarks=goals(),
                          optimize=False, compare_pastes=[INCIN.replace("Intimidate", "Blaze")])
    assert not result.isError, result.content
    data = result.structuredContent
    original, blaze = data["builds"]
    cc, wh, speed = original["benchmarks"]
    assert (cc["first_max"], wh["second_max"], wh["min_remaining_hp"]) == (121, 60, 7)
    assert cc["conditions"]["attack_stage"] == 0 and "White Herb" in cc["source"]["intimidate"]["label"]
    assert wh["conditions"]["attack_stage"] == -1
    assert blaze["benchmarks"][1]["conditions"]["attack_stage"] == 0
    assert "intimidate" not in blaze["benchmarks"][1]["source"]
    assert (speed["outspeed_percent"], speed["tie_percent"], speed["passed"]) == (65, 6, True)
    assert "share" not in data and "/share#" not in result.content[0].text
    assert len(result.meta["vgc/shares"]) == 2

    follow = data["follow_up"]
    follow["benchmarks"][-1]["required_percentile"] = 75
    follow["benchmarks"] = [BenchmarkSpec(**g) for g in follow["benchmarks"]]
    repeated = await render(pokemon_paste=original["showdown_paste"], **follow, share_build=1, share_checks=[1])
    assert not repeated.isError, repeated.content
    checks = repeated.structuredContent["builds"][0]["benchmarks"]
    assert checks[1]["conditions"]["attack_stage"] == -1 and not checks[2]["passed"]
    assert repeated.structuredContent["share"]["share_url"] in repeated.content[0].text
    txt = repeated.structuredContent["share"]["share_text"]
    assert "256/256" in txt and "White Herb" not in txt and "Outspeed" not in txt
    full = await render(pokemon_paste=INCIN, **follow, share_build=1, share_checks=[1], hide_opponent_sets=False)
    assert "White Herb" in full.structuredContent["share"]["share_text"]
    invalid = await render(pokemon_paste=INCIN, **follow, share_build=1, share_checks=[3])
    assert invalid.isError and "between 1 and 2" in invalid.content[0].text


async def test_explicit_final_stages_are_never_applied_twice(render):
    targets = goals()
    targets[1].conditions["attack_stage"] = -1
    result = await render(pokemon_paste=INCIN, regulation="Reg MC", benchmarks=targets, optimize=False)
    hit = result.structuredContent["builds"][0]["benchmarks"][1]
    assert hit["conditions"]["attack_stage"] == -1 and hit["second_max"] == 60
    targets[1].prior_damage = 5
    result = await render(pokemon_paste=INCIN, regulation="Reg MC", benchmarks=targets, optimize=False)
    assert result.isError and "prior_damage" in result.content[0].text
