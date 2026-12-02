"""Dated default regulation, per-regulation Mega Stones and item/SP format signals."""

from datetime import datetime, timezone

import pytest

from vgc_mcp_core.calc.mega_evolution import is_mega_stone, mega_stone_for_form
from vgc_mcp_core.models.pokemon import BaseStats, Nature, PokemonBuild
from vgc_mcp_core.models.team import Team, TeamSlot
from vgc_mcp_core.rules.regulation_loader import (
    RegulationConfig,
    _parse_bound,
    reset_regulation_config,
)
from vgc_mcp_core.rules.regulation_router import infer_format_from_pokemon
from vgc_mcp_core.rules.vgc_rules import validate_team_rules


@pytest.fixture
def cfg():
    return RegulationConfig()


def utc(*args):
    return datetime(*args, tzinfo=timezone.utc)


def mc_as_newest(cfg):
    """Drop any shipped regulation that starts after M-C, in memory only.

    These tests pin M-C's own window and its "stay live until a successor"
    behaviour, so they must keep passing after Reg M-D is added to the data.
    """
    regs = cfg._data["regulations"]
    mc_start = _parse_bound(regs["reg_mc_champs"]["start_date"], is_end=False)
    for code in [c for c, r in regs.items() if (_parse_bound(r.get("start_date"), is_end=False) or mc_start) > mc_start]:
        del regs[code]
    return cfg


class TestDatedDefault:
    def test_shipped_file_has_no_pin(self, cfg):
        assert "current_regulation" not in cfg._data

    @pytest.mark.parametrize(
        "now, expected",
        [
            (utc(2026, 4, 8), "reg_ma_champs"),
            (utc(2026, 6, 16, 23, 59), "reg_ma_champs"),
            (utc(2026, 6, 17), "reg_mb_champs"),
            (utc(2026, 9, 8, 23, 59), "reg_mb_champs"),
            # Official M-C window: 2026-09-09T02:00Z to 2026-12-02T02:00Z (exclusive).
            (utc(2026, 9, 9, 1, 59), "reg_mb_champs"),
            (utc(2026, 9, 9, 2), "reg_mc_champs"),
            (utc(2026, 12, 1, 23, 59), "reg_mc_champs"),
            (utc(2026, 12, 2, 1, 59, 59), "reg_mc_champs"),
        ],
    )
    def test_champions_windows(self, cfg, now, expected):
        mc_as_newest(cfg)
        assert cfg.active_regulation("champions", now=now) == expected

    def test_mc_uses_official_timestamps(self, cfg):
        mc = cfg._data["regulations"]["reg_mc_champs"]
        assert mc["start_date"] == "2026-09-09T02:00:00Z"
        assert mc["end_date"] == "2026-12-02T02:00:00Z"

    @pytest.mark.parametrize(
        "now",
        [utc(2026, 12, 2, 2), utc(2026, 12, 2, 2, 0, 1), utc(2026, 12, 3), utc(2027, 1, 1)],
    )
    def test_at_and_after_end_without_successor_stays_mc(self, cfg, now):
        # With no successor, at and after M-C's end, stay on M-C.
        mc_as_newest(cfg)
        assert cfg.active_regulation("champions", now=now) == "reg_mc_champs"
        assert cfg.active_regulation(now=now) == "reg_mc_champs"

    def test_injected_successor_takes_over_at_its_start(self, cfg):
        # Fake successor, test-only (not shipped data).
        mc_as_newest(cfg)
        cfg._data["regulations"]["reg_test_next"] = {
            "format_system": "champions",
            "start_date": "2026-12-02T02:00:00Z",
            "end_date": "2027-03-03T02:00:00Z",
        }
        assert cfg.active_regulation("champions", now=utc(2026, 12, 2, 1, 59)) == "reg_mc_champs"
        assert cfg.active_regulation("champions", now=utc(2026, 12, 2, 2)) == "reg_test_next"
        assert cfg.active_regulation(now=utc(2026, 12, 5)) == "reg_test_next"
        # After the successor ends with nothing newer, it stays the default.
        assert cfg.active_regulation(now=utc(2027, 6, 1)) == "reg_test_next"

    def test_date_only_bounds_still_cover_whole_day(self, cfg):
        mc_as_newest(cfg)
        regs = cfg._data["regulations"]
        regs["reg_test_dates"] = {
            "format_system": "champions",
            "start_date": "2026-12-10",
            "end_date": "2026-12-20",
        }
        assert cfg.active_regulation("champions", now=utc(2026, 12, 9, 23, 59)) == "reg_mc_champs"
        assert cfg.active_regulation("champions", now=utc(2026, 12, 10)) == "reg_test_dates"
        assert cfg.active_regulation("champions", now=utc(2026, 12, 20, 23, 59)) == "reg_test_dates"

    def test_current_regulation_today_is_mc(self, cfg):
        assert cfg.active_regulation(now=utc(2026, 11, 29)) == "reg_mc_champs"

    def test_md_uses_official_timestamps(self, cfg):
        md = cfg._data["regulations"]["reg_md_champs"]
        assert md["start_date"] == "2026-12-02T02:00:00Z"
        assert md["end_date"] == "2027-03-03T02:00:00Z"

    @pytest.mark.parametrize(
        "now, expected",
        [
            (utc(2026, 12, 2, 1, 59, 59), "reg_mc_champs"),
            (utc(2026, 12, 2, 2), "reg_md_champs"),
            (utc(2026, 12, 2, 15, 37), "reg_md_champs"),
            (utc(2027, 3, 3, 1, 59, 59), "reg_md_champs"),
            # No successor yet: M-D stays the default after it ends.
            (utc(2027, 3, 3, 2), "reg_md_champs"),
        ],
    )
    def test_md_window(self, cfg, now, expected):
        assert cfg.active_regulation("champions", now=now) == expected
        assert cfg.active_regulation(now=now) == expected

    def test_pin_still_wins(self, cfg):
        cfg._data["current_regulation"] = "reg_f"
        assert cfg.current_regulation == "reg_f"


    def test_timestamp_end_bound_is_exclusive(self, cfg):
        mc_as_newest(cfg)
        regs = cfg._data["regulations"]
        regs["reg_mc_champs"]["end_date"] = "2027-03-03T01:59:00Z"
        # An older reg still "live" at the boundary: if M-C's end were
        # inclusive, M-C (started later) would win; exclusive hands it over.
        regs["reg_test_overlap"] = {
            "format_system": "champions",
            "start_date": "2026-01-01",
            "end_date": "2027-12-31",
        }
        assert cfg.active_regulation("champions", now=utc(2027, 3, 3, 1, 58)) == "reg_mc_champs"
        assert cfg.active_regulation("champions", now=utc(2027, 3, 3, 1, 59)) == "reg_test_overlap"


