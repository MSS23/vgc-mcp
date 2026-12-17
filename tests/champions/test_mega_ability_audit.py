"""Audit of MEGA_FORM_ABILITY against published Pokemon Champions data (2026-12-17).

Every entry was compared with a source and none differed, so nothing changed:
  * New Champions Megas: Serebii "Pokemon Champions - Mega Evolution Abilities",
    https://www.serebii.net/pokemonchampions/megaabilities.shtml
    (e.g. "Mega Raichu Y  No Guard", "Mega Floette  Fairy Aura").
  * All Megas, classic included: Pokemon Showdown data/pokedex.ts, which the
    Champions mod (data/mods/champions, no pokedex override) plays with,
    https://raw.githubusercontent.com/smogon/pokemon-showdown/master/data/pokedex.ts
`mewtwo-mega`, `meowstic-mega`, `meowstic-male-mega`, `meowstic-female-mega` and
`tatsugiri-mega` are this repo's aliases of a verified form.
"""

import asyncio
from unittest.mock import AsyncMock, MagicMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.damage_tools import register_damage_tools
from vgc_mcp_core.calc.mega_evolution import MEGA_FORM_ABILITY, get_mega_ability
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.tools.smogon_helpers import get_common_spreads

# Verified against Showdown data/pokedex.ts.
CLASSIC = {
    "venusaur-mega": "Thick Fat",
    "charizard-mega-x": "Tough Claws",
    "charizard-mega-y": "Drought",
    "blastoise-mega": "Mega Launcher",
    "beedrill-mega": "Adaptability",
    "pidgeot-mega": "No Guard",
    "alakazam-mega": "Trace",
    "slowbro-mega": "Shell Armor",
    "gengar-mega": "Shadow Tag",
    "kangaskhan-mega": "Parental Bond",
    "pinsir-mega": "Aerilate",
    "gyarados-mega": "Mold Breaker",
    "aerodactyl-mega": "Tough Claws",
    "mewtwo-mega-x": "Steadfast",
    "mewtwo-mega-y": "Insomnia",
    "mewtwo-mega": "Insomnia",
    "ampharos-mega": "Mold Breaker",
    "steelix-mega": "Sand Force",
    "scizor-mega": "Technician",
    "heracross-mega": "Skill Link",
    "houndoom-mega": "Solar Power",
    "tyranitar-mega": "Sand Stream",
    "sceptile-mega": "Lightning Rod",
    "blaziken-mega": "Speed Boost",
    "swampert-mega": "Swift Swim",
    "gardevoir-mega": "Pixilate",
    "sableye-mega": "Magic Bounce",
    "mawile-mega": "Huge Power",
    "aggron-mega": "Filter",
    "medicham-mega": "Pure Power",
    "manectric-mega": "Intimidate",
    "sharpedo-mega": "Strong Jaw",
    "camerupt-mega": "Sheer Force",
    "altaria-mega": "Pixilate",
    "banette-mega": "Prankster",
    "absol-mega": "Magic Bounce",
    "glalie-mega": "Refrigerate",
    "salamence-mega": "Aerilate",
    "metagross-mega": "Tough Claws",
    "latias-mega": "Levitate",
    "latios-mega": "Levitate",
    "rayquaza-mega": "Delta Stream",
    "lopunny-mega": "Scrappy",
    "garchomp-mega": "Sand Force",
    "lucario-mega": "Adaptability",
    "abomasnow-mega": "Snow Warning",
    "gallade-mega": "Inner Focus",
    "audino-mega": "Healer",
    "diancie-mega": "Magic Bounce",
}

