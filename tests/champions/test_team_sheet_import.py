"""Both ways of writing a Mega in a paste import as one set, and export as a team sheet."""

import json

import pytest
from mcp.server.fastmcp import FastMCP

from vgc_mcp.tools.import_export_tools import register_import_export_tools
from vgc_mcp_core.formats.showdown import (
    ParsedPokemon,
    PasteFormatError,
    mega_stone_warnings,
    normalize_mega_paste,
    parsed_to_pokemon_build,
    pokemon_build_to_showdown,
    resolve_paste_pokemon,
)
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.team.manager import TeamManager

STATS = BaseStats(hp=60, attack=90, defense=55, special_attack=90, special_defense=80, speed=110)


class FakeAPI:
    """Offline PokeAPI stand-in. Names in `missing` cannot be fetched."""

    def __init__(self, missing=()):
        self.missing = set(missing)
        self.asked = []

    async def get_base_stats(self, name):
        self.asked.append(name)
        if name in self.missing:
            raise KeyError(name)
        return STATS

    async def get_pokemon_types(self, name):
        return ["electric"]


def _mon(species, item=None, ability=None):
    return ParsedPokemon(species=species, item=item, ability=ability, sps={"hp": 2, "spa": 32, "spe": 32})


def test_both_styles_normalise_to_the_same_set():
    stone = normalize_mega_paste(_mon("Raichu", "Raichunite Y", "Lightning Rod"))
    form = normalize_mega_paste(_mon("Raichu-Mega-Y", "Raichunite Y", "No Guard"))
    bare = normalize_mega_paste(_mon("Mega Raichu Y"))
    for got in (stone, form, bare):
        assert (got.species, got.item, got.ability) == ("raichu-mega-y", "Raichunite Y", "No Guard")
    assert stone.base_ability == "Lightning Rod"
    assert form.base_ability is None


def test_floette_eternal_with_stone_becomes_floette_mega():
    assert normalize_mega_paste(_mon("Floette-Eternal", "Floettite", "Flower Veil")).species == "floette-mega"


def test_non_mega_set_is_untouched():
    mon = _mon("Dragapult", "Choice Specs", "Infiltrator")
    assert normalize_mega_paste(mon) is mon


def test_mismatched_stone_raises():
    with pytest.raises(PasteFormatError, match="Mega Evolves Manectric"):
        normalize_mega_paste(_mon("Raichu", "Manectite", "Static"))
    with pytest.raises(PasteFormatError, match="needs Raichunite Y"):
        normalize_mega_paste(_mon("Raichu-Mega-Y", "Raichunite X"))


@pytest.mark.asyncio
async def test_base_ability_survives_import_and_export():
    parsed, name, stats, types = await resolve_paste_pokemon(FakeAPI(), _mon("Raichu", "Raichunite Y", "Static"))
    build = parsed_to_pokemon_build(parsed, stats, types, extra_kwargs={"name": name})
    assert (build.name, build.ability, build.base_ability) == ("raichu-mega-y", "No Guard", "Static")
    paste = pokemon_build_to_showdown(build)
    assert paste.startswith("Raichu @ Raichunite Y\nAbility: Static\n")
    assert "EVs:" in paste and "SPs:" not in paste
    assert "SPs:" in pokemon_build_to_showdown(build, stat_label="SPs")


@pytest.mark.asyncio
async def test_mega_without_stats_is_left_as_given():
    api = FakeAPI(missing={"raichu-mega-y"})
    mon = _mon("Raichu", "Raichunite Y", "Static")
    parsed, name, _, _ = await resolve_paste_pokemon(api, mon)
    assert parsed is mon and name == "raichu"
    assert api.asked == ["raichu-mega-y", "raichu"]


def test_two_stones_warn_one_does_not():
    assert mega_stone_warnings(["Raichunite Y", "Life Orb", None]) == []
    assert mega_stone_warnings(["Raichunite Y", "manectite", None]) == [
        "2 Pokemon hold a Mega Stone; only one can Mega Evolve per battle."
    ]


TEAM = """Raichu @ Raichunite Y
Ability: Static
SPs: 2 HP / 32 SpA / 32 Spe
Timid Nature
- Thunderbolt

Manectric-Mega @ Manectite
Ability: Lightning Rod
SPs: 2 HP / 32 SpA / 32 Spe
Timid Nature
- Volt Switch

Gengar @ Raichunite X
Ability: Cursed Body
SPs: 32 SpA / 32 Spe
Timid Nature
- Shadow Ball"""


@pytest.mark.asyncio
async def test_tools_import_export_round_trip():
    mcp, tm = FastMCP("test"), TeamManager()
    register_import_export_tools(mcp, FakeAPI(), tm)

    async def call(tool, **args):
        return json.loads((await mcp.call_tool(tool, args))[0].text)

    res = await call("import_showdown_team", paste=TEAM)
    assert [slot.pokemon.name for slot in tm.team.slots] == ["raichu-mega-y", "manectric-mega"]
    assert "does not belong on Gengar" in res["results"][2]["message"]

    out = await call("export_team_to_paste")
    assert "Raichu @ Raichunite Y\nAbility: Static" in out["paste"]
    assert "Manectric @ Manectite\nAbility: Lightning Rod" in out["paste"]
    assert out["warnings"] == ["2 Pokemon hold a Mega Stone; only one can Mega Evolve per battle."]
    assert "SPs:" in (await call("export_pokemon_to_paste", slot=1, stat_label="SPs"))["paste"]

    bad = await call("import_showdown_pokemon", paste=TEAM.split("\n\n")[2])
    assert bad["error"] == "invalid_parameter" or bad["error"] == "INVALID_PARAMETER", bad


