"""MCP Apps v4 "pro": roll-threshold / Avoid-2HKO / freed-SP survival solver,
offensive KO solver, Speed lock, meta check, searchable pickers, 9 languages,
follow-up render guidance and v4 card URIs. Offline: PokeAPI and Smogon are mocks."""

import asyncio
import json
import re
from unittest.mock import AsyncMock

import pytest
from mcp.server.fastmcp import FastMCP

from tests.test_mcp_apps_v3 import CHAMPS, REVIEW_BASES, REVIEW_MOVES, base_variant
from vgc_mcp.tools import render_tools as rt
from vgc_mcp.tools.render_tools import register_render_tools
from vgc_mcp.ui import CARDS, UI_ASSET_VERSION, load_card_html, resource_uri
from vgc_mcp.ui.i18n import LANGS, local_name, names_data, resolve_lang, strings, t, to_canonical
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.calc.roll_math import (
    after_first_hit,
    rolls_survived,
    speed_to_beat,
    two_hit_ko_chance,
)
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools import damage_handlers

BASES = {
    **REVIEW_BASES,
    "kingambit": (BaseStats(hp=100, attack=135, defense=120, special_attack=60, special_defense=85, speed=50), ["Dark", "Steel"]),
    "milotic": (BaseStats(hp=95, attack=60, defense=79, special_attack=100, special_defense=125, speed=81), ["Water"]),
    "okidogi": (BaseStats(hp=88, attack=128, defense=115, special_attack=58, special_defense=86, speed=80), ["Poison", "Fighting"]),
}
MOVES = {
    **REVIEW_MOVES,
    "close-combat": Move(name="close-combat", power=120, type="fighting", category=MoveCategory.PHYSICAL, accuracy=100, pp=5, priority=0),
    "protect": Move(name="protect", power=0, type="normal", category=MoveCategory.STATUS, accuracy=100, pp=10, priority=4),
}
LEARNSET = ["earthquake", "dragon-claw", "rock-slide", "protect", "swords-dance", "stomping-tantrum"]


def make_api() -> AsyncMock:
    client = AsyncMock(spec=PokeAPIClient)

    async def base(name):
        return BASES[name.lower()][0]

    async def types_of(name):
        return BASES[name.lower()][1]

    async def move(name, user_name=None):
        return MOVES[name.lower().replace(" ", "-")]

    async def abilities(name):
        return {"garchomp": ["sand-veil", "rough-skin"], "incineroar": ["blaze", "intimidate"]}.get(name, ["Pressure"])

    async def pokemon(name):
        return {"moves": [{"move": {"name": m}} for m in LEARNSET]} if name == "garchomp" else {"moves": []}

    client.get_base_stats = AsyncMock(side_effect=base)
    client.get_pokemon_types = AsyncMock(side_effect=types_of)
    client.get_move = AsyncMock(side_effect=move)
    client.get_pokemon_abilities = AsyncMock(side_effect=abilities)
    client.get_pokemon = AsyncMock(side_effect=pokemon)
    return client


@pytest.fixture
def api():
    return make_api()


def render_tool(api, team_manager, smogon=None, name="render_damage_calc"):
    mcp = FastMCP("test")
    register_render_tools(mcp, api, smogon, team_manager)
    return {t.name: t for t in mcp._tool_manager._tools.values()}[name]


@pytest.fixture
def tool(api, team_manager):
    return render_tool(api, team_manager)


@pytest.fixture
def mc_session():
    get_regulation_config().set_session_regulation("reg_mc_champs")


@pytest.fixture
def reg_f_session():
    get_regulation_config().set_session_regulation("reg_f")


SINGLE = {**CHAMPS, "is_spread": False, "defender_spread": "0/0/0/0/0/0"}
WEAK = {"attacker_nature": "modest", "attacker_spread": "0/0/0/0/0/32", "attacker_item": "None", "is_spread": True}
ATK = dict(attacker_nature="adamant", attacker_sps="2/32/0/0/0/32", attacker_item="choice-scarf",
           attacker_ability="rough-skin")


async def rolls_for(api, defender_sps, defender_item="sitrus-berry", is_spread=False, **atk):
    """Direct engine call: (rolls, defender HP) for Garchomp EQ into Careful Incineroar."""
    r = await damage_handlers.calculate_damage_output(
        api, None, attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
        **(atk or ATK), defender_nature="careful", defender_sps=defender_sps, defender_item=defender_item,
        defender_ability="intimidate", use_smogon_spreads=False, num_defender_spreads=1, is_spread=is_spread,
    )
    return [int(x) for x in r["all_rolls"]], int(r["defender_hp"])


def with_point(spread: str, idx: int, delta: int) -> str:
    vals = [int(x) for x in spread.split("/")]
    vals[idx] += delta
    return "/".join(map(str, vals))


# ------------------------------------------------------------------ roll math


def test_two_hit_math_sitrus_and_leftovers():
    hp = 200
    assert after_first_hit(hp, 120, None) == 80
    assert after_first_hit(hp, 120, "sitrus-berry") == 130  # <= 100 HP left -> +50 once
    assert after_first_hit(hp, 90, "sitrus-berry") == 110  # above half: no berry
    assert after_first_hit(hp, 120, "leftovers") == 92  # +12 end of turn
    assert after_first_hit(hp, 210, "sitrus-berry") <= 0  # a KO is never healed
    rolls = [100] * 16
    assert two_hit_ko_chance(rolls, hp) == 100.0
    assert two_hit_ko_chance(rolls, hp, "sitrus-berry") == 0.0
    assert two_hit_ko_chance([99] * 16, hp, "leftovers") == 0.0
    assert rolls_survived(list(range(190, 206)), hp) == 10


def test_speed_to_beat_percentiles():
    dist = [{"speed": 80, "usage": 50.0}, {"speed": 100, "usage": 30.0}, {"speed": 120, "usage": 20.0}]
    assert speed_to_beat(dist, 50) == 80
    assert speed_to_beat(dist, 75) == 100
    assert speed_to_beat(dist, 90) == 120 and speed_to_beat(dist, 100) == 120


# ------------------------------------------------------------- D1: survival


@pytest.mark.parametrize("threshold,k", [("100", 16), ("93.75", 15), ("87.5", 14), ("81.25", 13)])
async def test_threshold_solver_is_minimal(tool, api, mc_session, threshold, k):
    sv = (await tool.fn(**SINGLE, solve_survival=True, survival_threshold=threshold)).structuredContent["survival"]
    assert sv["survives"] and sv["threshold"] == threshold and sv["rolls_survived"] >= k
    rolls, hp = await rolls_for(api, sv["spread"])
    assert rolls_survived(rolls, hp) >= k
    for idx in (0, 2):  # one HP point less, one Def point less: below the threshold
        if int(sv["spread"].split("/")[idx]) > 0:
            rolls, hp = await rolls_for(api, with_point(sv["spread"], idx, -1))
            assert rolls_survived(rolls, hp) < k, (threshold, idx)
    assert sv["engine_calls"] <= rt.SOLVER_CALL_LIMIT