# Verified against Serebii's Champions Mega Evolution Abilities page and Showdown.
CHAMPIONS_NEW = {
    "raichu-mega-x": "Electric Surge",
    "raichu-mega-y": "No Guard",
    "clefable-mega": "Magic Bounce",
    "victreebel-mega": "Innards Out",
    "starmie-mega": "Huge Power",
    "dragonite-mega": "Multiscale",
    "meganium-mega": "Mega Sol",
    "feraligatr-mega": "Dragonize",
    "skarmory-mega": "Stalwart",
    "chimecho-mega": "Levitate",
    "absol-mega-z": "Sharpness",
    "staraptor-mega": "Contrary",
    "garchomp-mega-z": "Levitate",
    "lucario-mega-z": "Aura Guard",
    "froslass-mega": "Snow Warning",
    "heatran-mega": "Water Compaction",
    "emboar-mega": "Mold Breaker",
    "excadrill-mega": "Piercing Drill",
    "scolipede-mega": "Shell Armor",
    "scrafty-mega": "Intimidate",
    "eelektross-mega": "Eelevate",
    "chandelure-mega": "Infiltrator",
    "golurk-mega": "Unseen Fist",
    "chesnaught-mega": "Bulletproof",
    "delphox-mega": "Levitate",
    "greninja-mega": "Protean",
    "pyroar-mega": "Fire Mane",
    "floette-mega": "Fairy Aura",
    "meowstic-male-mega": "Trace",
    "meowstic-female-mega": "Trace",
    "meowstic-mega": "Trace",
    "malamar-mega": "Contrary",
    "barbaracle-mega": "Tough Claws",
    "dragalge-mega": "Regenerator",
    "hawlucha-mega": "No Guard",
    "crabominable-mega": "Iron Fist",
    "golisopod-mega": "Tough Claws",
    "drampa-mega": "Berserk",
    "falinks-mega": "Defiant",
    "scovillain-mega": "Spicy Spray",
    "glimmora-mega": "Adaptability",
    "tatsugiri-curly-mega": "Special Order",
    "tatsugiri-droopy-mega": "Special Order",
    "tatsugiri-stretchy-mega": "Special Order",
    "tatsugiri-mega": "Special Order",
    "baxcalibur-mega": "Thermal Exchange",
}


def test_every_mega_ability_matches_the_audit():
    assert MEGA_FORM_ABILITY == {**CLASSIC, **CHAMPIONS_NEW}


def test_raichu_mega_y_is_no_guard():
    # Serebii megaabilities.shtml: "Mega Raichu Y  No Guard"; Showdown raichumegay: abilities {0: "No Guard"}.
    assert get_mega_ability("raichu-mega-y") == "No Guard"
    assert get_mega_ability("Mega Raichu Y") == "No Guard"


_STATS = {
    "raichu-mega-y": BaseStats(hp=60, attack=100, defense=55, special_attack=160, special_defense=80, speed=130),
    "incineroar": BaseStats(hp=95, attack=115, defense=90, special_attack=80, special_defense=90, speed=60),
}
_TYPES = {"raichu-mega-y": ["electric"], "incineroar": ["fire", "dark"]}


@pytest.fixture
def champions_session():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_ma_champs")
    try:
        yield cfg
    finally:
        cfg.clear_session_override()


def test_raichu_mega_y_with_no_ability_given_shows_no_guard(champions_session):
    api = MagicMock()
    api.get_base_stats = AsyncMock(side_effect=lambda n, *a, **k: _STATS[n])
    api.get_pokemon_types = AsyncMock(side_effect=lambda n, *a, **k: _TYPES[n])
    api.get_pokemon_abilities = AsyncMock(return_value=["static"])
    api.get_move = AsyncMock(return_value=Move(
        name="thunderbolt", type="electric", category=MoveCategory.SPECIAL, power=90, accuracy=100, pp=15,
    ))
    mcp = FastMCP("test")
    register_damage_tools(mcp, api, smogon=None)
    tool = mcp._tool_manager._tools["calculate_damage_output"].fn
    res = asyncio.run(tool(
        attacker_name="raichu-mega-y", defender_name="incineroar", move_name="thunderbolt",
        attacker_sps="0/0/0/32/0/32", defender_sps="8/0/0/0/0/0", use_smogon_spreads=False,
    ))
    assert "error" not in res
    assert res["attacker_ability"] == "no-guard"  # machine id, applied by the engine
    assert "[No Guard]" in res["condensed_summary"]["attacker_line"]
    assert "no-guard" not in res["condensed_summary"]["attacker_line"]


async def test_usage_spread_for_a_mega_uses_the_mega_ability():
    """Usage data lists Flower Veil for Mega Floette; the spread used in calcs carries Fairy Aura."""
    smogon = MagicMock()
    smogon.get_pokemon_usage = AsyncMock(return_value={
        "spreads": [{"nature": "Modest", "evs": {}, "usage": 50.0}],
        "items": {"Floettite": 97.4}, "abilities": {"Flower Veil": 97.4},
    })
    mega = (await get_common_spreads(smogon, "floette-mega"))[0]
    assert mega["ability"] == "Fairy Aura"
    assert mega["base_ability"] == "Flower Veil" and mega["ability_usage"] == 97.4
    plain = (await get_common_spreads(smogon, "floette"))[0]
    assert plain["ability"] == "Flower Veil" and plain["base_ability"] is None
