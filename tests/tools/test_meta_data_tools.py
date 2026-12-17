"""Data priority (Smogon exact -> Limitless -> labelled fallback) and the new meta tools.

HTTP is mocked: Smogon via _try_fetch_stats, Limitless via httpx.MockTransport.
"""

import json
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.meta_data_tools import register_meta_data_tools
from vgc_mcp.tools.usage_tools import register_usage_tools
from vgc_mcp_core.api import limitless as lt
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats, Nature
from vgc_mcp_core.models.team import Team
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.rules.vgc_rules import validate_team_rules
from vgc_mcp_core.tools.build_helpers import build_pokemon
from vgc_mcp_core.tools.meta_handlers import resolve_meta_source

MD_FMT = get_regulation_config().get_smogon_formats("reg_md_champs")[0]
MC_FMT = get_regulation_config().get_smogon_formats("reg_mc_champs")[0]
CHAOS = {
    "info": {"number of battles": 1000},
    "data": {
        "Incineroar": {"usage": 0.5, "Abilities": {"intimidate": 10}, "Items": {"sitrusberry": 10},
                       "Moves": {"fakeout": 9}, "Spreads": {"Careful:32/0/2/0/32/0": 10}, "Teammates": {}},
        "Rillaboom": {"usage": 0.4, "Abilities": {"grassysurge": 8}, "Items": {"assaultvest": 8},
                      "Moves": {"woodhammer": 8}, "Spreads": {"Adamant:32/32/0/0/2/0": 8}, "Teammates": {}},
    },
}


def _smogon(available_formats):
    cache = MagicMock()
    cache.get.return_value = None
    client = SmogonStatsClient(cache=cache)

    async def fetch(month, fmt, rating):
        return json.loads(json.dumps(CHAOS)) if fmt in available_formats else None

    client._try_fetch_stats = fetch
    return client


def _mon(mid, name, item, ability, nature, moves):
    return {"id": mid, "name": name, "item": item, "ability": ability, "attacks": moves, "nature": nature, "tera": None}


TEAM_A = [
    _mon("incineroar", "Incineroar", "Sitrus Berry", "Intimidate", "Careful", ["Fake Out", "Flare Blitz", "Parting Shot", "Protect"]),
    _mon("garchomp", "Garchomp", "Garchompite Z", "Rough Skin", "Jolly", ["Earthquake", "Dragon Claw", "Protect", "Swords Dance"]),
    _mon("tatsugiri", "Tatsugiri Stretchy Form", "Tatsugirinite", "Commander", "Modest", ["Draco Meteor", "Protect"]),
]
TEAM_B = [
    _mon("incineroar", "Incineroar", "Safety Goggles", "Intimidate", "Careful", ["Fake Out", "Flare Blitz", "Knock Off", "Protect"]),
    _mon("garchomp", "Garchomp", "Choice Scarf", "Rough Skin", "Jolly", ["Earthquake", "Dragon Claw", "Rock Slide", "Stomping Tantrum"]),
]


def _limitless(teams_per_event=(TEAM_A, TEAM_B), n_events=3):
    now = datetime.now(timezone.utc)
    events = [{"id": f"ev{i}", "name": f"Weekly Reg M-D #{i}", "format": "CUSTOM", "players": 30 + i,
               "date": (now - timedelta(hours=6)).isoformat().replace("+00:00", "Z")} for i in range(n_events)]

    def handler(request):
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=events)
        rows = [{"name": f"player{j}", "placing": j + 1, "record": {"wins": 6 - j, "losses": j, "ties": 0},
                 "decklist": team} for j, team in enumerate(teams_per_event)]
        return httpx.Response(200, json=rows)

    client = lt.LimitlessClient(transport=httpx.MockTransport(handler), ttl=1800)
    lt.set_limitless_client(client)
    return client


@pytest.fixture
def md_session():
    get_regulation_config().set_session_regulation("reg_md_champs")


def _tools(smogon, pokeapi=None):
    mcp = FastMCP("t")
    register_usage_tools(mcp, smogon)
    register_meta_data_tools(mcp, smogon, pokeapi or AsyncMock(spec=PokeAPIClient))
    return {t.name: t.fn for t in mcp._tool_manager._tools.values()}