async def test_lower_thresholds_need_no_more_bulk(tool, mc_session):
    totals = []
    for th in ("100", "93.75", "87.5", "81.25"):
        sv = (await tool.fn(**SINGLE, solve_survival=True, survival_threshold=th)).structuredContent["survival"]
        totals.append(sv["hp"] + sv["defense"])
    assert totals == sorted(totals, reverse=True)


async def test_v3_answer_unchanged_by_the_staircase(tool, mc_session):
    sv = (await tool.fn(**SINGLE, solve_survival=True)).structuredContent["survival"]
    assert (sv["hp"], sv["defense"]) == (19, 32) and sv["engine_calls"] <= 3 * 33


@pytest.mark.parametrize("item", ["sitrus-berry", "leftovers", "None"])
async def test_avoid_2hko_with_recovery_items(tool, api, mc_session, item):
    # Modest 0 Atk spread EQ: two hits KO a bare Incineroar, a bulky one lives
    args = {**SINGLE, **WEAK, "defender_item": item}
    result = await tool.fn(**args, solve_survival=True, survival_threshold="avoid_2hko")
    sv = result.structuredContent["survival"]
    held = None if item == "None" else item
    atk = dict(ATK, attacker_nature="modest", attacker_sps="0/0/0/0/0/32", attacker_item=None, is_spread=True)
    assert sv["survives"], sv["label"]
    assert sv["two_hko_chance"] == 0 and "Sitrus Berry" in sv["assumption"]
    rolls, hp = await rolls_for(api, sv["spread"], defender_item=held, **atk)
    assert two_hit_ko_chance(rolls, hp, held) == 0
    for idx in (0, 2):
        if int(sv["spread"].split("/")[idx]) > 0:
            rolls, hp = await rolls_for(api, with_point(sv["spread"], idx, -1), defender_item=held, **atk)
            assert two_hit_ko_chance(rolls, hp, held) > 0, (item, idx)
    assert "avoids the 2HKO" in sv["label"] and "Sitrus Berry heals" in result.content[0].text


async def test_sitrus_needs_no_more_bulk_than_no_item(tool, mc_session):
    base = {**SINGLE, **WEAK}
    totals = {}
    for item in ("sitrus-berry", "None"):
        sv = (await tool.fn(**{**base, "defender_item": item}, solve_survival=True,
                            survival_threshold="avoid_2hko")).structuredContent["survival"]
        totals[item] = sv["hp"] + sv["defense"]
    assert totals["sitrus-berry"] < totals["None"]


async def test_freed_sps_when_already_bulky(tool, mc_session):
    sv = (await tool.fn(**{**SINGLE, "defender_spread": "32/0/32/0/2/0"}, solve_survival=True)).structuredContent["survival"]
    assert sv["already_survives"] and (sv["hp"], sv["defense"]) == (19, 32)
    assert sv["freed"] == 64 - 51 and sv["frees_label"] == "Frees 13 SPs for Speed/Offense"
    assert sv["spread"] == "19/0/32/0/2/0"


async def test_mainline_threshold_respects_ev_steps(tool, api, reg_f_session):
    args = {**SINGLE, "attacker_spread": "4/252/0/0/0/252", "defender_spread": "0/0/0/0/76/0"}
    sv = (await tool.fn(**args, solve_survival=True, survival_threshold="93.75")).structuredContent["survival"]
    assert sv["survives"] and sv["unit"] == "EV" and sv["budget"] == 508 - 76
    for v in (sv["hp"], sv["defense"]):
        assert v == 0 or (v - 4) % 8 == 0 and v <= 252


# ------------------------------------------------------------- D1: KO solver


async def ohko_rolls(api, atk_sps, **over):
    kw = dict(attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
              attacker_nature="adamant", attacker_sps=atk_sps, attacker_item="choice-band",
              attacker_ability="rough-skin", defender_nature="careful", defender_sps="0/0/0/0/0/0",
              defender_item=None, defender_ability="blaze", use_smogon_spreads=False, num_defender_spreads=1)
    kw.update(over)
    r = await damage_handlers.calculate_damage_output(api, None, **kw)
    return [int(x) for x in r["all_rolls"]], int(r["defender_hp"])


KO_ARGS = {**SINGLE, "attacker_item": "choice-band", "attacker_spread": "0/0/0/0/0/32",
           "defender_item": "None", "defender_ability": "blaze"}


@pytest.mark.parametrize("goal", ["ohko_100", "ohko_93.75", "2hko_100"])
async def test_ko_solver_is_minimal(tool, api, mc_session, goal):
    ko = (await tool.fn(**KO_ARGS, solve_ko=goal)).structuredContent["ko_solver"]
    assert ko["stat"] == "Atk" and ko["unit"] == "SP" and ko["engine_calls"] <= rt.KO_CALL_LIMIT
    if not ko["possible"]:
        assert "Can't" in ko["label"] and ko["closest"]["investment"] == 32
        return
    rolls, hp = await ohko_rolls(api, ko["spread"])
    assert rt.ko_ok(goal, rolls, hp, None)
    if ko["investment"] > 0:
        rolls, hp = await ohko_rolls(api, with_point(ko["spread"], 1, -1))
        assert not rt.ko_ok(goal, rolls, hp, None)


async def test_ko_solver_reports_impossible(tool, mc_session):
    args = {**KO_ARGS, "attacker_item": "None", "defender_spread": "32/0/32/0/2/0"}
    ko = (await tool.fn(**args, solve_ko="ohko_100")).structuredContent["ko_solver"]
    assert ko["possible"] is False and ko["closest"]["rolls_ko"] < 16 and "even at 32 Atk SPs" in ko["label"]


async def test_ko_solver_mainline_ev_caps(tool, reg_f_session):
    args = {**KO_ARGS, "attacker_spread": "252/0/4/0/0/252"}
    ko = (await tool.fn(**args, solve_ko="2hko_100")).structuredContent["ko_solver"]
    assert ko["unit"] == "EV" and ko["budget"] == 508 - 508 + 0 or ko["budget"] <= 252
    if ko["possible"]:
        assert ko["investment"] <= ko["budget"] and (ko["investment"] == 0 or (ko["investment"] - 4) % 8 == 0)


async def test_hits_defense_moves_solve_spa_vs_def(team_manager, mc_session):
    tool = render_tool(make_api(), team_manager)
    args = dict(attacker_name="gardevoir", defender_name="amoonguss", move_name="psyshock",
                attacker_nature="modest", attacker_spread="0/0/0/0/0/32", attacker_item="None",
                attacker_ability="trace", defender_nature="calm", defender_spread="0/0/0/0/0/0",
                defender_item="None", defender_ability="regenerator", use_smogon_spreads=False)
    data = (await tool.fn(**args, solve_ko="2hko_100", solve_survival=True)).structuredContent
    assert data["ko_solver"]["stat"] == "SpA" and data["survival"]["stat"] == "Def"