SERVER_WRITTEN = """Dragapult @ Choice Specs
Ability: Infiltrator
Level: 50
EVs: 2 HP / 32 SpA / 32 Spe
Timid Nature
- Draco Meteor
- Shadow Ball"""


@pytest.mark.asyncio
@pytest.mark.parametrize("regulation_set", [True, False])
async def test_server_written_evs_label_reimports_as_stat_points(live_champions_code, regulation_set):
    from vgc_mcp_core.rules.regulation_loader import get_regulation_config

    cfg = get_regulation_config()
    cfg.clear_session_override()
    if regulation_set:
        cfg.set_session_regulation(live_champions_code)
    mcp, tm = FastMCP("test"), TeamManager()
    register_import_export_tools(mcp, FakeAPI(), tm)
    try:
        res = json.loads((await mcp.call_tool("import_showdown_team", {"paste": SERVER_WRITTEN}))[0].text)
        assert "error" not in res, res
        build = tm.team.slots[0].pokemon
        assert build.is_champions(), "EVs: 2/32/32 was read as mainline EVs"
        assert (build.sps.hp, build.sps.special_attack, build.sps.speed) == (2, 32, 32)
        out = json.loads((await mcp.call_tool("export_team_to_paste", {}))[0].text)
        assert out["paste"] == SERVER_WRITTEN
    finally:
        cfg.clear_session_override()


async def _build(species, item=None, ability=None):
    parsed, name, stats, types = await resolve_paste_pokemon(FakeAPI(), _mon(species, item, ability))
    return parsed_to_pokemon_build(parsed, stats, types, extra_kwargs={"name": name})


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("species", "ability", "form", "sheet"),
    [
        ("Meowstic-F", "Competitive", "meowstic-female-mega", "Meowstic-F"),
        ("Meowstic-Female", "Competitive", "meowstic-female-mega", "Meowstic-F"),
        ("Meowstic", "Prankster", "meowstic-male-mega", "Meowstic"),
        ("Meowstic-M", "Prankster", "meowstic-male-mega", "Meowstic"),
        ("Meowstic-Male", "Prankster", "meowstic-male-mega", "Meowstic"),
    ],
)
async def test_meowstic_keeps_its_gender(species, ability, form, sheet):
    build = await _build(species, "Meowsticite", ability)
    assert build.name == form
    assert pokemon_build_to_showdown(build).startswith(f"{sheet} @ Meowsticite\nAbility: {ability}\n")


@pytest.mark.asyncio
async def test_female_meowstic_mega_gets_a_female_base_ability():
    paste = pokemon_build_to_showdown(await _build("Meowstic-Female-Mega", None, "Trace"))
    assert paste.startswith("Meowstic-F @ Meowsticite\nAbility: Keen Eye\n")


@pytest.mark.asyncio
async def test_ability_changed_after_import_is_exported():
    build = await _build("Charizard", "Charizardite Y", "Blaze")
    assert (build.name, build.ability, build.base_ability) == ("charizard-mega-y", "Drought", "Blaze")
    assert "Charizard @ Charizardite Y\nAbility: Blaze\n" in pokemon_build_to_showdown(build)
    build.ability = "solar-power"
    assert "Charizard @ Charizardite Y\nAbility: Solar Power\n" in pokemon_build_to_showdown(build)


@pytest.mark.asyncio
@pytest.mark.parametrize("form", ["mewtwo-mega-x", "mewtwo-mega-y", "mewtwo-mega", "rayquaza-mega", "diancie-mega"])
async def test_mega_with_no_known_stone_still_gives_calc_tools_a_paste(form):
    build = await _build(form, "Life Orb")
    assert pokemon_build_to_showdown(build).startswith(f"{form.title()} @ Life Orb\n")
    if form == "rayquaza-mega":
        assert pokemon_build_to_showdown(build, strict=True).startswith("Rayquaza @ Life Orb\nAbility: Air Lock\n")
    else:
        with pytest.raises(PasteFormatError, match="No Mega Stone is known"):
            pokemon_build_to_showdown(build, strict=True)
    build.item = "charizardite-y"
    with pytest.raises(PasteFormatError):
        pokemon_build_to_showdown(build)


@pytest.mark.asyncio
async def test_export_tools_refuse_a_mega_with_no_known_stone():
    mcp, tm = FastMCP("test"), TeamManager()
    register_import_export_tools(mcp, FakeAPI(), tm)
    tm.add_pokemon(await _build("mewtwo-mega-y", "Life Orb"))
    for tool, args in (("export_team_to_paste", {}), ("export_pokemon_to_paste", {"slot": 1})):
        out = json.loads((await mcp.call_tool(tool, args))[0].text)
        assert out["error"].lower() == "invalid_parameter" and "No Mega Stone" in out["message"], out