def _assert_chaos_spreads(result, key):
    """Spreads borrowed from Reg M-C chaos, labelled apart from the Limitless source."""
    assert result[key] == [{"nature": "Careful", "sps": {"hp": 32, "attack": 0, "defense": 2, "special_attack": 0,
                            "special_defense": 32, "speed": 0}, "format_system": "champions",
                            "spread_string": "Careful:32/0/2/0/32/0", "usage": 100.0,
                            "source": "smogon_chaos", "regulation": "reg_mc_champs"}]
    ds = result["spreads_data_source"]
    assert ds["type"] == "smogon_chaos" and ds["regulation"] == "reg_mc_champs"
    assert ds["requested_regulation"] == "reg_md_champs" and ds["regulation_mismatch"] is True
    assert ds["format"] == MC_FMT and ds["rating"] == 1630 and ds["month"]
    assert "/chaos/" in ds["url"] and MC_FMT in ds["url"]
    assert result["spreads_source_line"].startswith("Spreads: Smogon chaos stats, Reg M-C,")
    assert "Reg M-D has no Smogon stats yet; spreads are from Reg M-C and may differ" in result["spreads_source_line"]
    assert "Limitless" in result["spreads_note"] and "Reg M-C" in result["spreads_note"]
    assert any("Spreads come from Reg M-C" in w for w in result["warnings"])
    assert result["source_line"].startswith("Source: Limitless VGC")


# ---------- data priority ----------


async def test_exact_smogon_file_wins(md_session):
    _limitless()
    src = await resolve_meta_source(_smogon({MD_FMT, MC_FMT}), "reg_md_champs")
    assert src.kind == "smogon"
    assert src.data_source["type"] == "smogon_chaos"
    assert src.data_source["regulation"] == "reg_md_champs"
    assert src.data_source["regulation_mismatch"] is False


async def test_md_404_uses_limitless(md_session):
    _limitless()
    tools = _tools(_smogon({MC_FMT}))
    result = await tools["get_usage_stats"](pokemon_name="incineroar")
    assert result["data_source"]["type"] == "limitless"
    assert result["data_source"]["regulation"] == "reg_md_champs"
    assert result["data_source"]["events"] == 3 and result["data_source"]["lists"] == 6
    assert result["source_line"].startswith("Source: Limitless VGC, 3 Reg M-D events (6 team lists)")
    assert result["usage_percent"] == 100.0
    assert result["_meta"]["regulation_mismatch"] is False
    _assert_chaos_spreads(result, "spreads")

    sets = await tools["get_common_sets"](pokemon_name="incineroar")
    assert sets["data_source"]["type"] == "limitless"
    assert sets["_meta"]["source"] == "limitless"
    _assert_chaos_spreads(sets, "top_spreads")
    # usage/items stay Limitless-sourced
    assert {"name": "Sitrus Berry", "usage": 50.0} in sets["top_items"]
    top = await tools["get_top_pokemon"]()
    assert top["top_pokemon"][0] == {"name": "Incineroar", "usage_percent": 100.0, "top_cut_percent": 100.0}


async def test_both_fail_is_labelled_never_silent(md_session):
    # conftest's default Limitless client answers 503
    tools = _tools(_smogon({MC_FMT}))
    result = await tools["get_usage_stats"](pokemon_name="incineroar")
    assert result["_meta"]["regulation_mismatch"] is True
    assert result["_meta"]["regulation_used"] == "reg_mc_champs"
    assert result["_meta"]["requested_regulation"] == "reg_md_champs"
    assert result["data_source"]["regulation_mismatch"] is True
    assert "Reg M-D has no Smogon stats yet; showing Reg M-C" in result["source_line"]
    assert any("Reg M-D has no Smogon stats yet" in w for w in result["warnings"])
    assert any("Limitless unavailable" in w for w in result["warnings"])

    info = await tools["get_current_format_info"]()
    assert info["data_source"]["regulation_mismatch"] is True
    assert "showing Reg M-C" in info["notice"]


