"""calculate_bulk_offensive_calcs must never use an empty defender spread silently.

Reg M-D has no Smogon chaos file, so the old Smogon-only lookup returned
nothing and every defender was calculated at Serious 0/0/0/0/0/0. The tool now
uses the get_common_sets lookup (Pikalytics same-regulation ladder, then Smogon
chaos), labels each row's source, warns on a row with no spread and accepts a
custom spread per defender. HTTP is mocked throughout.
"""

from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.bulk_calc_tools import register_bulk_calc_tools
from vgc_mcp_core.api import limitless as lt
from vgc_mcp_core.api import pikalytics as pk
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools.smogon_helpers import get_common_spread

_BASE_STATS = {
    "manectric-mega": BaseStats(hp=70, attack=75, defense=80, special_attack=135, special_defense=80, speed=135),
    "heatran": BaseStats(hp=91, attack=90, defense=106, special_attack=130, special_defense=106, speed=77),
    "latios": BaseStats(hp=80, attack=90, defense=80, special_attack=130, special_defense=110, speed=110),
}
_TYPES = {"manectric-mega": ["electric"], "heatran": ["fire", "steel"], "latios": ["dragon", "psychic"]}
PIKA_HEATRAN = (
    "| Data Updated | 2026-12-11 |\n"
    "Top on ladder: Modest nature (40.0%), 32 HP / 32 SpA / 2 Spe SP spread (20.5%), "
    "from in-game ranked data captured 2026-12-11.\n"
)
_MON = {"id": "incineroar", "name": "Incineroar", "item": "Sitrus Berry", "ability": "Intimidate",
        "attacks": ["Fake Out"], "nature": "Careful", "tera": None}
_HEATRAN = {"id": "heatran", "name": "Heatran", "item": "Leftovers", "ability": "Flash Fire",
            "attacks": ["Heat Wave"], "nature": "Modest", "tera": None}


def _pokeapi():
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda n, *a, **k: _BASE_STATS[n])
    api.get_pokemon_types = AsyncMock(side_effect=lambda n, *a, **k: _TYPES[n])
    api.get_pokemon_abilities = AsyncMock(return_value=["Flash Fire"])
    api.get_move = AsyncMock(side_effect=lambda n, *a, **k: Move(
        name="thunderbolt", type="electric", category=MoveCategory.SPECIAL,
        power=90, accuracy=100, target="selected-pokemon",
    ))
    return api


@pytest.fixture
def smogon():
    """Reg M-D session: no chaos file anywhere, Limitless lists, Pikalytics page for Heatran only."""
    get_regulation_config().set_session_regulation("reg_md_champs")
    cache = MagicMock()
    cache.get.return_value = None
    client = SmogonStatsClient(cache=cache)

    async def no_chaos(month, fmt, rating):
        return None

    client._try_fetch_stats = no_chaos

    now = datetime.now(timezone.utc)
    events = [{"id": f"ev{i}", "name": f"Weekly Reg M-D #{i}", "format": "CUSTOM", "players": 30,
               "date": (now - timedelta(hours=6)).isoformat().replace("+00:00", "Z")} for i in range(3)]

    def limitless(request):
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=events)
        return httpx.Response(200, json=[
            {"name": "p", "placing": 1, "record": {"wins": 6, "losses": 0, "ties": 0}, "decklist": [_MON, _HEATRAN]},
        ])

    def pikalytics(request):
        if request.url.path.endswith("/Heatran"):
            return httpx.Response(200, text=PIKA_HEATRAN)
        return httpx.Response(404)

    lt.set_limitless_client(lt.LimitlessClient(transport=httpx.MockTransport(limitless), ttl=1800))
    pk.set_pikalytics_client(pk.PikalyticsClient(transport=httpx.MockTransport(pikalytics)))
    return client


