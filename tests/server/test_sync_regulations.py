"""Tests for scripts/sync_regulations.py (offline; Smogon fetches are faked)."""

import json
from datetime import date

import pytest

from scripts import sync_regulations as sync

LISTING = """
<a href="gen9championsvgc2026regmb-0.json">x</a>
<a href="gen9championsvgc2026regmb-1630.json">x</a>
<a href="gen9championsvgc2026regmc-0.json">x</a>
<a href="gen9championsvgc2026regmcbo3-0.json">x</a>
<a href="gen9championsvgc2026regmd-0.json">x</a>
<a href="gen9championsvgc2026regmdbo3-0.json">x</a>
<a href="gen9vgc2026regj-0.json">x</a>
<a href="gen9vgc2026regjbo3-0.json">x</a>
<a href="gen9vgc2024regg-0.json">x</a>
<a href="gen9ou-0.json">x</a>
"""


@pytest.fixture
def text(through_mc_text):
    """Regulations through M-C, so the fake M-D below never meets a real one."""
    return through_mc_text


def test_discover_skips_known_bo3_legacy_years_and_non_vgc():
    months = ["2026-10", "2026-11"]
    calls = []

    def fake_fetch(url):
        calls.append(url)
        return LISTING

    known = {"gen9championsvgc2026regmb", "gen9championsvgc2026regmc"}
    found = sync.discover(known, months, fake_fetch)
    assert found == {"gen9championsvgc2026regmd": "2026-10", "gen9vgc2026regj": "2026-10"}
    assert calls == [f"{sync.STATS_URL}2026-10/chaos/", f"{sync.STATS_URL}2026-11/chaos/"]


def test_latest_months_sorted_tail():
    html = '<a href="2026-07/">x</a><a href="2026-09/">x</a><a href="2026-08/">x</a>'
    assert sync.latest_months(html, 2) == ["2026-08", "2026-09"]


def test_merge_roster_adds_base_forms_once():
    species = {"rotom-wash", "mr-mime", "indeedee", "indeedee-f", "absol-mega-z", "newmon-mega"}
    roster, added = sync.merge_roster(["absol", "rotom"], species)
    assert added == ["mr-mime", "indeedee", "newmon-mega"]
    assert roster == ["absol", "rotom", "mr-mime", "indeedee", "newmon-mega"]


def test_apply_adds_provisional_champions_and_mainline_entries(text):
    before = json.loads(text)
    # The shipped file has no pin: the default follows the dates.
    assert "current_regulation" not in before

    def species_for(month, fmt):
        return {"Rillaboom", "Mr. Mime", "Brandnewmon", "Brandnewmon-Mega"} | {
            sync.normalize(n) for n in before["regulations"]["reg_mc_champs"]["legal_pokemon"][:10]
        }

    new_text, summary = sync.apply(
        text,
        {"gen9championsvgc2026regmd": "2026-11", "gen9vgc2026regj": "2026-11"},
        species_for,
        today=date(2026, 11, 20),
    )
    after = json.loads(new_text)
    regs = after["regulations"]

    md = regs["reg_md_champs"]
    assert md["provisional"] is True
    assert md["smogon_formats"] == ["gen9championsvgc2026regmd"]
    # M-C's official end is later than the guessed month start: it stays, and
    # M-D starts at that exact instant.
    assert md["start_date"] == "2026-12-02T02:00:00Z"
    assert md["format_system"] == "champions"
    assert md["sp_total_max"] == 66 and md["legality_mode"] == "allowlist"
    mc_roster = before["regulations"]["reg_mc_champs"]["legal_pokemon"]
    assert md["legal_pokemon"][: len(mc_roster)] == mc_roster
    assert md["legal_pokemon"][len(mc_roster):] == ["brandnewmon"]
    assert regs["reg_mc_champs"]["end_date"] == "2026-12-02T02:00:00Z"
    assert "current_regulation" not in after
    # The parent's end is not inherited: start == end would be an empty window.
    assert "end_date" not in md and "end_date" not in regs["reg_j"]

    rj = regs["reg_j"]
    assert rj["provisional"] is True
    assert rj.get("format_system", "mainline") == "mainline"
    assert rj["banned_pokemon"] == before["regulations"]["reg_i"]["banned_pokemon"]
    assert rj["restricted_pokemon"] == before["regulations"]["reg_i"]["restricted_pokemon"]
    # Reg I ended before the guessed start: left alone, no backfill.
    assert rj["start_date"] == "2026-11-01"
    assert regs["reg_i"]["end_date"] == "2026-08-31"

    # Every pre-existing regulation is untouched.
    for code, reg in before["regulations"].items():
        assert regs[code] == reg, code

    assert any("reg_md_champs" in line and "brandnewmon" in line for line in summary)
    assert not any("`current_regulation`" in line for line in summary)