async def test_smogon_meta_always_carries_regulation_labels(md_session):
    stats = await _smogon({MC_FMT}).get_usage_stats()
    meta = stats["_meta"]
    assert (meta["regulation_used"], meta["requested_regulation"], meta["regulation_mismatch"]) == (
        "reg_mc_champs", "reg_md_champs", True)
    assert meta["data_source"]["url"].endswith(f"{MC_FMT}-1630.json")


# ---------- new tools ----------


async def test_meta_snapshot_from_limitless(md_session):
    _limitless()
    snap = await _tools(_smogon(set()))["get_meta_snapshot"]()
    usage = {r["species"]: r for r in snap["usage"]}
    assert usage["Incineroar"]["usage_pct"] == 100.0
    assert usage["Mega Garchomp Z"]["usage_pct"] == 50.0
    assert usage["Mega Garchomp Z"]["top_cut_pct"] == 50.0
    assert snap["sample"] == {"events": 3, "lists": 6}
    assert snap["standout_teams"][0]["placing"] == 1 and "Level: 50" in snap["standout_teams"][0]["paste"]
    assert snap["top_items"] and snap["data_source"]["type"] == "limitless"


async def test_meta_snapshot_from_exact_smogon(md_session):
    snap = await _tools(_smogon({MD_FMT}))["get_meta_snapshot"]()
    assert snap["data_source"]["type"] == "smogon_chaos"
    assert snap["usage"][0] == {"species": "Incineroar", "usage_pct": 50.0, "top_cut_pct": None}
    assert snap["source_line"] == snap["_meta"]["source_line"]


async def test_top_teams_mega_aware_with_paste(md_session):
    _limitless()
    result = await _tools(_smogon(set()))["get_top_teams"](pokemon="Mega Tatsugiri")
    assert result["appearances"] == 3 and result["total_lists"] == 6
    team = result["teams"][0]
    assert team["placing"] == 1 and "Mega Tatsugiri" in team["species"]
    assert team["event_url"].startswith("https://play.limitlesstcg.com/tournament/")
    assert "Tatsugiri-Stretchy @ Tatsugirinite" in team["paste"]
    assert "SPs" not in team["paste"] and "Tera" not in team["paste"]
    assert result["teammates"]["Incineroar"] == 100.0
    assert any("anecdotal" in w for w in result["warnings"])


async def test_top_teams_unknown_regulation():
    result = await _tools(_smogon(set()))["get_top_teams"](pokemon="incineroar", regulation="Reg ZZ")
    assert result["error"] == "invalid_parameter"


def _pokeapi():
    pokeapi = AsyncMock(spec=PokeAPIClient)
    stats = {
        "incineroar": BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
        "garchomp-mega-z": BaseStats(hp=108, attack=130, defense=85, special_attack=141, special_defense=85, speed=151),
        "tatsugiri-stretchy-mega": BaseStats(hp=68, attack=65, defense=90, special_attack=135, special_defense=125, speed=92),
        "garchomp": BaseStats(hp=108, attack=130, defense=95, special_attack=80, special_defense=85, speed=102),
        "sneasler": BaseStats(hp=80, attack=130, defense=60, special_attack=40, special_defense=80, speed=120),
    }
    types = {"incineroar": ["fire", "dark"], "sneasler": ["fighting", "poison"], "tatsugiri-stretchy-mega": ["dragon", "water"]}
    moves = {"flare-blitz": ("fire", 120, "physical"), "earthquake": ("ground", 100, "physical"),
             "dragon-claw": ("dragon", 80, "physical"), "draco-meteor": ("dragon", 130, "special"),
             "close-combat": ("fighting", 120, "physical"), "rock-slide": ("rock", 75, "physical"),
             "stomping-tantrum": ("ground", 75, "physical"), "knock-off": ("dark", 65, "physical"),
             "fake-out": ("normal", 40, "physical")}

    async def get_stats(name):
        return stats[name]

    async def get_types(name):
        return types.get(name, ["dragon", "ground"])

    async def get_move(name, user_name=None):
        if name not in moves:
            return Move(name=name, type="normal", category="status")
        t, p, c = moves[name]
        return Move(name=name, type=t, category=c, power=p, accuracy=100)

    pokeapi.get_base_stats.side_effect = get_stats
    pokeapi.get_pokemon_types.side_effect = get_types
    pokeapi.get_move.side_effect = get_move
    return pokeapi


