"""Tests for scripts/apply_regulation.py.

Every test works on a copy of regulations.json in tmp_path with a fake
regulation (reg_zz_champs); the shipped file is never written.
"""

import hashlib
import json
from datetime import datetime, timezone

import pytest

from scripts import apply_regulation as ar
from scripts import validate_regulations as validate

SHIPPED_HASH = hashlib.sha256(ar.REG_PATH.read_bytes()).hexdigest()


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


@pytest.fixture
def text(through_mc_text):
    return through_mc_text


def run(text, **overrides):
    kwargs = dict(
        code="reg_zz_champs",
        name="Champions Regulation ZZ",
        start=utc(2026, 11, 15),
        end=utc(2027, 3, 1),
        parent_code="reg_mc_champs",
        species=["rillaboom", "zzmon", "zzmon-mega", "rotom-wash", "yymon"],
        stones=["zzmonite", "golisopite"],
    )
    kwargs.update(overrides)
    return ar.apply(text, **kwargs)


def test_adds_superset_entry_and_closes_parent(text):
    before = json.loads(text)
    new_text, added, summary = run(text)
    regs = json.loads(new_text)["regulations"]
    mc, zz = before["regulations"]["reg_mc_champs"], regs["reg_zz_champs"]

    # Superset: parent roster first, then only species the parent lacks.
    assert added == ["yymon", "zzmon"]
    assert zz["legal_pokemon"] == mc["legal_pokemon"] + ["yymon", "zzmon"]
    assert zz["legal_mega_stones"] == mc["legal_mega_stones"] + ["zzmonite"]
    assert zz["start_date"] == "2026-11-15T00:00:00Z"
    assert zz["end_date"] == "2027-03-01T00:00:00Z"
    assert zz["smogon_formats"] == ["gen9championsvgc2026regzz"]
    for key in ("format_system", "legality_mode", "sp_per_stat_max", "sp_total_max", "item_clause"):
        assert zz[key] == mc[key]
    assert list(zz) == list(mc)  # same fields, same order

    # Parent's later official end is closed at the new start (exclusive).
    assert regs["reg_mc_champs"]["end_date"] == "2026-11-15T00:00:00Z"
    for code, reg in before["regulations"].items():
        expected = dict(reg)
        if code == "reg_mc_champs":
            expected["end_date"] = "2026-11-15T00:00:00Z"
        assert regs[code] == expected, code

    errors: list[str] = []
    validate._validate_invariants({"regulations": regs}, errors)
    assert errors == []
    assert any("reg_mc_champs now ends" in line for line in summary)


def test_rerun_is_idempotent(text):
    once, _, _ = run(text)
    twice, _, summary = run(once)
    assert twice == once
    assert summary == ["reg_zz_champs already present and up to date"]


def test_parent_that_already_ends_at_start_is_untouched(text):
    new_text, _, summary = run(text, start=utc(2026, 12, 2, 2), end=utc(2027, 3, 3, 2))
    assert json.loads(new_text)["regulations"]["reg_mc_champs"]["end_date"] == "2026-12-02T02:00:00Z"
    assert not any("now ends" in line for line in summary)
    # Only the new entry was appended; the rest of the file is byte-identical.
    assert new_text.startswith(text[: text.rstrip().rfind("\n  }\n}")])


def test_open_ended_parent_gets_an_end_date(text):
    open_text = text.replace('      "end_date": "2026-12-02T02:00:00Z",\n', "", 1)
    assert "end_date" not in json.loads(open_text)["regulations"]["reg_mc_champs"]
    new_text, _, _ = run(open_text)
    mc = json.loads(new_text)["regulations"]["reg_mc_champs"]
    assert mc["end_date"] == "2026-11-15T00:00:00Z"
    assert list(mc).index("end_date") == list(mc).index("start_date") + 1


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"parent_code": "reg_nope_champs"}, "unknown regulation"),
        ({"parent_code": "reg_f"}, "not a Champions regulation"),
        ({"end": utc(2026, 11, 15)}, "must be after --start"),
        ({"start": utc(2026, 9, 1), "end": utc(2026, 12, 1)}, "after the parent"),
        ({"parent_code": "reg_mb_champs"}, "dates overlap reg_mc_champs"),
        ({"code": "reg_mc_champs"}, "already exists with different content"),
        ({"code": "regzz"}, "must look like"),
    ],
)
def test_rejects_bad_input(text, overrides, message):
    with pytest.raises(ar.RegulationError, match=message):
        run(text, **overrides)


def test_overlap_with_an_earlier_new_reg(text):
    once, _, _ = run(text)
    with pytest.raises(ar.RegulationError, match="dates overlap reg_zz_champs"):
        run(once, code="reg_yy_champs", start=utc(2027, 1, 1), end=utc(2027, 6, 1))


def test_main_dry_run_then_write_then_noop(tmp_path, capsys, text):
    reg_file = tmp_path / "regulations.json"
    reg_file.write_text(text, encoding="utf-8")
    roster = tmp_path / "roster.txt"
    roster.write_text("# official list\nRillaboom\nMr. Mime\n\nZZmon\n", encoding="utf-8")
    argv = [
        "--code", "reg_zz_champs", "--name", "Champions Regulation ZZ",
        "--start", "2026-12-02T02:00Z", "--end", "2027-03-03T02:00:00Z",
        "--parent", "reg_mc_champs", "--legal-list", str(roster),
        "--mega-stone", "ZZmonite", "--file", str(reg_file),
    ]
    original = reg_file.read_text(encoding="utf-8")

    assert ar.main([*argv, "--dry-run"]) == 0
    out = capsys.readouterr().out
    assert '+    "reg_zz_champs": {' in out and "Dry run" in out
    assert '"zzmonite": "<base-species>"' in out and '"<base-species>-mega"' in out
    assert reg_file.read_text(encoding="utf-8") == original

    assert ar.main(argv) == 0
    assert "zzmon" in json.loads(reg_file.read_text(encoding="utf-8"))["regulations"]["reg_zz_champs"]["legal_pokemon"]
    written = reg_file.read_text(encoding="utf-8")
    capsys.readouterr()

    assert ar.main(argv) == 0
    assert "No change" in capsys.readouterr().out
    assert reg_file.read_text(encoding="utf-8") == written

    assert ar.main([*argv[:-2], "--file", str(tmp_path / "missing.json")]) == 2


def test_read_roster_normalises_showdown_names(tmp_path):
    roster = tmp_path / "r.txt"
    roster.write_text("Mr. Mime\nFarfetch’d\nIndeedee-F  # form\nType: Null\n\n", encoding="utf-8")
    assert ar.read_roster(roster) == ["mr-mime", "farfetchd", "indeedee-f", "type-null"]
    roster.write_text("# nothing\n", encoding="utf-8")
    with pytest.raises(ar.RegulationError, match="no species"):
        ar.read_roster(roster)


def test_mega_stubs_only_for_unknown_entries():
    lines = ar.mega_stubs(["venusaurite", "garchompite-z", "zzmonite"])
    assert not any("venusaur" in line for line in lines)  # fully known
    assert not any('"garchompite"' in line for line in lines)  # stone known
    assert '    "zzmonite": "<base-species>",  # TODO' in lines


def test_shipped_file_untouched():
    assert hashlib.sha256(ar.REG_PATH.read_bytes()).hexdigest() == SHIPPED_HASH
