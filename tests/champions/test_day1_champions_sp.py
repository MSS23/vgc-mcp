"""Day-1 Champions regression (2 Dec 2026): Heatran Stat Points were ignored.

The session had no regulation (server restart), Heatran was not on the M-C
roster, so detection fell to mainline Reg F, the SP strings were never parsed
and a Reg F EV spread from April filled the calc. These tests pin the fixes:
explicit SPs force Champions, a mainline usage spread never fills a Champions
build, and the Smogon client never walks mainline formats for Champions.
"""

from unittest.mock import AsyncMock, MagicMock

import pytest

from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.format_detect import detect_champions_format, inferred_regulation
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools import damage_handlers

HEATRAN = BaseStats(hp=91, attack=90, defense=106, special_attack=130, special_defense=106, speed=77)
EARTH_POWER = Move(name="earth-power", type="ground", category=MoveCategory.SPECIAL, power=90, accuracy=100)

# What Smogon's Reg F file would hand back: a mainline (EV) spread.
REG_F_SPREAD = {
    "nature": "Calm", "evs": {"hp": 252, "attack": 0, "defense": 4, "special_attack": 0,
                              "special_defense": 252, "speed": 0},
    "usage": 30.0, "item": "Leftovers", "ability": "Flash Fire",
}


def fake_pokeapi():
    api = MagicMock()
    api.get_base_stats = AsyncMock(return_value=HEATRAN)
    api.get_pokemon_types = AsyncMock(return_value=["fire", "steel"])
    api.get_pokemon_abilities = AsyncMock(return_value=["flash-fire", "flame-body"])
    api.get_move = AsyncMock(return_value=EARTH_POWER)
    return api


@pytest.fixture
def session():
    cfg = get_regulation_config()
    cfg.clear_session_override()
    yield cfg
    cfg.clear_session_override()


async def calc(monkeypatch, *, smogon_spread=None, **kwargs):
    async def one(_smogon, _name):
        return dict(smogon_spread) if smogon_spread else None

    async def many(_smogon, _name, limit=1):
        return [dict(smogon_spread)] if smogon_spread else []

    monkeypatch.setattr(damage_handlers, "_shared_get_common_spread", one)
    monkeypatch.setattr(damage_handlers, "_shared_get_common_spreads", many)
    return await damage_handlers.calculate_damage_output(
        fake_pokeapi(), None, attacker_name="heatran", defender_name="heatran",
        move_name="earth-power", attacker_ability="flash-fire", defender_ability="flash-fire",
        **kwargs,
    )


def test_heatran_detects_md(session):
    assert "reg_md_champs" in session.list_regulation_codes()
    assert session.session_regulation is None
    # Heatran is on the M-D roster, so the name alone resolves to Champions
    # whenever M-D (or a later Champions reg keeping Heatran) is live.
    if session.active_regulation("champions") == "reg_md_champs":
        assert detect_champions_format("heatran", "heatran") is True
        assert inferred_regulation() == "reg_md_champs"


def test_explicit_sps_force_champions_even_for_a_mainline_guess(session):
    # Flutter Mane alone infers mainline Reg F; Stat Points override that.
    assert detect_champions_format("flutter-mane") is False
    assert detect_champions_format("flutter-mane", sp_spread=True) is True
    assert session.get_format_system(inferred_regulation()) == "champions"


async def test_sps_honoured_under_md(session, monkeypatch):
    session.set_session_regulation("reg_md_champs")
    result = await calc(monkeypatch, smogon_spread=REG_F_SPREAD, attacker_nature="modest",
                        attacker_sps="0/0/0/32/2/32", defender_sps="32/0/2/0/32/0")
    assert result["format_system"] == "champions"
    assert "SPs: 32 SpA / 2 SpD / 32 Spe" in result["attacker_showdown_paste"]
    assert "SPs: 32 HP / 2 Def / 32 SpD" in result["defender_showdown_paste"]
    assert "EVs:" not in result["attacker_showdown_paste"]


async def test_sps_honoured_when_session_reg_lacks_the_species(session, monkeypatch):
    session.set_session_regulation("reg_mc_champs")  # Heatran is not on M-C
    result = await calc(monkeypatch, attacker_nature="modest", attacker_sps="0/0/0/32/2/32")
    assert result["format_system"] == "champions"
    assert "SPs: 32 SpA / 2 SpD / 32 Spe" in result["attacker_showdown_paste"]
    assert any("not legal in reg_mc_champs" in n for n in result["champions_notices"])


async def test_no_champions_usage_gives_zero_sp_not_reg_f_evs(session, monkeypatch):
    session.set_session_regulation("reg_md_champs")
    result = await calc(monkeypatch, smogon_spread=REG_F_SPREAD)
    assert result["format_system"] == "champions"
    assert "EVs:" not in result["defender_showdown_paste"]
    assert "SPs:" not in result["defender_showdown_paste"]  # all zero: no SP line
    assert any("No Champions usage data yet for heatran" in n for n in result["champions_notices"])


async def test_sps_rejected_in_an_explicit_mainline_session(session, monkeypatch):
    session.set_session_regulation("reg_f")
    result = await calc(monkeypatch, attacker_sps="0/0/0/32/2/32")
    assert result.get("success") is False
    assert "Champions-only" in result["message"]


def test_render_card_reads_sp_suffix():
    from vgc_mcp.tools.render_tools import _says_sp, parse_spread

    assert _says_sp("Modest 0/0/0/32/2/32 SP")
    assert _says_sp("0/0/0/32/2/32 sps")
    assert not _says_sp("0/0/0/32/2/32")
    assert not _says_sp("4/0/0/252/0/252 EV")
    assert parse_spread("Modest 0/0/0/32/2/32 SP", champions=True)["unit"] == "SP"


async def test_smogon_never_walks_mainline_formats_for_champions(session):
    calls = []

    async def fetch(month, fmt, rating):
        calls.append(fmt)
        return {"data": {}} if "regf" in fmt else None  # only Reg F "exists"

    client = SmogonStatsClient(regulation_config=session)
    client._try_fetch_stats = fetch  # type: ignore[method-assign]
    session.set_session_regulation("reg_md_champs")
    with pytest.raises(Exception):
        await client.get_usage_stats()
    assert calls and all("champions" in f for f in calls)
    assert not any("regf" in f for f in calls)
    # Short walk: 2 months x 2 ratings x 4 Champions formats at most.
    assert len(calls) <= 16