async def test_optimise_spread_labels_every_opponent_assumed(md_session):
    _limitless()
    tools = _tools(_smogon(set()), _pokeapi())
    result = await tools["optimise_spread_vs_meta"](pokemon="sneasler", nature="jolly", top_n=3)
    assert "error" not in result, result
    assert result["assumptions"] == "Limitless team lists do not include Stat Points; opponent spreads are ASSUMED."
    assert result["opponents"], result
    for opp in result["opponents"]:
        assert opp["spread_label"] == "ASSUMED"
        assert "32 SP" in opp["spread_assumption"]
        assert opp["damage_pct"].endswith("%")
    sps = result["recommended_sps"]
    assert max(sps.values()) <= 32 and sum(sps.values()) <= 66
    assert "EVs:" in result["showdown_paste"]
    assert result["data_source"]["type"] == "limitless"
    assert result["source_line"].startswith("Source: Limitless VGC")


async def test_optimise_spread_applies_the_users_choice_scarf(md_session):
    _limitless()
    tools = _tools(_smogon(set()), _pokeapi())
    # Mega Garchomp Z: assumed Jolly 32 SP = 223 Speed. Jolly 32 SP Sneasler is 189, 283 with Scarf.
    plain = await tools["optimise_spread_vs_meta"](pokemon="sneasler", nature="jolly", item="White Herb", top_n=3)
    scarf = await tools["optimise_spread_vs_meta"](pokemon="sneasler", nature="jolly", item="Choice Scarf", top_n=3)

    def chomp(result):
        return next(o for o in result["opponents"] if o["species"] == "Mega Garchomp Z")

    assert chomp(plain)["outspeeds_them"] is False
    assert chomp(scarf)["outspeeds_them"] is True and chomp(scarf)["your_speed"] > 223
    assert not any("outspeed" in u["reason"] and u["species"] == "Mega Garchomp Z" for u in scarf["uncovered"])
    assert scarf["recommended_sps"]["speed"] < 32  # Scarf reaches the benchmark with fewer points


async def test_optimise_spread_rejects_mainline_and_throat_spray(md_session):
    _limitless()
    tools = _tools(_smogon(set()), _pokeapi())
    mainline = await tools["optimise_spread_vs_meta"](pokemon="sneasler", regulation="Reg F")
    assert mainline["error"] == "invalid_parameter"
    spray = await tools["optimise_spread_vs_meta"](pokemon="sneasler", item="Throat Spray")
    assert spray["error"] == "invalid_parameter" and "not available in Pokemon Champions" in spray["message"]


# ---------- Throat Spray legality ----------


@pytest.mark.parametrize("code", ["reg_ma_champs", "reg_mb_champs", "reg_mc_champs", "reg_md_champs"])
def test_throat_spray_banned_in_every_champions_reg(code):
    cfg = get_regulation_config()
    assert cfg.is_item_banned("Throat Spray", code)
    assert cfg.is_item_banned("throatspray", code)
    assert not cfg.is_item_banned("Sitrus Berry", code)


def test_throat_spray_allowed_in_mainline():
    assert not get_regulation_config().is_item_banned("Throat Spray", "reg_f")


def test_validate_team_rules_flags_throat_spray():
    mon = build_pokemon(
        name="incineroar",
        base_stats=BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
        types=["fire", "dark"], nature=Nature.CAREFUL, champions=True, item="Throat Spray",
    )
    team = Team()
    team.add_pokemon(mon)
    result = validate_team_rules(team, "reg_md_champs")
    assert result["valid"] is False
    assert result["banned_items"] == ["Throat Spray (incineroar)"]
    assert any("Item not usable" in v for v in result["violations"])


# ---------- Limitless spreads filled from the nearest chaos reg ----------