# ------------------------------------------------------------- D2: Speed lock


def fake_smogon(stall: set[str] | None = None, offline: bool = False):
    smogon = AsyncMock()
    usage = {
        "garchomp": {"spreads": [{"nature": "Jolly", "sps": dict(hp=2, attack=32, defense=0, special_attack=0, special_defense=0, speed=32)}],
                     "items": {"Choice Scarf": 60}, "abilities": {"Rough Skin": 90}, "moves": {"Earthquake": 90, "Protect": 50}},
        "flutter-mane": {"spreads": [{"nature": "Timid", "sps": dict(hp=0, attack=0, defense=0, special_attack=32, special_defense=2, speed=32)}],
                         "items": {"Choice Specs": 50}, "abilities": {"Protosynthesis": 100}, "moves": {"Moonblast": 99}},
        "koraidon": {"spreads": [{"nature": "Adamant", "sps": dict(hp=2, attack=32, defense=0, special_attack=0, special_defense=0, speed=32)}],
                     "items": {"Life Orb": 50}, "abilities": {"Orichalcum Pulse": 100}, "moves": {"Close Combat": 90, "Flare Blitz": 60}},
        "gardevoir": {"spreads": [{"nature": "Modest", "sps": dict(hp=32, attack=0, defense=0, special_attack=32, special_defense=0, speed=2)}],
                      "items": {"Nothing": 10}, "abilities": {"Trace": 100}, "moves": {"Psyshock": 80, "Moonblast": 70}},
        "amoonguss": {"spreads": [{"nature": "Relaxed", "sps": dict(hp=32, attack=0, defense=32, special_attack=0, special_defense=2, speed=0)}],
                      "items": {"Rocky Helmet": 50}, "abilities": {"Regenerator": 100}, "moves": {"Protect": 99}},
        "incineroar": {"spreads": [{"nature": "Careful", "sps": dict(hp=32, attack=2, defense=10, special_attack=0, special_defense=20, speed=2)}],
                       "items": {"Sitrus Berry": 50}, "abilities": {"Intimidate": 100}, "moves": {"Flare Blitz": 90}},
    }
    ranked = ["incineroar", "flutter-mane", "garchomp", "koraidon", "gardevoir", "amoonguss"]

    async def usage_stats(*a, **k):
        if offline:
            raise RuntimeError("offline")
        return {"data": {n: {"usage": 0.5 - i * 0.05} for i, n in enumerate(ranked)},
                "_meta": {"format": "gen9championsvgc2026regmc", "month": "2026-11", "rating": 1630}}

    async def pokemon_usage(name, *a, **k):
        if stall and name in stall:
            await asyncio.sleep(30)
        return {**usage[name], "usage_percent": 40.0}

    async def speed_dist(name, base, *a, **k):
        return {"distribution": [{"speed": 80, "usage": 60.0}, {"speed": 90, "usage": 30.0}, {"speed": 100, "usage": 10.0}]}

    smogon.get_usage_stats = AsyncMock(side_effect=usage_stats)
    smogon.get_pokemon_usage = AsyncMock(side_effect=pokemon_usage)
    smogon.get_speed_distribution = AsyncMock(side_effect=speed_dist)
    return smogon


@pytest.mark.parametrize("target,beat", [("incineroar:90", 90), ("incineroar", 80), ("ガオガエン:100", 100), ("85", 85)])
async def test_speed_lock_reserves_speed_then_solves_bulk(api, team_manager, mc_session, target, beat):
    tool = render_tool(api, team_manager, fake_smogon())
    args = {**SINGLE, **WEAK}
    sv = (await tool.fn(**args, solve_survival=True, speed_target=target)).structuredContent["survival"]
    speed = sv["speed"]
    assert speed["beat"] == beat and speed["possible"]
    assert speed["stat_value"] > beat
    inv = speed["investment"]
    if inv > 0:  # one Speed point less no longer outspeeds (Careful Incineroar, base 60)
        assert rt.calculate_speed_sp(60, 31, inv - 1, 50, rt.Nature.CAREFUL) <= beat
    spread = [int(x) for x in sv["spread"].split("/")] if sv["spread"] else None
    assert sv["budget"] == 66 - inv
    if sv["survives"]:
        assert spread[5] == inv and spread[0] + spread[2] <= 66 - inv


async def test_unreachable_speed_target_still_solves_bulk(api, team_manager, mc_session):
    tool = render_tool(api, team_manager, fake_smogon())
    sv = (await tool.fn(**{**SINGLE, **WEAK}, solve_survival=True, speed_target="150")).structuredContent["survival"]
    assert sv["speed"]["possible"] is False and sv["speed_met"] is False and "can't outspeed 150" in sv["speed"]["label"]


async def test_speed_lock_cant_do_both_reports_trade_off(api, team_manager, mc_session):
    tool = render_tool(api, team_manager, fake_smogon())
    sv = (await tool.fn(**SINGLE, solve_survival=True, speed_target="32 SP")).structuredContent["survival"]
    assert sv["survives"] is False and sv["cant_both"] and sv["without_speed"]["survives"]
    assert "Can't do both" in sv["label"]


async def test_speed_target_errors_are_clear(tool, mc_session):
    result = await tool.fn(**SINGLE, solve_survival=True, speed_target="incineroar:90")  # no Smogon client
    assert result.isError and "speed_target" in result.structuredContent["message"]
    result = await tool.fn(**SINGLE, solve_survival=True, speed_target="40 SP")
    assert result.isError and "0-32" in result.structuredContent["message"]


async def test_speed_benchmarks_in_structured_content(api, team_manager, mc_session):
    tool = render_tool(api, team_manager, fake_smogon())
    sb = (await tool.fn(**CHAMPS)).structuredContent["speed_benchmarks"]
    assert sb["percentiles"] == [50, 75, 90, 100] and sb["pokemon"][0]["value"] == "incineroar"


# ------------------------------------------------------------- D2: meta check


async def test_meta_check_rows_and_verdicts(api, team_manager, mc_session):
    tool = render_tool(api, team_manager, fake_smogon())
    result = await tool.fn(**CHAMPS, meta_check=True)
    mc = result.structuredContent["meta_check"]
    assert mc["available"] and not mc["timed_out"]
    assert 3 <= len(mc["rows"]) <= rt.META_ATTACKERS  # amoonguss only has Protect: dropped
    assert all(r["attacker"] != "incineroar" for r in mc["rows"])  # never the defender itself
    assert {r["verdict"] for r in mc["rows"]} <= {"ohko", "roll", "2hko", "lives"}
    eq = next(r for r in mc["rows"] if r["attacker"] == "garchomp")
    assert eq["move"] == "Earthquake" and eq["set"] == "Jolly 2/32/0/0/0/32 SP"  # Protect skipped
    text = result.content[0].text
    for r in mc["rows"]:
        assert r["display_en"] in text and r["verdict_label"] in text
    assert mc["engine_calls"] <= rt.META_ATTACKERS * rt.META_MOVES


