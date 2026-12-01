"""Tests for the zero-config regulation auto-detection.

These exercise the workflow where a user mentions a Pokemon and the server
flips into the right regulation/format system without any explicit
"use Champions" / "set regulation X" command.
"""

import pytest

from vgc_mcp_core.models.pokemon import BaseStats, Nature, PokemonBuild
from vgc_mcp_core.rules.format_detect import detect_champions_format
from vgc_mcp_core.rules.regulation_loader import RegulationConfig
from vgc_mcp_core.rules.regulation_router import auto_detect_regulation
from vgc_mcp_core.team.manager import TeamManager


@pytest.fixture
def cfg():
    return RegulationConfig()


def test_mega_mention_auto_sets_champions(cfg, live_champions_code):
    assert not cfg.session_set_explicitly
    result = auto_detect_regulation(["Mega Manectric", "Garchomp"], cfg)
    assert result["action"] == "set"
    assert result["regulation"] == live_champions_code
    assert cfg.current_regulation == live_champions_code
    assert cfg.get_format_system() == "champions"


def test_auto_detected_session_is_respected_by_later_calc(cfg):
    auto_detect_regulation(["Mega Manectric"], cfg)

    # Amoonguss is legal in both systems and would be ambiguous in isolation.
    # Once the session is Champions, a downstream pure calc must keep it there.
    assert detect_champions_format("amoonguss", cfg=cfg) is True


def test_explicit_set_blocks_subsequent_auto_detect(cfg):
    # User explicitly picked Reg F; a later Mega mention must NOT override it.
    cfg.set_session_regulation("reg_f", by_user=True)
    assert cfg.session_set_explicitly is True

    result = auto_detect_regulation(["Mega Manectric"], cfg)
    assert result["action"] == "skipped"
    assert cfg.current_regulation == "reg_f"
    assert cfg.get_format_system() == "mainline"


def test_one_restricted_auto_sets_reg_g(cfg):
    result = auto_detect_regulation(["Kyogre", "Incineroar", "Amoonguss"], cfg)
    assert result["action"] == "set"
    assert result["regulation"] == "reg_g"
    assert cfg.current_regulation == "reg_g"


def test_two_restricteds_auto_set_reg_i(cfg):
    result = auto_detect_regulation(
        ["Calyrex-Shadow-Rider", "Koraidon", "Urshifu-Rapid-Strike"], cfg
    )
    assert result["action"] == "set"
    assert result["regulation"] == "reg_i"
    assert cfg.current_regulation == "reg_i"


def test_team_manager_auto_detects_on_add(live_champions_code):
    """Adding a Pokemon to the team triggers auto-detection and surfaces it."""
    cfg = RegulationConfig()
    cfg.clear_session_override()  # ensure clean state

    tm = TeamManager()
    pb = PokemonBuild(
        name="manectric-mega",
        base_stats=BaseStats(
            hp=70, attack=75, defense=80,
            special_attack=135, special_defense=80, speed=135,
        ),
        nature=Nature.TIMID,
        ability="Intimidate",
    )
    success, _msg, data = tm.add_pokemon(pb)
    assert success
    auto = data.get("regulation_auto_detected")
    assert auto is not None, "TeamManager should surface auto-detected regulation"
    assert auto["regulation"] == live_champions_code
    assert auto["format_system"] == "champions"
    assert auto["stat_units"] == "Stat Points (SPs)"
    assert auto["confidence"] == "high"


def test_auto_detect_records_result_on_config(cfg, live_champions_code):
    auto_detect_regulation(["Mega Salamence"], cfg)
    last = cfg.last_auto_detection
    assert last is not None
    assert last["regulation"] == live_champions_code
    assert last["action"] == "set"


def test_clear_session_override_resets_auto_detect_flag(cfg):
    cfg.set_session_regulation("reg_f", by_user=True)
    assert cfg.session_set_explicitly

    cfg.clear_session_override()
    assert not cfg.session_set_explicitly
    assert cfg.last_auto_detection is None


def test_read_only_detect_does_not_persist_but_auto_variant_does():
    from vgc_mcp_core.rules.format_detect import auto_detect_champions_format

    ro_cfg = RegulationConfig()
    assert detect_champions_format("Mega Manectric", cfg=ro_cfg) is True
    assert ro_cfg.session_regulation is None  # read-only: nothing persisted

    mut_cfg = RegulationConfig()
    assert auto_detect_champions_format("Mega Manectric", cfg=mut_cfg) is True
    assert mut_cfg.session_regulation is not None  # build/team flows persist