async def test_limitless_spreads_empty_when_species_missing_in_chaos(md_session):
    _limitless()
    tools = _tools(_smogon({MC_FMT}))
    sets = await tools["get_common_sets"](pokemon_name="garchomp")  # in lists, not in CHAOS
    assert sets["data_source"]["type"] == "limitless"
    assert sets["top_spreads"] == [] and "no Stat Points" in sets["spreads_note"]
    assert "spreads_data_source" not in sets


async def test_limitless_spreads_empty_when_chaos_fetch_fails(md_session):
    _limitless()
    smogon = _smogon(set())  # no chaos file for any reg
    tools = _tools(smogon)
    sets = await tools["get_common_sets"](pokemon_name="incineroar")
    usage = await tools["get_usage_stats"](pokemon_name="incineroar")
    for result, key in ((sets, "top_spreads"), (usage, "spreads")):
        assert result["data_source"]["type"] == "limitless"
        assert result[key] == [] and "no Stat Points" in result["spreads_note"]
        assert "spreads_data_source" not in result

    async def boom(*a, **k):
        raise httpx.ConnectError("down")

    smogon = _smogon({MC_FMT})  # M-C file exists, but the species fetch errors
    smogon.get_pokemon_usage = boom
    sets = await _tools(smogon)["get_common_sets"](pokemon_name="incineroar")
    assert sets["data_source"]["type"] == "limitless"
    assert sets["top_spreads"] == [] and "spreads_data_source" not in sets


async def test_exact_smogon_file_unchanged_no_spreads_source(md_session):
    _limitless()
    tools = _tools(_smogon({MD_FMT, MC_FMT}))
    sets = await tools["get_common_sets"](pokemon_name="incineroar")
    assert sets["data_source"]["type"] == "smogon_chaos"
    assert sets["data_source"]["regulation"] == "reg_md_champs"
    assert sets["top_spreads"] and "source" not in sets["top_spreads"][0]
    assert "spreads_data_source" not in sets and "spreads_source_line" not in sets


async def test_borrowed_spreads_over_sp_caps_are_dropped(md_session, monkeypatch):
    _limitless()
    chaos = json.loads(json.dumps(CHAOS))
    chaos["data"]["Incineroar"]["Spreads"] = {
        "Careful:33/0/0/0/32/0": 10,   # 33 in one stat
        "Careful:32/32/32/0/0/0": 10,  # 96 total
        "Careful:32/0/2/0/32/0": 10,   # legal, exactly 66
    }
    monkeypatch.setitem(globals(), "CHAOS", chaos)
    tools = _tools(_smogon({MC_FMT}))
    sets = await tools["get_common_sets"](pokemon_name="incineroar")
    assert [s["spread_string"] for s in sets["top_spreads"]] == ["Careful:32/0/2/0/32/0"]
    assert sets["spreads_data_source"]["regulation_mismatch"] is True


async def test_borrowed_spreads_leave_session_format_untouched(md_session):
    _limitless()
    smogon = _smogon({MC_FMT})
    tools = _tools(smogon)
    before = (smogon.current_format, smogon.current_month)
    sets = await tools["get_common_sets"](pokemon_name="incineroar")
    usage = await tools["get_usage_stats"](pokemon_name="incineroar")
    assert sets["spreads_data_source"]["regulation"] == "reg_mc_champs"
    assert usage["spreads_data_source"]["regulation"] == "reg_mc_champs"
    assert (smogon.current_format, smogon.current_month) == before
    assert smogon.check_data_freshness() is None
    # a later session-format call is still answered for Reg M-D, not M-C
    info = await tools["get_current_format_info"]()
    assert info["data_source"]["type"] == "limitless"
    assert info["data_source"]["regulation"] == "reg_md_champs"
    again = await tools["get_common_sets"](pokemon_name="incineroar")
    assert again["data_source"]["type"] == "limitless"
    assert again["_meta"]["regulation_used"] == "reg_md_champs"
    assert again["_meta"]["regulation_mismatch"] is False


# ---------- Pikalytics same-regulation ladder spreads ----------

from vgc_mcp_core.api import pikalytics as pk  # noqa: E402

PIKA_INCIN = (
    "| Data Updated | 2026-12-11 |\n"
    "Top on ladder: Careful nature (40.0%), 32 HP / 2 Atk / 32 SpD SP spread (20.5%), "
    "from in-game ranked data captured 2026-12-11.\n"
)


