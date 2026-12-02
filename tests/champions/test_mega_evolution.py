"""Tests for the Mega Evolution ability lookup.

Mega forms swap to a single fixed ability that the damage calc must use.
Without this, e.g. Mega Manectric is silently treated as Static when it's
actually Intimidate, and physical attackers' damage is overstated.
"""

import pytest

from vgc_mcp_core.calc.mega_evolution import (
    MEGA_FORM_ABILITY,
    get_mega_ability,
    is_mega_form,
)


def test_manectric_mega_is_intimidate():
    assert get_mega_ability("manectric-mega") == "Intimidate"


def test_charizard_x_vs_y_have_different_abilities():
    assert get_mega_ability("charizard-mega-x") == "Tough Claws"
    assert get_mega_ability("charizard-mega-y") == "Drought"


def test_kangaskhan_mega_is_parental_bond():
    assert get_mega_ability("kangaskhan-mega") == "Parental Bond"


def test_rayquaza_mega_is_delta_stream():
    assert get_mega_ability("rayquaza-mega") == "Delta Stream"


def test_base_form_returns_none():
    assert get_mega_ability("manectric") is None
    assert get_mega_ability("charizard") is None


def test_non_mega_returns_none():
    assert get_mega_ability("excadrill") is None
    assert get_mega_ability("flutter-mane") is None


def test_handles_mega_prefix_form():
    # "mega-manectric" should normalize to "manectric-mega".
    assert get_mega_ability("mega-manectric") == "Intimidate"
    assert get_mega_ability("mega-charizard-x") == "Tough Claws"


def test_is_mega_form_predicate():
    assert is_mega_form("manectric-mega") is True
    assert is_mega_form("excadrill") is False
    assert is_mega_form("") is False
    assert is_mega_form(None) is False  # type: ignore[arg-type]


def test_lookup_table_is_complete():
    # If this fails, MEGA_FORM_ABILITY has a duplicate that didn't get
    # caught at write time; every Mega has exactly one ability post-mega.
    assert len(MEGA_FORM_ABILITY) >= 90, "Mega lookup table has fewer entries than expected"
    for form, ability in MEGA_FORM_ABILITY.items():
        assert form.endswith(("-mega", "-mega-x", "-mega-y", "-mega-z")), form
        assert ability and isinstance(ability, str), form


# Serebii megaabilities.shtml (2 Dec 2026): every Champions Mega and its ability.
SEREBII_CHAMPIONS_MEGAS = {
    "raichu-mega-x": "Electric Surge", "raichu-mega-y": "No Guard",
    "clefable-mega": "Magic Bounce", "victreebel-mega": "Innards Out",
    "starmie-mega": "Huge Power", "dragonite-mega": "Multiscale",
    "meganium-mega": "Mega Sol", "feraligatr-mega": "Dragonize",
    "skarmory-mega": "Stalwart", "chimecho-mega": "Levitate",
    "mega-absol-z": "Sharpness", "staraptor-mega": "Contrary",
    "mega-garchomp-z": "Levitate", "mega-lucario-z": "Aura Guard",
    "froslass-mega": "Snow Warning", "heatran-mega": "Water Compaction",
    "emboar-mega": "Mold Breaker", "excadrill-mega": "Piercing Drill",
    "scolipede-mega": "Shell Armor", "scrafty-mega": "Intimidate",
    "eelektross-mega": "Eelevate", "chandelure-mega": "Infiltrator",
    "golurk-mega": "Unseen Fist", "chesnaught-mega": "Bulletproof",
    "delphox-mega": "Levitate", "greninja-mega": "Protean",
    "pyroar-mega": "Fire Mane", "floette-mega": "Fairy Aura",
    "mega-meowstic": "Trace", "meowstic-male-mega": "Trace",
    "meowstic-female-mega": "Trace", "malamar-mega": "Contrary",
    "barbaracle-mega": "Tough Claws", "dragalge-mega": "Regenerator",
    "hawlucha-mega": "No Guard", "crabominable-mega": "Iron Fist",
    "golisopod-mega": "Tough Claws", "drampa-mega": "Berserk",
    "falinks-mega": "Defiant", "scovillain-mega": "Spicy Spray",
    "glimmora-mega": "Adaptability", "tatsugiri-curly-mega": "Special Order",
    "tatsugiri-droopy-mega": "Special Order", "tatsugiri-stretchy-mega": "Special Order",
    "mega-tatsugiri": "Special Order", "baxcalibur-mega": "Thermal Exchange",
}