async def test_meta_check_respects_the_deadline(api, team_manager, mc_session, monkeypatch):
    monkeypatch.setattr(rt, "META_DEADLINE_S", 0.5)
    tool = render_tool(api, team_manager, fake_smogon(stall={"koraidon"}))
    started = asyncio.get_running_loop().time()
    mc = (await asyncio.wait_for(tool.fn(**CHAMPS, meta_check=True), 10)).structuredContent["meta_check"]
    assert asyncio.get_running_loop().time() - started < 5
    assert mc["timed_out"] and all(r["attacker"] != "koraidon" for r in mc["rows"])


async def test_meta_check_offline_fallback(api, team_manager, mc_session):
    tool = render_tool(api, team_manager, fake_smogon(offline=True))
    result = await tool.fn(**CHAMPS, meta_check=True)
    assert not result.isError
    assert result.structuredContent["meta_check"] == {"available": False, "rows": [], "message": "Meta data unavailable."}
    assert "Meta data unavailable." in result.content[0].text


# ------------------------------------------------------------- D3: pickers


async def test_picker_groups(tool, mc_session):
    data = (await tool.fn(**CHAMPS)).structuredContent
    pk = data["pickers"]
    assert [g["key"] for g in pk["move"]] == ["common", "all_moves"]
    assert pk["move"][0]["options"][0] == {"value": "Earthquake", "label": "Earthquake"}
    all_moves = {o["value"] for o in pk["move"][1]["options"]}
    assert {"Dragon Claw", "Rock Slide", "Swords Dance"} <= all_moves and "Earthquake" not in all_moves
    assert sorted(o["value"] for o in pk["attacker_ability"][0]["options"]) == ["Rough Skin", "Sand Veil"]
    assert pk["attacker_item"][0]["options"][0]["value"] == "None"
    items = {o["value"] for o in pk["items_all"]}
    assert {"Sitrus Berry", "Choice Scarf", "Leftovers", "Garchompite"} <= items
    assert "Gengarite" in items and "Blue Orb" not in items  # Champions: legal Mega Stones only
    assert "Editor options" in (await tool.fn(**CHAMPS)).content[0].text
    assert "Dragon Claw" not in (await tool.fn(**CHAMPS)).content[0].text  # option lists stay out of the text


async def test_mainline_items_have_no_mega_stones(tool, reg_f_session):
    data = (await tool.fn(**{**SINGLE, "attacker_spread": "4/252/0/0/0/252", "defender_spread": None})).structuredContent
    items = {o["value"] for o in data["pickers"]["items_all"]}
    assert "Choice Scarf" in items and "Garchompite" not in items


@pytest.mark.parametrize("field,value,needle", [
    ("defender_item", "Sitrus Bery", "Unknown item"),
    ("attacker_ability", "Rough Skinn", "Unknown ability"),
    ("move_name", "Earthquak", "Unknown move"),
])
async def test_unknown_names_are_rejected(tool, mc_session, field, value, needle):
    result = await tool.fn(**{**CHAMPS, field: value})
    assert result.isError and needle in result.structuredContent["message"]
    assert result.structuredContent.get("suggestions")


def test_card_uses_comboboxes_not_free_text():
    html = load_card_html("damage-calc")
    for marker in ('setAttribute("role", "combobox")', 'setAttribute("role", "listbox")',
                   'setAttribute("role", "option")', '"aria-activedescendant"', '"aria-expanded"',
                   '"ArrowDown"', '"ArrowUp"', '"Enter"', '"Escape"', 'A.combobox({ id: "ed-move"'):
        assert marker in html, marker
    assert "<datalist" not in html and 'list="ed-move-list"' not in html
    # values sent to the tool come from the chosen option, never the typed text
    # v5: abilities are a native <select> of the species' abilities (value = a listed option)
    assert "S.cb.move.value()" in html and 'S.cb[pre + "item"].value()' in html and '$(pre + "ability").value' in html
    assert '$("ed-move").value' not in html and '$(pre + "item").value' not in html
    assert "input.value = selected ? selected.label" in html  # blur / Escape restore the chosen option
    assert re.search(r"\.cb-opt \{[^}]*min-height: 44px", html)


# ------------------------------------------------------------- D4: languages


@pytest.mark.parametrize("kind,local,canonical,lang", [
    ("species", "ガブリアス", "garchomp", "ja"), ("species", "Carchacrok", "garchomp", "fr"),
    ("species", "Knakrack", "garchomp", "de"), ("species", "한카리아스", "garchomp", "ko"),
    ("species", "烈咬陆鲨", "garchomp", "zh-Hans"), ("species", "烈咬陸鯊", "garchomp", "zh-Hant"),
    ("move", "Erdbeben", "earthquake", "de"), ("move", "じしん", "earthquake", "ja"), ("move", "Séisme", "earthquake", "fr"),
    ("item", "こだわりスカーフ", "choice-scarf", "ja"), ("item", "Baie Sitrus", "sitrus-berry", "fr"),
    ("item", "Ｃｈｏｉｃｅ　Ｓｃａｒｆ", "choice-scarf", "en"),  # full-width: NFKC
    ("ability", "위협", "intimidate", "ko"), ("ability", "威吓", "intimidate", "zh-Hans"),
    ("nature", "いじっぱり", "adamant", "ja"), ("nature", "Firme", "adamant", "es"),
])
def test_localized_names_map_to_canonical_ids(kind, local, canonical, lang):
    assert to_canonical(kind, local) == (canonical, lang)


def test_unknown_names_pass_through():
    assert to_canonical("species", "urshifu-rapid-strike") == ("urshifu-rapid-strike", None)
    assert local_name("species", "urshifu-rapid-strike", "ja") == "ウーラオス (Rapid Strike)"
    assert local_name("move", "not-a-move", "ja") == "not-a-move"
    assert resolve_lang("ja-JP") == "ja" and resolve_lang("zh-TW") == "zh-Hant" and resolve_lang("xx") is None


async def test_japanese_inputs_match_the_english_calc(tool, mc_session):
    en = (await tool.fn(**CHAMPS)).structuredContent
    ja_args = {**CHAMPS, "attacker_name": "ガブリアス", "defender_name": "ガオガエン", "move_name": "じしん",
               "attacker_item": "こだわりスカーフ", "defender_item": "オボンのみ", "attacker_ability": "さめはだ",
               "defender_ability": "いかく", "attacker_nature": "いじっぱり", "defender_nature": "しんちょう"}
    result = await tool.fn(**ja_args)
    ja = result.structuredContent
    assert not result.isError, ja
    assert ja["lang"] == "ja" and base_variant(ja)["rolls"] == base_variant(en)["rolls"]
    assert ja["defender"]["hp"] == 198 and ja["attacker"]["display"] == "ガブリアス"
    assert ja["defender"]["labels"]["item"] == "オボンのみ" and ja["move"]["display"] == "じしん"
    assert ja["inputs"]["move_name"] == "Earthquake" and ja["inputs"]["lang"] == "ja"  # round trip stays canonical
    assert ja["headline"].startswith("確定2発") or "発" in ja["headline"]
    text = result.content[0].text
    assert "**攻撃側:**" in text and "ガブリアス (Garchomp)" in text and "じしん (Earthquake)" in text


