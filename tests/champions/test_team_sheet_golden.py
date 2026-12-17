"""Golden team-sheet pastes, and the parse -> build -> export round trip.

Every golden set is fed to the writer the hard way round: as the Mega form
name with the Mega ability. The file is what a tournament team sheet shows.
"""

from pathlib import Path

import pytest

from vgc_mcp_core.formats.showdown import (
    export_pokemon_to_showdown,
    parse_showdown_team,
    parsed_to_pokemon_build,
    pokemon_build_to_showdown,
    resolve_paste_pokemon,
)
from vgc_mcp_core.models.pokemon import BaseStats

GOLDEN = Path(__file__).resolve().parents[1] / "golden" / "team_sheet"

# file stem -> writer arguments
CASES = {
    "mega_raichu_y": dict(
        species="Raichu-Mega-Y", item="Raichunite Y", ability="No Guard", nature="Timid",
        sps={"hp": 2, "spa": 32, "spe": 32}, moves=["Thunderbolt", "Focus Blast", "Fake Out", "Protect"],
    ),
    "mega_metagross": dict(
        species="Metagross-Mega", item="Metagrossite", ability="Tough Claws", nature="Jolly",
        sps={"hp": 2, "atk": 32, "spe": 32}, moves=["Iron Head", "Zen Headbutt", "Stomping Tantrum", "Protect"],
    ),
    "mega_charizard_x": dict(
        species="Charizard-Mega-X", item="Charizardite X", ability="Tough Claws", nature="Adamant",
        sps={"hp": 20, "atk": 32, "spe": 14}, moves=["Flare Blitz", "Dragon Claw", "Dragon Dance", "Protect"],
    ),
    "mega_charizard_y": dict(
        species="Charizard-Mega-Y", item="Charizardite Y", ability="Drought", nature="Modest",
        sps={"hp": 2, "spa": 32, "spe": 32}, moves=["Heat Wave", "Solar Beam", "Air Slash", "Protect"],
    ),
    "mega_garchomp_z": dict(
        species="Garchomp-Mega-Z", item="Garchompite Z", ability="Levitate", nature="Jolly",
        sps={"hp": 2, "atk": 32, "spe": 32}, moves=["Earthquake", "Dragon Claw", "Rock Slide", "Protect"],
    ),
    "mega_floette": dict(
        species="Floette-Mega", item="Floettite", ability="Fairy Aura", nature="Modest",
        sps={"hp": 32, "def": 2, "spa": 32}, moves=["Light of Ruin", "Moonblast", "Calm Mind", "Protect"],
    ),
    "arcanine_hisui": dict(
        species="Arcanine-Hisui", item="Choice Band", ability="Intimidate", nature="Adamant",
        sps={"hp": 2, "atk": 32, "spe": 32}, moves=["Rock Slide", "Flare Blitz", "Extreme Speed", "Close Combat"],
    ),
    "indeedee_female": dict(
        species="Indeedee-Female", item="Psychic Seed", ability="Psychic Surge", nature="Bold",
        sps={"hp": 32, "def": 32, "spd": 2}, moves=["Follow Me", "Psychic", "Helping Hand", "Trick Room"],
    ),
}


def _read(path: Path) -> str:
    with open(path, encoding="utf-8", newline="") as fh:
        return fh.read().replace("\r\n", "\n")


@pytest.mark.parametrize("stem", sorted(CASES))
def test_writer_matches_golden_file(stem):
    assert export_pokemon_to_showdown(**CASES[stem]) + "\n" == _read(GOLDEN / f"{stem}.txt")


class FakeAPI:
    async def get_base_stats(self, name):
        return BaseStats(hp=80, attack=80, defense=80, special_attack=80, special_defense=80, speed=80)

    async def get_pokemon_types(self, name):
        return ["normal"]


SHEET = "\n\n".join(_read(GOLDEN / f"{stem}.txt").rstrip("\n") for stem in ("mega_raichu_y", "arcanine_hisui")) + """

Dragapult @ Choice Specs
Ability: Infiltrator
Level: 50
EVs: 2 HP / 32 SpA / 32 Spe
Timid Nature
- Draco Meteor
- Shadow Ball
- Flamethrower
- U-turn"""

# The same team, written with the Mega form name and the Mega ability.
FORM_STYLE = SHEET.replace("Raichu @ Raichunite Y", "Raichu-Mega-Y @ Raichunite Y").replace(
    "Ability: Lightning Rod", "Ability: No Guard"
)


async def _round_trip(paste: str) -> str:
    out = []
    for mon in parse_showdown_team(paste):
        parsed, name, stats, types = await resolve_paste_pokemon(FakeAPI(), mon)
        build = parsed_to_pokemon_build(parsed, stats, types, extra_kwargs={"name": name}, format_hint="champions")
        out.append(pokemon_build_to_showdown(build))
    return "\n\n".join(out)


@pytest.mark.asyncio
async def test_team_sheet_round_trips_byte_for_byte():
    assert SHEET.startswith("Raichu @ Raichunite Y\nAbility: Lightning Rod\n")
    assert await _round_trip(SHEET) == SHEET


@pytest.mark.asyncio
async def test_mega_form_style_exports_to_the_same_team_sheet():
    assert FORM_STYLE != SHEET
    assert await _round_trip(FORM_STYLE) == SHEET