async def _run(smogon, **kwargs):
    mcp = FastMCP("t")
    register_bulk_calc_tools(mcp, _pokeapi(), smogon=smogon)
    tool = mcp._tool_manager._tools["calculate_bulk_offensive_calcs"].fn
    return await tool(
        attacker_name="manectric-mega", move_names=["thunderbolt"],
        defender_names=["heatran", "latios"], attacker_nature="timid", attacker_sps="0/0/0/32/0/32",
        **kwargs,
    )


async def test_pikalytics_spread_is_used_and_labelled(smogon):
    # Root cause: the old lookup asked Smogon chaos only, which Reg M-D does not have.
    assert await get_common_spread(smogon, "heatran") is None

    res = await _run(smogon)
    assert "error" not in res
    assert res["spreads_used"]["heatran"].startswith("Modest 32/0/0/32/0/2 SP")
    row = res["results_by_defender"]["heatran"]["thunderbolt"]["normal"]
    assert row["spread_source"] == "pikalytics" and "spread_warning" not in row
    assert res["defender_spread_sources"] == {"heatran": "pikalytics", "latios": "none"}
    assert "Modest 32/0/0/32/0/2 SP (pikalytics)" in res["scenario_tables"]["normal"]["markdown_table"]


async def test_defender_without_any_spread_is_warned_on_its_row(smogon):
    res = await _run(smogon)
    row = res["results_by_defender"]["latios"]["thunderbolt"]["normal"]
    assert row["spread_source"] == "none"
    assert "Latios" in row["spread_warning"] and "0 investment" in row["spread_warning"]
    assert res["warnings"] == [row["spread_warning"]]
    assert "no usage spread, 0 investment" in res["scenario_tables"]["normal"]["markdown_table"]


async def test_custom_spread_wins_over_the_lookup(smogon):
    res = await _run(smogon, defender_spreads={
        "Heatran": {"nature": "Calm", "hp": 32, "special_defense": 32},
        "latios": {"nature": "timid", "special_attack": 32, "speed": 32, "hp": 2},
    })
    assert "error" not in res
    assert res["spreads_used"]["heatran"].startswith("Calm 32/0/0/0/32/0 SP")
    assert res["defender_spread_sources"] == {"heatran": "custom", "latios": "custom"}
    assert res["warnings"] == []
    # More bulk than the ladder spread, so the same hit does less.
    ladder = await _run(smogon)
    pct = lambda r: float(r["results_by_defender"]["heatran"]["thunderbolt"]["normal"]["damage_pct"].split("-")[0])  # noqa: E731
    assert pct(res) < pct(ladder)


@pytest.mark.parametrize("spec, text", [
    ({"nature": "modest", "special_attack": 40}, "32"),
    ({"nature": "modest", "hp": 32, "special_attack": 32, "speed": 32}, "exceeds maximum of 66"),
    ({"nature": "modest", "spa": 32}, "unknown keys"),
    ({"nature": "sleepy", "hp": 32}, "sleepy"),
    ({"hp": 32}, "nature"),
])
async def test_invalid_custom_spread_is_a_structured_error(smogon, spec, text):
    res = await _run(smogon, defender_spreads={"heatran": spec})
    assert res["success"] is False and res["error"] == "invalid_parameter"
    assert "defender_spreads['heatran']" in res["message"] and text in res["message"]


async def test_custom_spread_for_an_unlisted_defender_is_rejected(smogon):
    res = await _run(smogon, defender_spreads={"garchomp": {"nature": "jolly"}})
    assert res["success"] is False and "not in defender_names" in res["message"]


async def test_defender_keeps_its_usage_item_under_a_pikalytics_or_custom_spread(smogon):
    # Neither a Pikalytics spread nor a custom one names an item; the usage source does.
    ladder = await _run(smogon)
    assert ladder["defender_spread_sources"]["heatran"] == "pikalytics"
    assert "Leftovers" in ladder["scenario_tables"]["normal"]["markdown_table"]

    custom = await _run(smogon, defender_spreads={"heatran": {"nature": "Calm", "hp": 32, "special_defense": 32}})
    assert custom["defender_spread_sources"]["heatran"] == "custom"
    assert "Leftovers" in custom["scenario_tables"]["normal"]["markdown_table"]