async def test_lang_param_overrides_detection_and_is_validated(tool, mc_session):
    data = (await tool.fn(**CHAMPS, lang="fr")).structuredContent
    assert data["lang"] == "fr" and data["attacker"]["display"] == "Carchacrok"
    assert data["natures"][0]["label"] == local_name("nature", "Hardy", "fr")
    assert (await tool.fn(**CHAMPS, lang="klingon")).isError


def test_ui_strings_complete_for_all_languages():
    table = strings()
    assert set(table) == set(LANGS)
    en = table["en"]
    for lang in LANGS:
        assert set(table[lang]) == set(en), (lang, set(en) ^ set(table[lang]))
        for key, text in en.items():
            assert set(re.findall(r"{(\w+)}", table[lang][key])) == set(re.findall(r"{(\w+)}", text)), (lang, key)
            assert table[lang][key].strip(), (lang, key)
    assert t("ja", "missing-key") == "missing-key" and t("xx", "legal") == "Legal"  # English fallback


def test_names_data_is_lean_and_offline():
    data = names_data()
    assert data["langs"] == list(LANGS)
    assert len(data["species"]) >= 1025 and len(data["move"]) >= 900 and len(data["nature"]) == 25
    assert all(len(v) == len(LANGS) for v in data["item"].values())
    from importlib.resources import files
    size = len(files("vgc_mcp.ui").joinpath("i18n_names.json").read_bytes())
    assert size < 400_000


def test_cards_inline_the_label_table_and_a_language_selector():
    labels = json.dumps(strings()["ja"]["legal"], ensure_ascii=False)
    for card in CARDS:
        html = load_card_html(card)
        assert labels in html and 'A.langSelect("lang"' in html and "A.setLang(data.lang" in html
    damage = load_card_html("damage-calc")
    assert "recalc({ lang: code })" in damage  # names follow via tools/call, labels switch at once


async def test_team_and_speed_cards_take_lang(api, team_manager, mc_session):
    speed = render_tool(api, team_manager, name="render_speed_tiers")
    data = (await speed.fn(entries=[{"name": "ガブリアス"}, {"name": "incineroar"}], your_pokemon="ガブリアス")).structuredContent
    assert data["lang"] == "ja" and data["entries"][0]["name"] == "garchomp"
    assert data["views"]["normal"]["order"][0]["display_local"] == "ガブリアス"
    assert (await speed.fn(entries=[{"name": "garchomp"}], lang="tlh")).isError


# ------------------------------------------------------------- D5: descriptions


@pytest.mark.parametrize("name", ["render_damage_calc", "render_team_card", "render_speed_tiers"])
def test_descriptions_carry_follow_up_guidance(api, team_manager, name):
    desc = render_tool(api, team_manager, name=name).description
    assert "ui/update-model-context" in desc and "don't re-render" in desc
    assert "new matchup" in desc and "answer questions about the shown card in text" in desc
    assert "lang" in desc and len(desc) <= 700


def test_damage_description_names_the_modes(tool):
    for mode in ("solve_survival", "survival_threshold", "speed_target", "solve_ko", "meta_check"):
        assert mode in tool.description


def test_no_new_model_visible_tools():
    from vgc_mcp.profiles import FULL_TOOL_COUNT
    from vgc_mcp.server import mcp

    names = {t.name for t in asyncio.run(mcp.list_tools())}
    assert len(names) == FULL_TOOL_COUNT == 216
    assert {n for n in names if n.startswith("render_")} == {"render_damage_calc", "render_team_card", "render_speed_tiers", "render_spread_lab"}


# ------------------------------------------------------------- D6: v4 URIs


def test_card_uris_are_versioned():
    # v5 bumped the cards (language switch fix, dropdown pickers); hosts cache by URI
    assert UI_ASSET_VERSION == "v7"
    assert resource_uri("damage-calc") == "ui://vgc-mcp/damage-calc/v7.html"
    assert resource_uri("team-card") == "ui://vgc-mcp/team-card/v7.html"
    assert resource_uri("speed-tiers") == "ui://vgc-mcp/speed-tiers/v7.html"


# ------------------------------------------------------------- addendum A: accessibility


def test_hp_bar_is_a_progressbar_with_values():
    html = load_card_html("damage-calc")
    assert 'role="progressbar" aria-valuemin="0" aria-valuemax="100" id="hpbar"' in html
    assert 'hb.setAttribute("aria-valuenow"' in html and 'hb.setAttribute("aria-valuetext", t("hp_valuetext"' in html


def test_pills_are_pressed_buttons_with_localized_labels():
    html = load_card_html("damage-calc")
    assert 'b.setAttribute("aria-pressed", pressed ? "true" : "false")' in html
    assert 't("thr_aria"' in html and 't("ko_aria"' in html and 'aria-label", t("language")' in html


@pytest.mark.parametrize("card", list(CARDS))
def test_one_polite_live_region_per_card(card):
    html = load_card_html(card)
    assert html.count("aria-live") == 1 and 'id="live" class="sr-only" role="status" aria-live="polite"' in html
    assert ".sr-only {" in html and "announce: function" in html


def test_errors_stay_role_alert_and_results_are_announced():
    html = load_card_html("damage-calc")
    assert 'class="alert hidden" role="alert"' in html
    assert 'A.announce(opts.meta && data.meta_check' in html and 't("solver_done")' in html


# ------------------------------------------------------------- addendum B: sync badge


def test_update_model_context_is_awaited_with_a_timeout():
    html = load_card_html("damage-calc")
    start = html.index("updateModelContext: function")
    body = html[start:html.index("announce: function", start)]
    assert 'request("ui/update-model-context"' in body and "CONTEXT_TIMEOUT_MS" in body
    assert "return true; }, function () { return false;" in body  # id-matched answer or error/timeout


def test_synced_badge_only_after_success():
    html = load_card_html("damage-calc")
    start = html.index("trackSync: function")
    body = html[start:html.index("copyText: function", start)]
    # v5: the pill text is painted from the stored outcome (paintSync), so a language switch repaints it
    ok_at, synced_at = body.index("if (ok) {"), body.index("syncState = { ok: true")
    assert ok_at < synced_at < body.index("} else if (host) {")
    assert "syncState = { ok: false }" in body and "reducedMotion()" in body and "A.announce(badge.textContent)" in body
    paint = html[html.index("function paintSync"):html.index("function notify")]
    assert 'VGCApp.t("synced"' in paint and 'VGCApp.t("not_synced")' in paint
    assert "prefers-reduced-motion: reduce) { .sync-badge.pulse { animation: none; }" in html