@pytest.mark.parametrize("form,ability", sorted(SEREBII_CHAMPIONS_MEGAS.items()))
def test_champions_mega_ability_matches_serebii(form, ability):
    assert get_mega_ability(form) == ability


def test_z_megas_keep_distinct_abilities():
    # The -z suffix must not collapse onto the classic Mega.
    assert get_mega_ability("mega-lucario-z") == "Aura Guard"
    assert get_mega_ability("mega-lucario") == "Adaptability"
    assert get_mega_ability("Mega Garchomp Z") == "Levitate"
    assert get_mega_ability("garchomp-mega") == "Sand Force"


def test_lookup_matches_species_abilities_json():
    import json
    from pathlib import Path

    import vgc_mcp_core

    path = Path(vgc_mcp_core.__file__).parent / "data" / "species_abilities.json"
    table = json.loads(path.read_text(encoding="utf-8"))["pokemon"]
    assert len(table) >= 1383
    for form, ability in MEGA_FORM_ABILITY.items():
        listed = table.get(form)
        if listed:  # forms PokeAPI lacks (mewtwo-mega, meowstic-mega) are skipped
            assert listed == [ability.lower().replace(" ", "-")], form


def test_md_mega_stones_map_to_species():
    from vgc_mcp_core.calc.mega_evolution import is_mega_stone, mega_stone_for_form

    assert mega_stone_for_form("heatran-mega") == "heatranite"
    assert mega_stone_for_form("tatsugiri-droopy-mega") == "tatsugirinite"
    assert mega_stone_for_form("latias-mega") == "latiasite"
    assert mega_stone_for_form("mega-latios") == "latiosite"
    assert mega_stone_for_form("meowstic-female-mega") == "meowsticite"
    for stone in ("Heatranite", "Tatsugirinite", "Latiasite", "Latiosite"):
        assert is_mega_stone(stone)


# --- Regression: mega-prefix slug resolution (F1-a / F1-b) ---

from vgc_mcp_core.api.pokeapi import PokeAPIClient  # noqa: E402
from vgc_mcp_core.utils.normalize import reorder_mega_prefix  # noqa: E402


def test_reorder_mega_prefix_basic():
    assert reorder_mega_prefix("mega-manectric") == "manectric-mega"
    assert reorder_mega_prefix("Mega Manectric") == "manectric-mega"
    assert reorder_mega_prefix("mega-charizard-y") == "charizard-mega-y"
    assert reorder_mega_prefix("Mega Charizard X") == "charizard-mega-x"


def test_reorder_mega_prefix_passthrough():
    # Already canonical or non-mega names are unchanged.
    assert reorder_mega_prefix("manectric-mega") == "manectric-mega"
    assert reorder_mega_prefix("manectric") == "manectric"
    assert reorder_mega_prefix("flutter-mane") == "flutter-mane"
    assert reorder_mega_prefix("") == ""


def test_pokeapi_normalize_resolves_champions_era_mega():
    # Regression for F1-a: "Mega Delphox" (not in the old hardcoded allowlist)
    # must resolve to the PokeAPI key 'delphox-mega', not 'mega-delphox'.
    c = PokeAPIClient()
    assert c._normalize_name("Mega Delphox") == "delphox-mega"
    assert c._normalize_name("Mega Manectric") == "manectric-mega"
    # Explicit X/Y aliases still win.
    assert c._normalize_name("Mega Charizard Y") == "charizard-mega-y"
    assert c._normalize_name("Mega Charizard X") == "charizard-mega-x"
