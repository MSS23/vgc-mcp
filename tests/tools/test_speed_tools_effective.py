"""compare_speed / analyze_outspeed_probability on effective Speed, with Reg M-D meta fill.

Reg M-D has no Smogon chaos file: usage comes from Limitless lists (httpx
MockTransport) and spreads from the Reg M-C chaos file (patched fetch).
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.speed_analysis_tools import register_speed_analysis_tools
from vgc_mcp.tools.speed_tools import register_speed_tools
from vgc_mcp_core.api import limitless as lt
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config

MC_FMT = get_regulation_config().get_smogon_formats("reg_mc_champs")[0]


def _entry(abilities, items, moves, spreads):
    return {"usage": 0.3, "Abilities": abilities, "Items": items, "Moves": moves, "Spreads": spreads, "Teammates": {}}


CHAOS = {
    "info": {"number of battles": 1000},
    "data": {
        "Basculegion": _entry({"swiftswim": 10}, {"choicescarf": 10}, {"wavecrash": 10, "lastrespects": 9},
                              {"Jolly:2/32/0/0/0/32": 10}),
        "Raichu": _entry({"lightningrod": 10}, {"focussash": 10}, {"fakeout": 10, "thunderbolt": 9},
                         {"Timid:2/0/0/32/0/32": 10}),
        "Floette": _entry({"flowerveil": 10}, {"floettite": 10}, {"moonblast": 10, "lightofruin": 9},
                          {"Timid:2/0/0/32/0/32": 10}),
        "Dragonite": _entry({"innerfocus": 10}, {"choiceband": 10}, {"extremespeed": 10},
                            {"Adamant:32/32/0/0/2/0": 10}),
        "Metagross": _entry({"clearbody": 10}, {"metagrossite": 10}, {"ironhead": 10},
                            {"Jolly:2/32/0/0/0/32": 10}),
    },
}


def chaos_smogon():
    """Real SmogonStatsClient serving only the Reg M-C chaos file."""
    cache = MagicMock()
    cache.get.return_value = None
    client = SmogonStatsClient(cache=cache)

    async def fetch(month, fmt, rating):
        return json.loads(json.dumps(CHAOS)) if fmt == MC_FMT else None

    client._try_fetch_stats = fetch
    return client


def mon(mid, name, item, ability, nature, moves):
    return {"id": mid, "name": name, "item": item, "ability": ability, "attacks": moves, "nature": nature, "tera": None}


BASC_SCARF = mon("basculegion", "Basculegion", "Choice Scarf", "Swift Swim", "Jolly",
                 ["Wave Crash", "Last Respects", "Aqua Jet", "Flip Turn"])
BASC_BAND = mon("basculegion", "Basculegion", "Choice Band", "Swift Swim", "Adamant",
                ["Wave Crash", "Last Respects", "Aqua Jet", "Flip Turn"])
FLOETTE = mon("floette", "Floette", "Floettite", "Flower Veil", "Timid",
              ["Moonblast", "Light Of Ruin", "Protect", "Calm Mind"])
TEAMS = [[BASC_SCARF, FLOETTE], [BASC_SCARF, FLOETTE], [BASC_BAND]]


def install_limitless(teams=TEAMS, n_events=2):
    now = datetime.now(timezone.utc)
    events = [{"id": f"ev{i}", "name": f"Weekly Reg M-D #{i}", "format": "CUSTOM", "players": 30 + i,
               "date": (now - timedelta(hours=6)).isoformat().replace("+00:00", "Z")} for i in range(n_events)]

    def handler(request):
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=events)
        rows = [{"name": f"player{j}", "placing": j + 1, "record": {"wins": 6 - j, "losses": j, "ties": 0},
                 "decklist": team} for j, team in enumerate(teams)]
        return httpx.Response(200, json=rows)

    lt.set_limitless_client(lt.LimitlessClient(transport=httpx.MockTransport(handler), ttl=1800))


BASE = {
    "raichu": BaseStats(hp=60, attack=90, defense=55, special_attack=90, special_defense=80, speed=110),
    "basculegion": BaseStats(hp=120, attack=112, defense=65, special_attack=80, special_defense=75, speed=78),
    "metagross": BaseStats(hp=80, attack=135, defense=130, special_attack=95, special_defense=90, speed=70),
    "metagross-mega": BaseStats(hp=80, attack=145, defense=150, special_attack=105, special_defense=110, speed=110),
    "floette": BaseStats(hp=74, attack=65, defense=67, special_attack=125, special_defense=128, speed=92),
    "floette-mega": BaseStats(hp=74, attack=85, defense=87, special_attack=155, special_defense=148, speed=102),
    "dragonite": BaseStats(hp=91, attack=134, defense=95, special_attack=100, special_defense=100, speed=80),
    "primarina": BaseStats(hp=80, attack=74, defense=74, special_attack=126, special_defense=116, speed=60),
    "incineroar": BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
    "rillaboom": BaseStats(hp=100, attack=125, defense=90, special_attack=60, special_defense=70, speed=85),
}


def base_key(name):
    from vgc_mcp_core.utils.normalize import reorder_mega_prefix

    key = reorder_mega_prefix(str(name).lower().replace(" ", "-"))
    return key.replace("-male", "").replace("-eternal", "")


def mock_pokeapi():
    api = AsyncMock(spec=PokeAPIClient)
    api.get_base_stats.side_effect = lambda n, *a, **k: BASE[base_key(n)]
    return api


@pytest.fixture
def md():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_md_champs", by_user=True)
    install_limitless()
    yield
    cfg.clear_session_override()


@pytest.fixture
def tools():
    pokeapi, smogon = mock_pokeapi(), chaos_smogon()
    mcp = FastMCP("t")
    register_speed_analysis_tools(mcp, pokeapi, MagicMock(), smogon)
    register_speed_tools(mcp, pokeapi, smogon)
    return {t.name: t.fn for t in mcp._tool_manager._tools.values()}


async def test_scarf_basculegion_filled_from_meta_outspeeds_raichu(md, tools):
    r = await tools["compare_speed"](pokemon1_name="raichu", pokemon1_nature="timid", pokemon1_speed_evs=32,
                                     pokemon1_item="Focus Sash", pokemon2_name="basculegion")
    assert "error" not in r, r
    p2 = r["pokemon2"]
    assert (p2["nature"], p2["sps"], p2["item"]) == ("jolly", 32, "Choice Scarf")
    assert (p2["stat"], p2["final_speed"]) == (143, 214)
    assert "Choice Scarf x1.5" in p2["multipliers"]
    assert set(p2["filled_from_meta"]) == {"nature", "speed", "item"}
    assert r["pokemon1"]["final_speed"] == 178
    assert r["moves_first"] == "basculegion" and r["winner"] == "basculegion"
    by_item = {s["item"]: s for s in r["scenarios"]}
    assert by_item["Choice Scarf"]["moves_first"] == "basculegion"
    assert "66.7% of Basculegion lists" in by_item["Choice Scarf"]["label"]
    assert by_item[None]["pokemon2_speed"] == 143 and by_item[None]["moves_first"] == "raichu"
    assert "depends on Choice Scarf" in r["headline"]
    assert r["data_source"]["type"] == "limitless"
    assert any("Limitless" in a for a in r["assumptions"])
    assert any("Reg M-C" in a for a in r["assumptions"])  # spreads source labelled


async def test_mega_metagross_ties_raichu_and_trick_room(md, tools):
    args = dict(pokemon1_name="metagross", pokemon1_nature="jolly", pokemon1_speed_evs=32,
                pokemon1_item="Metagrossite", pokemon2_name="raichu", pokemon2_nature="timid",
                pokemon2_speed_evs=32, pokemon2_item="none")
    r = await tools["compare_speed"](**args)
    assert r["pokemon1"]["mega_form"] == "metagross-mega"
    assert r["pokemon1"]["final_speed"] == 178 and r["moves_first"] == "tie"
    assert r["scenarios"] == []
    r = await tools["compare_speed"](**{**args, "pokemon1_mega": False, "trick_room": True})
    assert r["pokemon1"]["final_speed"] == 134
    assert r["moves_first"] == "metagross" and "Trick Room" in r["headline"]


async def test_tailwind_paralysis_and_stage(md, tools):
    base = dict(pokemon1_name="metagross", pokemon1_nature="jolly", pokemon1_speed_evs=32, pokemon1_item="none",
                pokemon2_name="raichu", pokemon2_nature="timid", pokemon2_speed_evs=32, pokemon2_item="none")
    r = await tools["compare_speed"](**base, tailwind_side="pokemon1")
    assert (r["pokemon1"]["final_speed"], r["moves_first"]) == (268, "metagross")
    r = await tools["compare_speed"](**base, pokemon2_paralyzed=True, pokemon1_stage=-1)
    assert (r["pokemon1"]["final_speed"], r["pokemon2"]["final_speed"]) == (89, 89)


async def test_outspeed_probability_has_numbers_and_scarf_scenarios(md, tools):
    r = await tools["analyze_outspeed_probability"](pokemon_name="raichu", target_pokemon="basculegion",
                                                    nature="timid", speed_evs=32)
    assert "error" not in r, r
    assert r["your_speed"] == 178
    # Reg M-C spreads either way, and labelled as not Reg M-D.
    assert r["target_spreads"] == [{"speed": 143, "usage": 100.0}]
    if r["speed_data_source"] == "smogon":
        assert r["data_source"]["regulation_mismatch"] is True
    else:
        assert r["speed_data_source"] == "meta_spreads"
        assert r["spreads_source_line"].startswith("Spreads: Smogon chaos stats, Reg M-C")
    scarf, plain = r["scenarios"]
    assert scarf["target_item"] == "Choice Scarf" and scarf["outspeed_percent"] == 0
    assert plain["outspeed_percent"] == 100
    assert "if it holds Choice Scarf" in r["headline"]


async def test_outspeed_probability_own_mega_and_scarf(md, tools):
    r = await tools["analyze_outspeed_probability"](pokemon_name="metagross", target_pokemon="basculegion",
                                                    nature="jolly", speed_evs=32, item="Metagrossite")
    assert r["your_speed"] == 178 and r["mega_form"] == "metagross-mega"
    r = await tools["analyze_outspeed_probability"](pokemon_name="raichu", target_pokemon="basculegion",
                                                    nature="timid", speed_evs=32, item="Choice Scarf")
    assert r["your_speed"] == 267 and r["scenarios"][0]["outspeed_percent"] == 100