@pytest.fixture
def pika():
    calls = []

    def handler(request):
        calls.append(request.url.path)
        if request.url.path.endswith("/Incineroar"):
            return httpx.Response(200, text=PIKA_INCIN)
        return httpx.Response(404)

    pk.set_pikalytics_client(pk.PikalyticsClient(transport=httpx.MockTransport(handler)))
    yield calls
    pk.set_pikalytics_client(None)


async def test_pikalytics_spread_first_then_borrowed_chaos(md_session, pika):
    _limitless()
    smogon = _smogon({MC_FMT})
    before = (smogon.current_format, smogon.current_month)
    sets = await _tools(smogon)["get_common_sets"](pokemon_name="incineroar")
    first, second = sets["top_spreads"]
    assert first["source"] == "pikalytics_ladder" and first["regulation"] == "reg_md_champs"
    assert first["spread_string"] == "Careful:32/2/0/0/32/0" and first["usage"] == 20.5
    assert first["sps"]["hp"] == 32 and "not an observed set" in first["pairing_note"]
    assert second["source"] == "smogon_chaos" and second["regulation"] == "reg_mc_champs"
    ds = sets["spreads_data_source"]
    assert ds == {
        "type": "pikalytics_ladder", "regulation": "reg_md_champs", "requested_regulation": "reg_md_champs",
        "format": MD_FMT, "species": "Incineroar", "captured": "2026-12-11", "data_updated": "2026-12-11",
        "url": f"https://www.pikalytics.com/ai/pokedex/{MD_FMT}/Incineroar",
        "page_url": f"https://www.pikalytics.com/pokedex/{MD_FMT}/Incineroar",
        "regulation_mismatch": False, "attribution": "According to Pikalytics",
    }
    assert [d["type"] for d in sets["spreads_data_sources"]] == ["pikalytics_ladder", "smogon_chaos"]
    assert sets["spreads_data_sources"][1]["regulation_mismatch"] is True
    line = sets["spreads_source_line"]
    assert line.startswith("Spreads: According to Pikalytics, Reg M-D in-game ranked ladder")
    assert "captured 2026-12-11" in line and "Reg M-C" in line
    assert "Later spreads are from Reg M-C" in sets["spreads_note"]
    assert any("Later spreads come from Reg M-C" in w for w in sets["warnings"])
    assert sets["source_line"].startswith("Source: Limitless VGC")
    assert (smogon.current_format, smogon.current_month) == before
    assert pika == [f"/ai/pokedex/{MD_FMT}/Incineroar"]


async def test_pikalytics_only_when_no_chaos(md_session, pika):
    _limitless()
    usage = await _tools(_smogon(set()))["get_usage_stats"](pokemon_name="incineroar")
    assert [s["source"] for s in usage["spreads"]] == ["pikalytics_ladder"]
    assert usage["spreads_data_sources"] == [usage["spreads_data_source"]]
    assert usage["spreads_data_source"]["regulation_mismatch"] is False
    assert "Reg M-C" not in usage["spreads_source_line"]
    assert not any("Spreads come from" in w for w in usage["warnings"])


async def test_pikalytics_miss_keeps_borrowed_chaos(md_session, pika):
    _limitless()
    sets = await _tools(_smogon({MC_FMT}))["get_common_sets"](pokemon_name="garchomp")  # 404 + not in chaos
    assert sets["top_spreads"] == [] and "spreads_data_source" not in sets


# ---------- name resolution ----------

FLOETTE = _mon("floette", "Floette-Eternal", "Floettite", "Flower Veil", "Modest", ["Light of Ruin", "Moonblast"])
RAICHU_X = _mon("raichu", "Raichu", "Raichunite X", "Lightning Rod", "Timid", ["Thunderbolt"])
RAICHU_Y = _mon("raichu", "Raichu", "Raichunite Y", "Lightning Rod", "Timid", ["Thunderbolt"])