@pytest.mark.parametrize("card", list(CARDS))
def test_every_context_update_drives_the_badge(card):
    html = load_card_html(card)
    calls = html.count("A.updateModelContext(")
    assert calls >= 1 and html.count("A.trackSync(A.updateModelContext(") == calls
    assert 'id="sync-badge"' in html


# ------------------------------------------------------------- addendum C: copy


def _roundtrip(paste):
    from vgc_mcp_core.formats.showdown import parse_showdown_pokemon
    return parse_showdown_pokemon(paste)


async def test_champions_pokepaste_round_trips(tool, mc_session):
    result = await tool.fn(**CHAMPS)
    pp = result.structuredContent["pokepaste"]
    assert pp["attacker"].splitlines()[:4] == ["Garchomp @ Choice Scarf", "Ability: Rough Skin", "Level: 50",
                                               "SPs: 2 HP / 32 Atk / 32 Spe"]
    assert "Adamant Nature" in pp["attacker"] and pp["attacker"].endswith("- Earthquake")
    atk, dfn = _roundtrip(pp["attacker"]), _roundtrip(pp["defender"])
    assert atk.species == "Garchomp" and atk.item == "Choice Scarf" and atk.ability == "Rough Skin"
    assert atk.sps == {"hp": 2, "atk": 32, "def": 0, "spa": 0, "spd": 0, "spe": 32} and atk.moves == ["Earthquake"]
    assert dfn.sps == {"hp": 28, "atk": 0, "def": 2, "spa": 0, "spd": 10, "spe": 26} and dfn.nature.lower() == "careful"
    assert pp["both"] == pp["attacker"] + "\n\n" + pp["defender"]
    text = result.content[0].text
    assert pp["both"] in text and result.structuredContent["matchup_text"] in text


async def test_mainline_pokepaste_round_trips_with_tera(tool, reg_f_session):
    args = {**SINGLE, "attacker_spread": "4/252/0/0/0/252", "defender_spread": "252/0/4/0/252/0",
            "attacker_tera_type": "Ground"}
    pp = (await tool.fn(**args)).structuredContent["pokepaste"]
    assert "EVs: 4 HP / 252 Atk / 252 Spe" in pp["attacker"] and "Tera Type: Ground" in pp["attacker"]
    atk = _roundtrip(pp["attacker"])
    assert atk.sps is None and atk.evs["atk"] == 252 and atk.tera_type == "Ground" and atk.level == 50


async def test_matchup_text_is_calc_style_per_toggle(tool, mc_session):
    data = (await tool.fn(**CHAMPS)).structuredContent
    v = base_variant(data)
    assert v["matchup_text"] == data["matchup_text"]
    assert v["matchup_text"].startswith("Adamant 2/32/0/0/0/32 SP Garchomp @ Choice Scarf (Rough Skin) Earthquake vs. ")
    assert "152-180 (76.7% - 90.9%)" in v["matchup_text"] and v["ko_label"] in v["matchup_text"]
    crit = next(x for x in data["variants"] if x["key"] == "crit1_hh0_screen0")
    assert "[crit" in crit["matchup_text"]


async def test_team_pokepaste_round_trips(api, team_manager, mc_session):
    from tests.test_mcp_apps import PASTE
    from vgc_mcp_core.formats.showdown import parse_showdown_team

    tool = render_tool(api, team_manager, name="render_team_card")
    result = await tool.fn(paste=PASTE)
    data = result.structuredContent
    assert not result.isError, data
    team = parse_showdown_team(data["pokepaste"])
    assert [p.species for p in team] == [s["display"] for s in data["slots"]]
    assert data["pokepaste"] in result.content[0].text


def test_copy_buttons_and_clipboard_fallback():
    for card in ("damage-calc", "team-card"):
        html = load_card_html(card)
        assert 'id="copy-paste"' in html and "A.copyText(" in html and 'id="copy-fallback"' in html
    html = load_card_html("damage-calc")
    assert 'id="copy-matchup"' in html and "S.data.pokepaste.both" in html and "v.matchup_text" in html
    start = html.index("copyText: function")
    body = html[start:html.index("el: function", start)]
    clip, exec_, manual = body.index("navigator.clipboard.writeText"), body.index('execCommand("copy")'), body.index('A.t("copy_manual")')
    assert exec_ < clip  # manual() fallback is defined first, used when writeText rejects or is missing
    assert "then(done, manual)" in body and "ta.select()" in body and manual > 0
    assert 'A.announce(A.t("copied"))' in body


# ------------------------------------------------------------- review fixes (Codex, v4)


async def test_speed_lock_on_a_fully_allocated_spread(tool, mc_session):
    # 32/0/32/0/2/0 + 10 Spe SP would be 76 total if checked with the reserved Speed
    result = await tool.fn(**{**SINGLE, "defender_spread": "32/0/32/0/2/0"}, solve_survival=True, speed_target="10 SP")
    assert not result.isError, result.structuredContent
    sv = result.structuredContent["survival"]
    assert sv["already_survives"] and sv["survives"] and sv["spread"] == "19/0/32/0/2/10"
    assert sum(int(x) for x in sv["spread"].split("/")) <= 66


@pytest.mark.parametrize("name,lang,ident", [
    ("Charge", "fr", "tackle"), ("Charge", None, "charge"), ("Charge", "en", "charge"),
    ("Barrage", "fr", "block"), ("Barrage", None, "barrage"),
])
def test_localized_collisions_honour_the_requested_language(name, lang, ident):
    assert to_canonical("move", name, lang)[0] == ident


async def test_lang_fr_disambiguates_in_the_tool(api, team_manager, mc_session):
    calls = []
    tool = render_tool(api, team_manager)
    real = api.get_move.side_effect

    async def spy(name, user_name=None):
        calls.append(name)
        return MOVES["earthquake"] if name.lower() in ("tackle", "charge") else await real(name, user_name)

    api.get_move.side_effect = spy
    await tool.fn(**{**CHAMPS, "move_name": "Charge"}, lang="fr")
    assert calls[0] == "tackle"
    calls.clear()
    await tool.fn(**{**CHAMPS, "move_name": "Charge"})
    assert calls[0] == "Charge"


async def test_team_pokepaste_keeps_ivs(api, team_manager, reg_f_session):
    from vgc_mcp_core.formats.showdown import parse_showdown_team

    paste = ("Amoonguss @ Rocky Helmet\nAbility: Regenerator\nEVs: 252 HP / 156 Def / 100 SpD\n"
             "Relaxed Nature\nIVs: 0 Atk / 0 Spe\n- Spore\n\n"
             "Incineroar @ Sitrus Berry\nAbility: Intimidate\nEVs: 252 HP / 4 Atk / 252 SpD\nCareful Nature\n- Fake Out")
    tool = render_tool(api, team_manager, name="render_team_card")
    data = (await tool.fn(paste=paste, regulation="reg_f")).structuredContent
    assert "IVs: 0 Atk / 0 Spe" in data["pokepaste"], data
    amoonguss = parse_showdown_team(data["pokepaste"])[0]
    assert amoonguss.ivs["atk"] == 0 and amoonguss.ivs["spe"] == 0 and amoonguss.ivs["hp"] == 31