def test_apply_moves_an_explicit_pin_within_its_family(text):
    pinned = text.replace("{", '{"current_regulation": "reg_mc_champs",', 1)
    new_text, summary = sync.apply(
        pinned,
        {"gen9championsvgc2026regmd": "2026-11"},
        lambda m, f: set(),
        today=date(2026, 11, 20),
    )
    assert json.loads(new_text)["current_regulation"] == "reg_md_champs"
    assert any("`current_regulation`" in line for line in summary)


def test_apply_is_idempotent_for_existing_code(text):
    new_text, summary = sync.apply(text, {"gen9championsvgc2026regmc": "2026-09"}, lambda m, f: set())
    assert json.loads(new_text) == json.loads(text)
    assert summary == ["- `gen9championsvgc2026regmc`: regulation `reg_mc_champs` already exists, skipped"]


def test_apply_closes_an_open_parent_at_the_exact_successor_start(text):
    open_text = text.replace('      "end_date": "2026-12-02T02:00:00Z",\n', "", 1)
    assert "end_date" not in json.loads(open_text)["regulations"]["reg_mc_champs"]
    new_text, summary = sync.apply(
        open_text, {"gen9championsvgc2026regmd": "2026-11"}, lambda m, f: set(),
        today=date(2026, 11, 20),
    )
    regs = json.loads(new_text)["regulations"]
    assert regs["reg_md_champs"]["start_date"] == "2026-11-01"
    # Exclusive timestamp end == successor start: no gap, no overlap day.
    assert regs["reg_mc_champs"]["end_date"] == "2026-11-01T00:00:00Z"
    mc_keys = list(regs["reg_mc_champs"])
    assert mc_keys.index("end_date") == mc_keys.index("start_date") + 1
    assert any("`reg_mc_champs` now ends 2026-11-01T00:00:00Z" in line for line in summary)


def test_parse_bound_matches_the_loader():
    from vgc_mcp_core.rules.regulation_loader import _parse_bound

    for value in ("2026-09-08", "2026-12-02T02:00:00Z", "2026-12-02T02:00Z", None, "junk"):
        for is_end in (False, True):
            assert sync.parse_bound(value, is_end=is_end) == _parse_bound(value, is_end=is_end)


def test_provisional_successor_is_live_after_its_start(tmp_path, text):
    from datetime import datetime, timezone

    from vgc_mcp_core.rules.regulation_loader import RegulationConfig

    new_text, _ = sync.apply(
        text, {"gen9championsvgc2026regmd": "2026-11"}, lambda m, f: set(), today=date(2026, 11, 20)
    )
    path = tmp_path / "regulations.json"
    path.write_text(new_text, encoding="utf-8")
    md = json.loads(new_text)["regulations"]["reg_md_champs"]
    start = sync.parse_bound(md["start_date"], is_end=False)
    end = sync.parse_bound(md.get("end_date"), is_end=True)
    assert start is not None and (end is None or end > start)

    cfg = RegulationConfig(path)
    for now in (start, datetime(2027, 1, 15, tzinfo=timezone.utc)):
        assert cfg.active_regulation("champions", now=now) == "reg_md_champs"
        reg = cfg._data["regulations"]["reg_md_champs"]
        reg_end = sync.parse_bound(reg.get("end_date"), is_end=True)
        assert reg_end is None or now < reg_end  # live, not the started-most-recently fallback