@pytest.mark.parametrize("name", ["floette", "Floette", "Floette-Eternal", "floette eternal", "Floette-Mega"])
async def test_plain_floette_resolves_to_mega(md_session, name):
    _limitless(teams_per_event=(TEAM_A + [FLOETTE], TEAM_B))
    tools = _tools(_smogon(set()))
    sets = await tools["get_common_sets"](pokemon_name=name)
    assert sets["pokemon"] == "Mega Floette", sets
    assert sets["usage_percent"] == 50.0
    assert sets.get("resolved_from") == (None if name == "Floette-Mega" else name)
    usage = await tools["get_usage_stats"](pokemon_name=name)
    assert usage["name"] == "Mega Floette"
    teams = await tools["get_top_teams"](pokemon=name)
    assert teams["appearances"] == 3 and teams["pokemon"] == "Mega Floette"


async def test_mega_raichu_names_and_did_you_mean(md_session):
    _limitless(teams_per_event=(TEAM_A + [RAICHU_X], TEAM_B + [RAICHU_Y]))
    tools = _tools(_smogon(set()))
    for name in ("Raichu-Mega-Y", "Mega Raichu Y", "mega-raichu-y"):
        sets = await tools["get_common_sets"](pokemon_name=name)
        assert sets["pokemon"] == "Mega Raichu Y", sets
    amb = await tools["get_common_sets"](pokemon_name="raichu")
    assert amb["error"] == "pokemon_not_found"
    assert amb["did_you_mean"] == ["Mega Raichu X", "Mega Raichu Y"]
    assert (await tools["get_usage_stats"](pokemon_name="raichu"))["did_you_mean"]
    assert (await tools["suggest_teammates"](pokemon_name="raichu"))["did_you_mean"]


async def test_plain_entry_wins_over_megas(md_session):
    plain = _mon("raichu", "Raichu", "Focus Sash", "Lightning Rod", "Timid", ["Fake Out"])
    _limitless(teams_per_event=(TEAM_A + [RAICHU_Y], TEAM_B + [plain]))
    sets = await _tools(_smogon(set()))["get_common_sets"](pokemon_name="raichu")
    assert sets["pokemon"] == "Raichu" and "resolved_from" not in sets
    assert sets["top_items"] == [{"name": "Focus Sash", "usage": 100.0}]


async def test_pikalytics_tries_mega_then_base_name(md_session):
    calls = []

    def handler(request):
        calls.append(request.url.path.rsplit("/", 1)[-1])
        if request.url.path.endswith("/Floette-Eternal"):
            return httpx.Response(200, text=PIKA_INCIN.replace("Careful", "Modest"))
        return httpx.Response(404)

    pk.set_pikalytics_client(pk.PikalyticsClient(transport=httpx.MockTransport(handler)))
    try:
        _limitless(teams_per_event=(TEAM_A + [FLOETTE], TEAM_B))
        sets = await _tools(_smogon(set()))["get_common_sets"](pokemon_name="floette")
    finally:
        pk.set_pikalytics_client(None)
    assert calls == ["Floette-Mega", "Floette-Eternal"]
    assert sets["top_spreads"][0]["nature"] == "Modest"
    assert sets["spreads_data_source"]["species"] == "Floette-Eternal"


async def test_common_sets_label_base_and_mega_abilities(md_session):
    """Team lists record Mega Floette's base ability (Flower Veil); calcs use
    Fairy Aura. The usage row is kept and labelled, the Mega ability is added."""
    _limitless(teams_per_event=(TEAM_A + [FLOETTE], TEAM_B))
    tools = _tools(_smogon(set()))
    sets = await tools["get_common_sets"](pokemon_name="floette")
    flower_veil = next(a for a in sets["top_abilities"] if a["name"] == "Flower Veil")
    assert flower_veil["usage"] == 100.0  # usage figure untouched
    assert sets["top_abilities_form"] == "base"
    assert sets["base_form_abilities"] == sets["top_abilities"]
    assert sets["mega_form"] == "floette-mega"
    assert sets["mega_ability"] == "Fairy Aura"
    assert "Fairy Aura" in sets["ability_note"] and "pre-Mega" in sets["ability_note"]

    plain = await tools["get_common_sets"](pokemon_name="incineroar")
    assert "mega_ability" not in plain and "top_abilities_form" not in plain
