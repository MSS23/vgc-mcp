"""effective_speed: Mega form Speed, items, abilities, field and Trick Room order."""

from unittest.mock import AsyncMock

import pytest

from vgc_mcp_core.calc.effective_speed import build_speed, effective_speed, mega_form, move_order
from vgc_mcp_core.models.pokemon import BaseStats, Nature, PokemonBuild, StatPointSpread


def champ(base, nature, spe, **kw):
    return effective_speed(base, nature, spe, format_system="champions", **kw)


def test_mega_metagross_uses_mega_speed():
    assert champ(70, "jolly", 32).final == 134  # base Metagross
    assert champ(110, "jolly", 32).final == 178  # Mega Metagross


def test_scarf_basculegion_outspeeds_raichu():
    basc = champ(78, "jolly", 32, item="Choice Scarf")
    raichu = champ(110, "timid", 32)
    assert basc.stat == 143 and basc.final == 214
    assert "Choice Scarf x1.5" in basc.multipliers
    assert raichu.final == 178
    assert move_order(basc.final, raichu.final) == "pokemon1"


def test_tailwind_paralysis_stages():
    assert champ(110, "timid", 32, tailwind=True).final == 356
    assert champ(110, "timid", 32, paralysis=True).final == 89
    assert champ(110, "timid", 32, stage=1).final == 267
    assert champ(110, "timid", 32, stage=-1).final == 118


def test_weather_and_terrain_abilities():
    assert champ(78, "jolly", 32, ability="Swift Swim", weather="rain").final == 286
    assert champ(78, "jolly", 32, ability="Swift Swim", weather="sun").final == 143
    assert champ(78, "jolly", 32, ability="Chlorophyll", weather="sun", item="Utility Umbrella").final == 143
    assert champ(78, "jolly", 32, ability="Surge Surfer", terrain="electric").final == 286
    assert champ(78, "jolly", 32, ability="Quick Feet", paralysis=True).final == 214


def test_mainline_evs():
    assert effective_speed(135, Nature.TIMID, 252).final == 205


def test_trick_room_reverses_order_and_ties():
    assert move_order(100, 150, trick_room=True) == "pokemon1"
    assert move_order(150, 100, trick_room=True) == "pokemon2"
    assert move_order(120, 120, trick_room=True) == "tie"


def test_mega_form_names():
    assert mega_form("Metagross", "Metagrossite") == "metagross-mega"
    assert mega_form("Garchomp", "Garchompite Z") == "garchomp-mega-z"
    assert mega_form("Mega Floette") == "floette-mega"
    assert mega_form("Metagross", "Metagrossite", mega=False) is None
    assert mega_form("Metagross", "Garchompite") is None
    assert mega_form("Metagross", "Choice Scarf") is None


async def test_build_speed_fetches_mega_base():
    pokeapi = AsyncMock()
    pokeapi.get_base_stats.return_value = BaseStats(hp=80, attack=145, defense=150, special_attack=105,
                                                    special_defense=110, speed=110)
    build = PokemonBuild(name="metagross", base_stats=BaseStats(hp=80, attack=135, defense=130, special_attack=95,
                                                                special_defense=90, speed=70),
                         nature=Nature.JOLLY, format_system="champions", sps=StatPointSpread(speed=32),
                         item="Metagrossite", ability="Clear Body")
    result = await build_speed(build, pokeapi)
    assert (result.final, result.form) == (178, "metagross-mega")
    pokeapi.get_base_stats.assert_awaited_with("metagross-mega")
    assert (await build_speed(build, None)).final == 134


@pytest.mark.parametrize("item,final", [("Choice Scarf", 267), ("Iron Ball", 89), (None, 178)])
def test_items(item, final):
    assert champ(110, "timid", 32, item=item).final == final


def test_paralysis_floors_odd_speed_like_showdown():
    # Showdown `par`: Math.floor(spe * 50 / 100); Jolly 32 SP Basculegion is 143.
    assert champ(78, "jolly", 32).final == 143
    assert champ(78, "jolly", 32, paralysis=True).final == 71
