"""prepare_team on Reg M-D: no chaos file, Limitless opponents, paste without SPs lines.

Limitless is an httpx MockTransport and Smogon serves only the Reg M-C chaos
file (see test_speed_tools_effective), so nothing reaches the network.
"""

import json
from unittest.mock import AsyncMock

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.preparation_tools import register_preparation_tools
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.team.manager import TeamManager

from .test_speed_tools_effective import BASE, base_key, chaos_smogon, install_limitless

TEAM = """Dragonite @ Choice Band
Ability: Inner Focus
Adamant Nature
- Extreme Speed
- Scale Shot
- Stomping Tantrum
- Low Kick

Raichu @ Focus Sash
Ability: Lightning Rod
Timid Nature
- Fake Out
- Thunderbolt
- Nasty Plot
- Protect

Metagross @ Metagrossite
Ability: Clear Body
Jolly Nature
- Iron Head
- Zen Headbutt
- Bullet Punch
- Protect

Primarina @ Sitrus Berry
Ability: Liquid Voice
Modest Nature
- Hyper Voice
- Moonblast
- Haze
- Protect

Incineroar @ Safety Goggles
Ability: Intimidate
Careful Nature
- Fake Out
- Flare Blitz
- Parting Shot
- Throat Chop

Rillaboom @ Miracle Seed
Ability: Grassy Surge
Adamant Nature
- Fake Out
- Grassy Glide
- Wood Hammer
- U-turn"""

TYPES = {"dragonite": ["Dragon", "Flying"], "raichu": ["Electric"], "metagross": ["Steel", "Psychic"],
         "metagross-mega": ["Steel", "Psychic"], "primarina": ["Water", "Fairy"], "incineroar": ["Fire", "Dark"],
         "rillaboom": ["Grass"], "basculegion": ["Water", "Ghost"], "floette": ["Fairy"], "floette-mega": ["Fairy"]}
MOVES = {
    "extreme-speed": ("Normal", "physical", 80), "scale-shot": ("Dragon", "physical", 25),
    "stomping-tantrum": ("Ground", "physical", 75), "low-kick": ("Fighting", "physical", 60),
    "fake-out": ("Normal", "physical", 40), "thunderbolt": ("Electric", "special", 90),
    "iron-head": ("Steel", "physical", 80), "zen-headbutt": ("Psychic", "physical", 80),
    "bullet-punch": ("Steel", "physical", 40), "hyper-voice": ("Normal", "special", 90),
    "moonblast": ("Fairy", "special", 95), "flare-blitz": ("Fire", "physical", 120),
    "throat-chop": ("Dark", "physical", 80), "grassy-glide": ("Grass", "physical", 55),
    "wood-hammer": ("Grass", "physical", 120), "u-turn": ("Bug", "physical", 70),
    "wave-crash": ("Water", "physical", 120), "last-respects": ("Ghost", "physical", 50),
    "aqua-jet": ("Water", "physical", 40), "flip-turn": ("Water", "physical", 60),
    "light-of-ruin": ("Fairy", "special", 140),
}


def pokeapi():
    api = AsyncMock(spec=PokeAPIClient)
    api.get_base_stats.side_effect = lambda n, *a, **k: BASE[base_key(n)]
    api.get_pokemon_types.side_effect = lambda n, *a, **k: TYPES[base_key(n)]

    async def move(name, user_name=None):
        key = name.lower().replace(" ", "-")
        if key not in MOVES:
            return Move(name=key, type="Normal", category="status")
        type_name, category, power = MOVES[key]
        return Move(name=key, type=type_name, category=category, power=power, accuracy=100)

    api.get_move.side_effect = move
    return api


@pytest.fixture
def mcp():
    cfg = get_regulation_config()
    cfg.set_session_regulation("reg_md_champs", by_user=True)
    install_limitless()
    server = FastMCP("prep md")
    register_preparation_tools(server, pokeapi(), chaos_smogon(), TeamManager())
    yield server
    cfg.clear_session_override()


async def call(server, **arguments):
    content = await server.call_tool("prepare_team", arguments)
    return content[1] if isinstance(content, tuple) else json.loads(content[0].text)


async def test_md_team_without_sps_uses_limitless_and_effective_speed(mcp):
    report = await call(mcp, team_paste=TEAM, opponent_names=["Mega Floette", "Basculegion"])
    assert "error" not in report, report
    assert report["regulation"] == "reg_md_champs"
    assert report["source"]["kind"] == "limitless"
    assert report["data_source"]["type"] == "limitless"
    assert report["source_line"].startswith("Source: Limitless VGC")
    assert any("Reg M-C" in line for line in report["source"]["spreads_source_lines"])

    # Every set got SPs from the spreads source (or a labelled default), all listed.
    assert "EVs:" in report["showdown_paste"]
    filled = [a for a in report["assumptions"] if "no SPs in the paste" in a]
    assert len(filled) == 6
    assert any(a.startswith("Metagross-Mega: no SPs in the paste; filled 2/32/0/0/0/32") for a in filled)
    assert any(a.startswith("Primarina") and "neutral default" in a for a in filled)

    tiers = {row["pokemon"]: row for row in report["speed_tiers"]}
    # A stone holder is read as its Mega form (same numbers; the paste still names the base species).
    assert tiers["metagross-mega"]["speed"] == 178 and tiers["metagross-mega"]["mega_form"] == "metagross-mega"
    assert "Metagross @ Metagrossite" in report["showdown_paste"]
    assert tiers["Raichu"]["speed"] == 178

    by_pair = {(r["pokemon"], r["opponent"]): r for r in report["matchups"]}
    basc = by_pair[("Raichu", "basculegion")]
    assert basc["speed"]["opponent"] == 214 and basc["faster"] is False
    assert basc["speed"]["opponent_item"] == "choice-scarf"
    assert "without it" in basc["speed"]["item_note"] and "you are faster" in basc["speed"]["item_note"]
    assert basc["source"]["kind"] == "limitless_marginals"
    floette = by_pair[("metagross-mega", "floette-mega")]
    assert floette["speed"]["pokemon"] == 178
    assert by_pair[("Incineroar", "basculegion")]["intimidate"]["on_their_attacks"] == "Intimidate (-1 Atk)"
    assert "Speed items to watch" in report["report_markdown"]
    assert "Limitless" in report["report_markdown"]


async def test_md_meta_names_come_from_limitless(mcp):
    report = await call(mcp, team_paste=TEAM, meta_limit=2)
    assert "error" not in report, report
    assert {r["opponent"] for r in report["matchups"]} == {"basculegion", "floette-mega"}


async def test_explicit_mc_keeps_smogon_path(mcp):
    paste = TEAM.replace("Jolly Nature", "Jolly Nature\nSPs: 2 HP / 32 Atk / 32 Spe")
    report = await call(mcp, team_paste=paste, regulation="reg_mc_champs", opponent_names=["Basculegion"])
    assert "error" not in report, report
    assert report["source"]["format"] == get_regulation_config().get_smogon_formats("reg_mc_champs")[0]
    assert report["matchups"][0]["source"]["kind"] == "usage_components"
    assert any("Chaos opponents" in a for a in report["assumptions"])