async def test_off_species_ability_is_flagged_not_called_legal(tool, mc_session):
    result = await tool.fn(**{**CHAMPS, "attacker_ability": "intimidate"})
    data = result.structuredContent
    groups = data["pickers"]["attacker_ability"]
    assert [g["key"] for g in groups] == ["legal_abilities", "not_legal_ability"]
    assert "Intimidate" not in {o["value"] for o in groups[0]["options"]}
    assert groups[1]["options"][0]["value"] == "Intimidate" and data["attacker"]["ability_legal"] is False
    assert "not one of Garchomp's abilities" in result.content[0].text
    assert data["defender"]["ability_legal"] is True


# ------------------------------------------------------------- addendum 2: Intimidate


IMON = dict(defender_name="incineroar", move_name="earthquake", defender_nature="careful",
            defender_spread="28/0/2/0/10/26", defender_item="sitrus-berry", defender_ability="intimidate",
            use_smogon_spreads=False)


async def core_rolls(api, attacker, ability, move="earthquake", item=None, **stages):
    r = await damage_handlers.calculate_damage_output(
        api, None, attacker_name=attacker, attacker_nature="serious", attacker_sps="0/32/0/32/0/0",
        attacker_ability=ability, attacker_item=item, defender_name="incineroar", move_name=move,
        defender_nature="careful", defender_sps="28/0/2/0/10/26", defender_item="sitrus-berry",
        defender_ability="intimidate", use_smogon_spreads=False, num_defender_spreads=1, **stages)
    return [int(x) for x in r["all_rolls"]], r


def card_args(attacker, ability, move="earthquake", item="None", **extra):
    return {**IMON, "attacker_name": attacker, "attacker_ability": ability, "move_name": move,
            "attacker_nature": "serious", "attacker_spread": "0/32/0/32/0/0", "attacker_item": item, **extra}


async def card(tool, *a, **extra):
    data = (await tool.fn(**card_args(*a, **extra))).structuredContent
    return base_variant(data)["rolls"], data


@pytest.mark.parametrize("attacker,ability,move,item,stages,key", [
    ("garchomp", "rough-skin", "earthquake", None, {"attacker_attack_stage": -1}, "default"),
    ("kingambit", "defiant", "earthquake", None, {"attacker_attack_stage": 1}, "defiant"),
    ("milotic", "competitive", "moonblast", None, {"attacker_special_attack_stage": 2}, "competitive"),
    ("garchomp", "rough-skin", "earthquake", "clear-amulet", {}, "blocked"),
    ("garchomp", "rough-skin", "earthquake", "white-herb", {}, "blocked"),
    ("milotic", "competitive", "earthquake", "white-herb", {}, "blocked"),
    ("milotic", "competitive", "moonblast", "white-herb", {"attacker_special_attack_stage": 2}, "blocked"),
    ("kingambit", "defiant", "earthquake", "white-herb", {"attacker_attack_stage": 1}, "defiant"),
    ("garchomp", "inner-focus", "earthquake", None, {}, "blocked"),
    ("okidogi", "guard-dog", "earthquake", None, {"attacker_attack_stage": 1}, "guard_dog"),
])
async def test_intimidate_rules_card_matches_core(api, team_manager, mc_session, attacker, ability, move, item, stages, key):
    tool = render_tool(api, team_manager)
    rolls, data = await card(tool, attacker, ability, move, item or "None")
    expected, _ = await core_rolls(api, attacker, ability, move, item, **stages)
    assert rolls == expected
    iv = data["intimidate"]
    assert iv["key"] == key and iv["applied"]
    auto, raw = await core_rolls(api, attacker, ability, move, item, apply_defender_intimidate=True)
    assert auto == expected and raw["intimidate"]["key"] == key  # the core's own opt-in, same numbers
    if key == "blocked":
        assert "(blocked)" in iv["label"]
    text = (await tool.fn(**card_args(attacker, ability, move, item or "None"))).content[0].text
    assert f"**Intimidate:** {iv['label']}" in text


async def test_competitive_still_loses_atk_on_physical_moves(api, team_manager, mc_session):
    rolls, data = await card(render_tool(api, team_manager), "milotic", "competitive", "earthquake")
    expected, _ = await core_rolls(api, "milotic", "competitive", "earthquake", attacker_attack_stage=-1)
    assert rolls == expected and data["intimidate"]["label"] == "Competitive (-1 Atk, +2 SpA)"


async def test_manual_stage_and_toggle_never_double_apply(api, team_manager, mc_session):
    tool = render_tool(api, team_manager)
    manual, data = await card(tool, "garchomp", "rough-skin", attacker_stage=-1)
    assert manual == (await core_rolls(api, "garchomp", "rough-skin", attacker_attack_stage=-1))[0]  # -1, not -2
    assert data["intimidate"]["status"] == "manual_stage" and not data["intimidate"]["applied"]
    off, data = await card(tool, "garchomp", "rough-skin", apply_intimidate=False)
    assert off == (await core_rolls(api, "garchomp", "rough-skin"))[0]
    assert data["intimidate"]["status"] == "off" and "toggled off" in data["intimidate"]["text"]
    boosted, _ = await card(tool, "garchomp", "rough-skin", attacker_stage=2, apply_intimidate=True)
    assert boosted == (await core_rolls(api, "garchomp", "rough-skin", attacker_attack_stage=2))[0]


async def test_no_intimidate_no_change(api, team_manager, mc_session):
    tool = render_tool(api, team_manager)
    rolls, data = await card(tool, "garchomp", "rough-skin", defender_ability="blaze")
    plain = await damage_handlers.calculate_damage_output(
        api, None, attacker_name="garchomp", attacker_nature="serious", attacker_sps="0/32/0/32/0/0",
        attacker_ability="rough-skin", defender_name="incineroar", move_name="earthquake", defender_nature="careful",
        defender_sps="28/0/2/0/10/26", defender_item="sitrus-berry", defender_ability="blaze",
        use_smogon_spreads=False, num_defender_spreads=1)
    assert rolls == [int(x) for x in plain["all_rolls"]] and data["intimidate"] is None


async def test_special_attacker_without_competitive_unaffected(api, team_manager, mc_session):
    rolls, data = await card(render_tool(api, team_manager), "flutter-mane", "protosynthesis", "moonblast")
    assert rolls == (await core_rolls(api, "flutter-mane", "protosynthesis", "moonblast"))[0]
    assert data["intimidate"]["key"] == "default"  # -1 Atk only, irrelevant to Moonblast