class TestRegF:
    def test_reg_f_allows_no_restricteds(self, cfg):
        assert cfg.get_regulation("reg_f")["restricted_limit"] == 0


class TestMegaStones:
    def test_is_mega_stone(self):
        assert is_mega_stone("Garchompite Z")
        assert is_mega_stone("manectite")
        assert not is_mega_stone("Eviolite")
        assert not is_mega_stone("Choice Band")
        assert not is_mega_stone(None)

    def test_mega_stone_for_form(self):
        assert mega_stone_for_form("garchomp-mega-z") == "garchompite-z"
        assert mega_stone_for_form("charizard-mega-y") == "charizardite-y"
        assert mega_stone_for_form("mega-manectric") == "manectite"
        assert mega_stone_for_form("garchomp") is None

    def test_mc_only_stones(self, cfg):
        assert cfg.is_mega_stone_legal("Garchompite Z", "reg_mc_champs")
        assert not cfg.is_mega_stone_legal("Garchompite Z", "reg_mb_champs")
        assert not cfg.is_mega_stone_legal("Salamencite", "reg_ma_champs")
        assert cfg.is_mega_stone_legal("Garchompite", "reg_ma_champs")

    @pytest.mark.parametrize("alias", ["GarchompiteZ", "garchompitez", "garchompite-z"])
    def test_concatenated_alias_matches_canonical(self, cfg, alias):
        assert is_mega_stone(alias)
        assert cfg.is_mega_stone_legal(alias, "reg_mc_champs")
        assert not cfg.is_mega_stone_legal(alias, "reg_mb_champs")
        assert not cfg.is_mega_stone_legal(alias, "reg_f")

    def test_charizardite_alias_rejected_in_mainline(self, cfg):
        assert not cfg.is_mega_stone_legal("CharizarditeX", "reg_f")

    def test_mainline_rejects_every_stone(self, cfg):
        assert not cfg.is_mega_stone_legal("Manectite", "reg_f")
        assert cfg.is_mega_stone_legal("Choice Scarf", "reg_f")

    def test_mega_form_legality_follows_stone_list(self, cfg):
        assert cfg.is_pokemon_legal("garchomp-mega-z", "reg_mc_champs")
        assert not cfg.is_pokemon_legal("garchomp-mega-z", "reg_mb_champs")
        assert cfg.is_pokemon_legal("garchomp-mega", "reg_mb_champs")


