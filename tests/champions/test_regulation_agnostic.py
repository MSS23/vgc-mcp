"""Adding a Champions regulation is a data-only change.

Injects a fake Champions regulation (in memory only, never shipped data) that
is live by its dates, and checks that every "which reg is current" path
follows it with no code edits: the default, the router, format inference,
auto-detection, format detection and the SP-system predicate.
"""

import copy
from datetime import datetime, timedelta, timezone

import pytest

from vgc_mcp_core.calc.conversion import regulation_uses_champions
from vgc_mcp_core.rules import regulation_loader
from vgc_mcp_core.rules.format_detect import detect_champions_format, inferred_regulation
from vgc_mcp_core.rules.regulation_loader import RegulationConfig
from vgc_mcp_core.rules.regulation_router import (
    _champions_code,
    auto_detect_regulation,
    infer_format_from_pokemon,
    resolve_regulation,
)

FAKE = "reg_mz_champs"


def _stamp(dt: datetime) -> str:
    return dt.strftime("%Y-%m-%dT%H:%M:%SZ")


@pytest.fixture
def cfg(monkeypatch):
    """A config whose newest Champions reg is the fake one, live since a minute ago.

    It is also installed as the process-default session config, so code that
    calls `get_regulation_config()` itself sees it too.
    """
    cfg = RegulationConfig()
    regs = cfg._data["regulations"]
    shipped_live = _champions_code(cfg)
    assert shipped_live and shipped_live != FAKE
    now = datetime.now(timezone.utc)
    fake = copy.deepcopy(regs[shipped_live])
    fake.update(
        name="Regulation MZ (test only)",
        start_date=_stamp(now - timedelta(minutes=1)),
        end_date=_stamp(now + timedelta(days=365)),
    )
    fake.pop("provisional", None)
    regs[FAKE] = fake
    monkeypatch.setitem(regulation_loader._regulation_configs, "default", cfg)
    return cfg


def test_fake_reg_never_ships():
    assert FAKE not in RegulationConfig().list_regulation_codes()


def test_default_follows_dates(cfg):
    assert cfg.active_regulation("champions") == FAKE
    assert cfg.current_regulation == FAKE
    assert _champions_code(cfg) == FAKE


@pytest.mark.parametrize("phrase", ["Champions", "Pokemon Champions", "champs", "Reg MZ", "MZ"])
def test_router_follows(cfg, phrase):
    assert resolve_regulation(phrase, cfg) == FAKE


@pytest.mark.parametrize("names", [["Kangaskhan-Mega"], ["Mega Manectric", "Garchomp"]])
def test_format_inference_follows(cfg, names):
    result = infer_format_from_pokemon(names, cfg)
    assert result["regulation"] == FAKE
    assert result["confidence"] == "high"


def test_stone_and_sp_signals_follow(cfg):
    assert infer_format_from_pokemon(["Garchomp"], cfg, items=["Garchompite"])["regulation"] == FAKE
    assert infer_format_from_pokemon(["Garchomp"], cfg, sp_spread=True)["regulation"] == FAKE


def test_auto_detect_follows(cfg):
    result = auto_detect_regulation(["Mega Manectric"], cfg)
    assert result["action"] == "set"
    assert result["regulation"] == FAKE
    assert cfg.current_regulation == FAKE
    assert cfg.get_format_system() == "champions"


def test_format_detection_follows(cfg):
    assert detect_champions_format("charizard-mega-y", cfg=cfg) is True
    assert inferred_regulation() == FAKE
    # No names at all: the dated default (the fake Champions reg) decides.
    assert detect_champions_format(cfg=cfg) is True


def test_sp_predicate_reads_format_system(cfg):
    assert regulation_uses_champions(FAKE) is True
    assert regulation_uses_champions("MZ") is True
    assert regulation_uses_champions("champions") is True
    assert regulation_uses_champions("reg_f") is False
    assert regulation_uses_champions("reg_zz_unknown") is False