async def test_garchomp_incineroar_regression_with_and_without_intimidate(tool, api, mc_session):
    off = (await tool.fn(**CHAMPS)).structuredContent  # apply_intimidate=False
    v = base_variant(off)
    assert off["defender"]["hp"] == 198 and (v["min_damage"], v["max_damage"]) == (152, 180)
    assert (v["min_percent"], v["max_percent"]) == (76.7, 90.9)
    on = (await tool.fn(**{**CHAMPS, "apply_intimidate": None})).structuredContent
    w = base_variant(on)
    direct = await damage_handlers.calculate_damage_output(
        api, None, attacker_name="garchomp", defender_name="incineroar", move_name="earthquake",
        attacker_nature="adamant", attacker_sps="2/32/0/0/0/32", attacker_item="choice-scarf",
        attacker_ability="rough-skin", defender_nature="careful", defender_sps="28/0/2/0/10/26",
        defender_item="sitrus-berry", defender_ability="intimidate", is_spread=True,
        use_smogon_spreads=False, num_defender_spreads=1, attacker_attack_stage=-1)
    assert w["rolls"] == [int(x) for x in direct["all_rolls"]]
    assert (w["min_damage"], w["max_damage"], w["min_percent"], w["max_percent"]) == (102, 120, 51.5, 60.6)
    assert w["ko_label"] == "Guaranteed 2HKO"
    assert on["intimidate"]["label"] == "Intimidate (-1 Atk)" and on["matchup_text"].startswith("-1 Adamant")


async def test_solvers_and_meta_use_the_intimidate_state(api, team_manager, mc_session):
    tool = render_tool(api, team_manager, fake_smogon())
    data = (await tool.fn(**{**SINGLE, "apply_intimidate": None}, solve_survival=True, solve_ko="ohko_100",
                          meta_check=True)).structuredContent
    assert "Intimidate (-1 Atk)" in data["survival"]["note"] and data["ko_solver"]["intimidate"] == "Intimidate (-1 Atk)"
    off = (await tool.fn(**SINGLE, solve_survival=True)).structuredContent["survival"]
    assert data["survival"]["hp"] + data["survival"]["defense"] < off["hp"] + off["defense"]
    mc = data["meta_check"]
    assert "Intimidate is applied to each attacker" in mc["note"]
    eq = next(r for r in mc["rows"] if r["attacker"] == "garchomp")
    assert eq["intimidate"] == "Intimidate (-1 Atk)"


def test_card_has_intimidate_badge_and_toggle():
    html = load_card_html("damage-calc")
    assert 'id="int-box"' in html and 'role="group" aria-labelledby="int-label"' in html
    assert "apply_intimidate: S.intimidate !== false" in html and "recalc({ intimidate: true })" in html
    assert 'b.setAttribute("aria-pressed", on ? "true" : "false")' in html and 'badge.setAttribute("aria-label"' in html


# ------------------------------------------------------------- re-review fixes (Codex, v4)


async def test_explicit_stage_zero_overrides_intimidate(tool, mc_session):
    auto = base_variant((await tool.fn(**{**CHAMPS, "apply_intimidate": None})).structuredContent)
    data = (await tool.fn(**{**CHAMPS, "apply_intimidate": None, "attacker_stage": 0})).structuredContent
    v = base_variant(data)
    assert (auto["min_damage"], auto["max_damage"]) == (102, 120)
    assert (v["min_damage"], v["max_damage"], v["min_percent"], v["max_percent"]) == (152, 180, 76.7, 90.9)
    assert data["intimidate"]["status"] == "manual_stage" and data["inputs"]["attacker_stage"] == 0
    assert (await tool.fn(**{**CHAMPS, "apply_intimidate": None})).structuredContent["inputs"]["attacker_stage"] is None


@pytest.mark.parametrize("stage", [-1, 0, 2])
async def test_core_and_card_honour_explicit_stages_with_intimidate_on(api, team_manager, mc_session, stage):
    both, raw = await core_rolls(api, "garchomp", "rough-skin", attacker_attack_stage=stage, apply_defender_intimidate=True)
    plain, _ = await core_rolls(api, "garchomp", "rough-skin", attacker_attack_stage=stage)
    assert both == plain and raw["intimidate"]["overridden"] == ["atk"]  # never stage + (-1)
    rolls, _ = await card(render_tool(api, team_manager), "garchomp", "rough-skin", attacker_stage=stage, apply_intimidate=True)
    assert rolls == both


async def test_core_omitted_stage_still_auto_applies(api, mc_session):
    auto, raw = await core_rolls(api, "garchomp", "rough-skin", apply_defender_intimidate=True)
    assert auto == (await core_rolls(api, "garchomp", "rough-skin", attacker_attack_stage=-1))[0]
    assert raw["intimidate"]["overridden"] == []
    # existing callers (no apply flag) are unchanged: omitted stage = 0, no Intimidate
    assert (await core_rolls(api, "garchomp", "rough-skin"))[0] == (await core_rolls(api, "garchomp", "rough-skin", attacker_attack_stage=0))[0]


def test_card_keeps_auto_vs_manual_stage_and_sends_canonical_ids():
    html = load_card_html("damage-calc")
    assert 'if (side === "attacker") stages.push(opt("", t("stage_auto")));' in html
    assert 'if (sv !== "") args[side + "_stage"]' in html  # "Auto" omits the stage on recalc
    assert "canonical_inputs: true" in html


def spy_moves(api, alias):
    calls = []
    real = api.get_move.side_effect

    async def spy(name, user_name=None):
        calls.append(name)
        return MOVES["earthquake"] if name.lower() in alias else await real(name, user_name)

    api.get_move.side_effect = spy
    return calls


async def test_fr_round_trip_keeps_the_selected_move(api, team_manager, mc_session):
    calls = spy_moves(api, {"barrage", "block"})
    tool = render_tool(api, team_manager)
    first = (await tool.fn(**{**CHAMPS, "move_name": "Pilonnage"}, lang="fr")).structuredContent
    assert calls[0] == "barrage" and first["inputs"]["move_name"] == "Barrage" and first["inputs"]["canonical_inputs"]
    calls.clear()
    again = (await tool.fn(**first["inputs"])).structuredContent  # the card replays its inputs
    assert calls[0] == "Barrage" and again["inputs"]["move_name"] == "Barrage" and again["lang"] == "fr"


async def test_ja_round_trip_reproduces_the_card(tool, mc_session):
    first = (await tool.fn(**{**CHAMPS, "attacker_name": "ガブリアス", "move_name": "じしん"})).structuredContent
    assert first["lang"] == "ja" and first["inputs"]["move_name"] == "Earthquake"
    again = (await tool.fn(**first["inputs"])).structuredContent
    assert again["lang"] == "ja" and base_variant(again)["rolls"] == base_variant(first)["rolls"]
    assert again["attacker"]["display"] == "ガブリアス"