class TestMcRoster:
    def test_md_roster_is_mc_plus_23(self, cfg):
        md = set(cfg.get_legal_pokemon("reg_md_champs"))
        mc = set(cfg.get_legal_pokemon("reg_mc_champs"))
        assert len(md) == 255 and mc < md and len(md - mc) == 23
        assert len(cfg.get_legal_mega_stones("reg_md_champs")) == 85

    @pytest.mark.parametrize(
        "name",
        ["heatran", "heatran-mega", "tatsugiri-curly-mega", "mega-tatsugiri", "latias-mega",
         "latios", "greninja-battle-bond", "porygon-z", "regieleki", "terrakion"],
    )
    def test_md_new_species_legal_only_in_md(self, cfg, name):
        assert cfg.is_pokemon_legal(name, "reg_md_champs")
        assert not cfg.is_pokemon_legal(name, "reg_mc_champs") or name in ("greninja-battle-bond",)

    @pytest.mark.parametrize("stone", ["Heatranite", "Tatsugirinite", "Latiasite", "Latiosite"])
    def test_md_only_stones(self, cfg, stone):
        assert cfg.is_mega_stone_legal(stone, "reg_md_champs")
        assert not cfg.is_mega_stone_legal(stone, "reg_mc_champs")

    def test_watchog_kept_on_mc(self, cfg):
        # Kept deliberately: see the PR notes on the Serebii evidence conflict.
        assert cfg.is_pokemon_legal("watchog", "reg_mc_champs")


class TestFormatSignals:
    def test_held_mega_stone_means_champions(self, cfg):
        result = infer_format_from_pokemon(["garchomp"], cfg, items=["Garchompite"])
        assert cfg.get_format_system(result["regulation"]) == "champions"
        assert result["confidence"] == "high"

    def test_held_stone_alias_means_champions(self, cfg):
        result = infer_format_from_pokemon(["garchomp"], cfg, items=["GarchompiteZ"])
        assert cfg.get_format_system(result["regulation"]) == "champions"

    def test_sp_spread_means_champions(self, cfg):
        result = infer_format_from_pokemon(["incineroar"], cfg, sp_spread=True)
        assert cfg.get_format_system(result["regulation"]) == "champions"

    def test_non_champions_species_stays_mainline(self, cfg):
        result = infer_format_from_pokemon(["flutter-mane", "chi-yu"], cfg)
        assert cfg.get_format_system(result["regulation"]) == "mainline"


class TestTeamValidationStoneAliases:
    @pytest.fixture(autouse=True)
    def _fresh_config(self):
        reset_regulation_config()
        yield
        reset_regulation_config()

    @staticmethod
    def _team(item):
        build = PokemonBuild(
            name="garchomp",
            base_stats=BaseStats(
                hp=108, attack=130, defense=95,
                special_attack=80, special_defense=85, speed=102,
            ),
            nature=Nature.JOLLY,
            types=["dragon", "ground"],
            item=item,
        )
        return Team(name="t", slots=[TeamSlot(pokemon=build, slot_index=0)])

    @pytest.mark.parametrize("reg", ["reg_mb_champs", "reg_f"])
    def test_alias_stone_rejected(self, reg):
        result = validate_team_rules(self._team("GarchompiteZ"), reg)
        assert any("Mega Stone not usable" in v for v in result["violations"]), result

    def test_alias_stone_allowed_in_mc(self):
        result = validate_team_rules(self._team("GarchompiteZ"), "reg_mc_champs")
        assert not any("Mega Stone" in v for v in result["violations"]), result
