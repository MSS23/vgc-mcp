"""Reg M-D species and Megas resolve to a real PokeAPI key (offline).

PokeAPI has no default `/pokemon/<name>` for some species (tatsugiri,
aegislash, ...) and no form-less Mega Tatsugiri, so bare names 404'd.
"""

import json
from importlib.resources import files

import pytest

from vgc_mcp_core.api.pokeapi import POKEAPI_FORM_ALIASES, PokeAPIClient
from vgc_mcp_core.data.abilities import species_abilities

_REGS = json.loads(files("vgc_mcp_core.data").joinpath("regulations.json").read_text(encoding="utf-8"))["regulations"]
_TABLE = json.loads(files("vgc_mcp_core.data").joinpath("species_abilities.json").read_text(encoding="utf-8"))["pokemon"]
MD_LEGAL = _REGS["reg_md_champs"]["legal_pokemon"]

# Bare names PokeAPI 404s on, verified live 2026-12-03, and their default variety.
BARE_NAME_DEFAULTS = {
    "aegislash": "aegislash-shield",
    "gourgeist": "gourgeist-average",
    "lycanroc": "lycanroc-midday",
    "mimikyu": "mimikyu-disguised",
    "morpeko": "morpeko-full-belly",
    "maushold": "maushold-family-of-four",
    "palafin": "palafin-zero",
    "pyroar": "pyroar-male",
    "squawkabilly": "squawkabilly-green-plumage",
    "toxtricity": "toxtricity-amped",
    "tatsugiri": "tatsugiri-curly",
}


@pytest.fixture(scope="module")
def client():
    return PokeAPIClient()


@pytest.mark.parametrize("name, key", [
    ("tatsugiri", "tatsugiri-curly"),
    ("Tatsugiri", "tatsugiri-curly"),
    ("tatsugiri-mega", "tatsugiri-curly-mega"),
    ("mega tatsugiri", "tatsugiri-curly-mega"),
    ("Mega Tatsugiri", "tatsugiri-curly-mega"),
    ("Mega-Tatsugiri", "tatsugiri-curly-mega"),
    ("tatsugiri-droopy-mega", "tatsugiri-droopy-mega"),
    ("heatran-mega", "heatran-mega"),
    ("Mega Heatran", "heatran-mega"),
    ("latias-mega", "latias-mega"),
    ("latios-mega", "latios-mega"),
    ("palafin-hero", "palafin-hero"),
    ("mimikyu-busted", "mimikyu-busted"),
    ("aegislash-blade", "aegislash-blade"),
    ("pyroar-mega", "pyroar-mega"),
    *BARE_NAME_DEFAULTS.items(),
])
def test_normalizes_to_pokeapi_key(client, name, key):
    assert client._normalize_name(name) == key


def test_mega_tatsugiri_alias_survives_prefix_rewrite():
    assert POKEAPI_FORM_ALIASES["mega-tatsugiri"] == "tatsugiri-curly-mega"
    assert POKEAPI_FORM_ALIASES["tatsugiri-mega"] == "tatsugiri-curly-mega"


@pytest.mark.parametrize("name, abilities", [
    ("tatsugiri", ["commander", "storm-drain"]),
    ("Tatsugiri", ["commander", "storm-drain"]),
    ("tatsugiri-mega", ["special-order"]),
    ("mega tatsugiri", ["special-order"]),
    ("Mega Tatsugiri", ["special-order"]),
    ("Mega-Tatsugiri", ["special-order"]),
    ("mega-tatsugiri", ["special-order"]),
    ("heatran-mega", ["water-compaction"]),
    ("Mega Heatran", ["water-compaction"]),
])
def test_species_abilities(name, abilities):
    assert species_abilities(name) == abilities


@pytest.mark.parametrize("name", MD_LEGAL + ["heatran-mega", "latias-mega", "latios-mega", "tatsugiri-mega"])
def test_every_reg_md_name_resolves(client, name):
    key = client._normalize_name(name)
    assert key not in BARE_NAME_DEFAULTS and key != "tatsugiri-mega"  # known PokeAPI 404s
    assert key in _TABLE or key in set(POKEAPI_FORM_ALIASES.values())


def test_reg_md_roster_size():
    assert len(MD_LEGAL) == 255
