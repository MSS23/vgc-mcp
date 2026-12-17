"""Pokemon Showdown paste format parser and exporter.

Showdown paste format example:
```
Nickname (Urshifu-Rapid-Strike) (M) @ Choice Scarf
Ability: Unseen Fist
Level: 50
Shiny: Yes
Tera Type: Water
EVs: 4 HP / 252 Atk / 252 Spe
Jolly Nature
IVs: 0 SpA
- Surging Strikes
- Close Combat
- U-turn
- Aqua Jet
```

Minimal format:
```
Urshifu-Rapid-Strike @ Choice Scarf
Ability: Unseen Fist
EVs: 252 Atk / 252 Spe
Jolly Nature
- Surging Strikes
- Close Combat
- U-turn
- Aqua Jet
```
"""

import re
from dataclasses import dataclass, field, replace
from typing import Any, Optional

import pydantic

from ..models.pokemon import EVSpread, IVSpread, Nature, PokemonBuild, StatPointSpread


class ShowdownParseError(Exception):
    """Error parsing Showdown paste."""
    pass


# Base species that are written with SPACES (not hyphens) in valid Showdown
# species names, but are stored internally in hyphenated form. For these we
# must convert hyphens back to spaces; every other species keeps its hyphens
# (which delimit forms, e.g. "Urshifu-Rapid-Strike", "Calyrex-Shadow").
# Keyed by the internal hyphenated name -> Showdown display name.
_SPACED_SPECIES = {
    # Paradox Pokemon (past)
    "great-tusk": "Great Tusk",
    "scream-tail": "Scream Tail",
    "brute-bonnet": "Brute Bonnet",
    "flutter-mane": "Flutter Mane",
    "slither-wing": "Slither Wing",
    "sandy-shocks": "Sandy Shocks",
    "roaring-moon": "Roaring Moon",
    "walking-wake": "Walking Wake",
    "gouging-fire": "Gouging Fire",
    "raging-bolt": "Raging Bolt",
    # Paradox Pokemon (future)
    "iron-treads": "Iron Treads",
    "iron-bundle": "Iron Bundle",
    "iron-hands": "Iron Hands",
    "iron-jugulis": "Iron Jugulis",
    "iron-moth": "Iron Moth",
    "iron-thorns": "Iron Thorns",
    "iron-valiant": "Iron Valiant",
    "iron-leaves": "Iron Leaves",
    "iron-boulder": "Iron Boulder",
    "iron-crown": "Iron Crown",
    # Tapus
    "tapu-koko": "Tapu Koko",
    "tapu-lele": "Tapu Lele",
    "tapu-bulu": "Tapu Bulu",
    "tapu-fini": "Tapu Fini",
    # Misc multi-word base species
    "type-null": "Type: Null",
    "mr-mime": "Mr. Mime",
    "mr-rime": "Mr. Rime",
    "mime-jr": "Mime Jr.",
    "ho-oh": "Ho-Oh",
    "porygon-z": "Porygon-Z",
}

# Hyphenated species whose final segment is a lowercase letter in valid Showdown
# names (the generic per-segment capitalization would wrongly upper-case it).
_SPECIES_EXACT_OVERRIDES = {
    "kommo-o": "Kommo-o",
    "jangmo-o": "Jangmo-o",
    "hakamo-o": "Hakamo-o",
}


def format_showdown_species(name: str) -> str:
    """Convert an internal hyphenated species name to a valid Showdown species.

    Title-cases each hyphen-delimited segment while PRESERVING hyphens so form
    suffixes survive (e.g. "charizard-mega-y" -> "Charizard-Mega-Y",
    "urshifu-rapid-strike" -> "Urshifu-Rapid-Strike", "indeedee-f" -> "Indeedee-F").

    Base species that Showdown writes with spaces (e.g. "flutter-mane" ->
    "Flutter Mane", "tapu-koko" -> "Tapu Koko") are mapped explicitly.
    """
    if not name:
        return name

    # Normalize to the internal hyphenated key so this is IDEMPOTENT: an
    # already-spaced display name ("Flutter Mane") maps the same as the stored
    # "flutter-mane" instead of degrading to "Flutter mane".
    key = name.strip().lower().replace(" ", "-")
    if key in _SPACED_SPECIES:
        return _SPACED_SPECIES[key]
    if key in _SPECIES_EXACT_OVERRIDES:
        return _SPECIES_EXACT_OVERRIDES[key]

    # Hyphen-preserving title case: capitalize each segment individually.
    return "-".join(segment.capitalize() for segment in key.split("-"))


@dataclass
class ParsedPokemon:
    """Parsed Pokemon data from Showdown format."""
    species: str
    nickname: Optional[str] = None
    gender: Optional[str] = None  # "M" or "F"
    item: Optional[str] = None
    ability: Optional[str] = None
    level: int = 50
    shiny: bool = False
    tera_type: Optional[str] = None
    evs: dict = field(default_factory=lambda: {
        "hp": 0, "atk": 0, "def": 0, "spa": 0, "spd": 0, "spe": 0
    })
    sps: Optional[dict] = None  # Champions stat points; None means EV-format paste
    ivs: dict = field(default_factory=lambda: {
        "hp": 31, "atk": 31, "def": 31, "spa": 31, "spd": 31, "spe": 31
    })
    nature: str = "Serious"
    moves: list = field(default_factory=list)
    happiness: int = 255
    pokeball: Optional[str] = None
    hidden_power_type: Optional[str] = None
    base_ability: Optional[str] = None  # set by normalize_mega_paste


# Stat name mappings
STAT_NAMES = {
    "hp": "hp", "HP": "hp",
    "atk": "atk", "Atk": "atk", "attack": "atk", "Attack": "atk",
    "def": "def", "Def": "def", "defense": "def", "Defense": "def",
    "spa": "spa", "SpA": "spa", "spatk": "spa", "Sp. Atk": "spa",
    "special attack": "spa", "Special Attack": "spa",
    "spd": "spd", "SpD": "spd", "spdef": "spd", "Sp. Def": "spd",
    "special defense": "spd", "Special Defense": "spd",
    "spe": "spe", "Spe": "spe", "speed": "spe", "Speed": "spe",
}

# Reverse mapping for export
STAT_EXPORT_NAMES = {
    "hp": "HP", "atk": "Atk", "def": "Def",
    "spa": "SpA", "spd": "SpD", "spe": "Spe"
}


def parse_showdown_pokemon(paste: str) -> ParsedPokemon:
    """
    Parse a single Pokemon from Showdown paste format.

    Args:
        paste: The paste text for one Pokemon

    Returns:
        ParsedPokemon with all parsed fields

    Raises:
        ShowdownParseError: If parsing fails
    """
    lines = [line.strip() for line in paste.strip().split("\n") if line.strip()]

    if not lines:
        raise ShowdownParseError("Empty paste")

    pokemon = ParsedPokemon(species="")

    # Parse first line: [Nickname] (Species) [(Gender)] @ Item
    # Or just: Species @ Item
    first_line = lines[0]

    # Check for item
    if " @ " in first_line:
        name_part, pokemon.item = first_line.rsplit(" @ ", 1)
    else:
        name_part = first_line

    # Parse name/nickname/gender
    # Patterns:
    # "Nickname (Species) (M)" - nickname with gender
    # "Nickname (Species)" - nickname without gender
    # "Species (M)" - species with gender
    # "Species" - just species

    # Check for gender at end
    gender_match = re.search(r'\s+\(([MF])\)\s*$', name_part)
    if gender_match:
        pokemon.gender = gender_match.group(1)
        name_part = name_part[:gender_match.start()].strip()

    # Check for nickname (Species) pattern
    nickname_match = re.match(r'^(.+?)\s+\(([^)]+)\)\s*$', name_part)
    if nickname_match:
        pokemon.nickname = nickname_match.group(1).strip()
        pokemon.species = nickname_match.group(2).strip()
    else:
        pokemon.species = name_part.strip()

    # Parse remaining lines
    for line in lines[1:]:
        line_lower = line.lower()

        if line_lower.startswith("ability:"):
            pokemon.ability = line.split(":", 1)[1].strip()

        elif line_lower.startswith("level:"):
            try:
                pokemon.level = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass

        elif line_lower.startswith("shiny:"):
            pokemon.shiny = line.split(":", 1)[1].strip().lower() == "yes"

        elif line_lower.startswith("tera type:"):
            pokemon.tera_type = line.split(":", 1)[1].strip()

        elif line_lower.startswith("happiness:"):
            try:
                pokemon.happiness = int(line.split(":", 1)[1].strip())
            except ValueError:
                pass

        elif line_lower.startswith("pokeball:"):
            pokemon.pokeball = line.split(":", 1)[1].strip()

        elif line_lower.startswith("hidden power:"):
            pokemon.hidden_power_type = line.split(":", 1)[1].strip()

        elif line_lower.startswith("evs:"):
            pokemon.evs = _parse_stat_spread(line.split(":", 1)[1])

        elif line_lower.startswith("sps:") or line_lower.startswith("stat points:"):
            # Champions stat-point line — same syntax as EVs but values 0-32.
            sep_idx = 4 if line_lower.startswith("sps:") else 12
            pokemon.sps = _parse_stat_spread(line[sep_idx:])

        elif line_lower.startswith("ivs:"):
            # IVs default to 31, only override stats that are explicitly specified
            iv_spread = _parse_stat_spread_sparse(line.split(":", 1)[1])
            for stat, value in iv_spread.items():
                pokemon.ivs[stat] = value

        elif line_lower.endswith(" nature"):
            pokemon.nature = line.rsplit(" ", 1)[0].strip()

        elif line.startswith("-") or line.startswith("–"):
            move = line.lstrip("-–").strip()
            if move and len(pokemon.moves) < 4:
                pokemon.moves.append(move)

    if not pokemon.species:
        raise ShowdownParseError("Could not parse Pokemon species")

    return pokemon


def _parse_stat_spread(spread_str: str) -> dict:
    """Parse stat spread string like '252 Atk / 252 Spe / 4 HP'.

    Returns a dict with all stats, defaulting unspecified ones to 0.
    """
    stats = {"hp": 0, "atk": 0, "def": 0, "spa": 0, "spd": 0, "spe": 0}

    parts = spread_str.split("/")
    for part in parts:
        part = part.strip()
        if not part:
            continue

        match = re.match(r'(\d+)\s+(.+)', part)
        if match:
            value = int(match.group(1))
            stat_name = match.group(2).strip()

            # Normalize stat name
            normalized = STAT_NAMES.get(stat_name)
            if normalized:
                stats[normalized] = value

    return stats


def _parse_stat_spread_sparse(spread_str: str) -> dict:
    """Parse stat spread string, returning only specified stats.

    Unlike _parse_stat_spread, this doesn't fill in defaults.
    Used for IVs where unspecified stats should keep their default of 31.
    """
    stats = {}

    parts = spread_str.split("/")
    for part in parts:
        part = part.strip()
        if not part:
            continue

        match = re.match(r'(\d+)\s+(.+)', part)
        if match:
            value = int(match.group(1))
            stat_name = match.group(2).strip()

            # Normalize stat name
            normalized = STAT_NAMES.get(stat_name)
            if normalized:
                stats[normalized] = value

    return stats


def parse_showdown_team(paste: str) -> list[ParsedPokemon]:
    """
    Parse a full team from Showdown paste format.

    Pokemon are separated by blank lines.

    Args:
        paste: The full team paste

    Returns:
        List of ParsedPokemon (up to 6)

    Raises:
        ShowdownParseError: If parsing fails
    """
    # Split by double newlines (blank lines between Pokemon)
    pokemon_blocks = re.split(r'\n\s*\n', paste.strip())

    team = []
    for block in pokemon_blocks:
        block = block.strip()
        if not block:
            continue

        try:
            pokemon = parse_showdown_pokemon(block)
            team.append(pokemon)

            if len(team) >= 6:
                break
        except ShowdownParseError:
            # Skip unparseable blocks
            continue

    return team


class PasteFormatError(ValueError):
    """A set that cannot be written as a legal team-sheet paste."""


# Team sheets list the Pokemon before it Mega Evolves. These base names differ
# from the Mega form's stem.
_MEGA_BASE_NAMES = {"floette": "Floette-Eternal", "meowstic-male": "Meowstic", "meowstic-female": "Meowstic-F"}
# Paste spellings of a species whose Mega form is keyed by another stem.
_MEGA_FORM_STEMS = {"meowstic": "meowstic-male", "meowstic-m": "meowstic-male", "meowstic-f": "meowstic-female"}
# shortcut: a Mega form given with no base ability gets the species' first
# listed ability, except here where the standard pick is another one. Upgrade
# to usage data if players report a wrong default.
_DEFAULT_BASE_ABILITY = {"raichu": "lightning-rod"}
DEFAULT_STAT_LABEL = "EVs"


def _title(name: str) -> str:
    return name.replace("-", " ").title()


def tournament_identity(
    species: str, item: Optional[str], ability: Optional[str]
) -> tuple[str, Optional[str], Optional[str]]:
    """Species, item and ability as a team sheet lists them: base species holding its Mega Stone.

    Raises PasteFormatError when a Mega form has no known stone or a stone sits on the wrong species.
    """
    from ..calc.mega_evolution import (
        MEGA_STONE_SPECIES,
        _norm_item,
        get_mega_ability,
        is_mega_stone,
        mega_stone_for_form,
    )
    from ..data.abilities import species_abilities
    from ..utils.normalize import normalize_ability

    key = re.sub(r"[\s_]+", "-", species.strip().lower())
    held = _norm_item(item) if item and is_mega_stone(item) else None
    suffix = ""
    if key.startswith("mega-") or "-mega" in key:
        stone = mega_stone_for_form(key)
        if stone is None:
            raise PasteFormatError(f"No Mega Stone is known for {species}, so it cannot be written on a team sheet.")
        if key.startswith("mega-"):
            base = re.sub(r"-[xyz]$", "", key[5:])
        else:
            base = key.partition("-mega")[0]
        if held and held != stone:
            raise PasteFormatError(f"{_title(held)} does not Mega Evolve {species}; it needs {_title(stone)}.")
        mega_key, item = key, _title(stone)
    elif held:
        stem = held[:-2] if held[-2:] in ("-x", "-y", "-z") else held
        suffix = held[len(stem):]
        base = MEGA_STONE_SPECIES.get(stem, "")
        if not base:
            return species, item, ability  # a stone this server has no data for: leave the set as given
        if key != base and not key.startswith(base + "-"):
            raise PasteFormatError(f"{item} does not belong on {species}; it Mega Evolves {_title(base)}.")
        base, mega_key = key, f"{base}-mega{suffix}"
    else:
        return species, item, ability
    mega_ability = get_mega_ability(mega_key)
    if not ability or (mega_ability and normalize_ability(ability) == normalize_ability(mega_ability)):
        listed = species_abilities(base) or species_abilities(base.split("-")[0])
        chosen = _DEFAULT_BASE_ABILITY.get(base) or (listed[0] if listed else None)
        ability = _title(chosen) if chosen else None
    species = _MEGA_BASE_NAMES.get(base) or format_showdown_species(base)
    if "mega" in species.lower().split("-"):
        raise PasteFormatError(f"{species} is still a Mega form name; team sheets need the base species.")
    return species, item, ability


def normalize_mega_paste(parsed: ParsedPokemon) -> ParsedPokemon:
    """One internal shape for both ways of writing a Mega: Mega form name, stone, Mega ability.

    "Raichu @ Raichunite Y" and "Raichu-Mega-Y" give the same set. An ability typed
    for the base species is kept in ``base_ability``. Sets that are not a known Mega
    come back unchanged. Raises PasteFormatError for a stone on the wrong species.
    """
    from ..calc.mega_evolution import (
        MEGA_STONE_SPECIES,
        _norm_item,
        get_mega_ability,
        is_mega_stone,
        mega_stone_for_form,
    )
    from ..utils.normalize import normalize_ability

    key = re.sub(r"[\s_]+", "-", parsed.species.strip().lower())
    held = _norm_item(parsed.item) if parsed.item and is_mega_stone(parsed.item) else None
    item = parsed.item
    form: Optional[str]
    if key.startswith("mega-") or "-mega" in key:
        form = key
        if key.startswith("mega-"):
            rest = key[5:]
            tail = rest[-2:] if rest[-2:] in ("-x", "-y", "-z") else ""
            form = f"{rest[:len(rest) - len(tail)]}-mega{tail}"
        stone = mega_stone_for_form(form)
        if held and stone and held != stone:
            raise PasteFormatError(
                f"{_title(held)} does not Mega Evolve {parsed.species}; it needs {_title(stone)}."
            )
        if not item and stone:
            item = _title(stone)
    elif held:
        stem = held[:-2] if held[-2:] in ("-x", "-y", "-z") else held
        suffix = held[len(stem):]
        base = MEGA_STONE_SPECIES.get(stem, "")
        if not base:
            return parsed  # a stone this server has no data for
        if key != base and not key.startswith(base + "-"):
            raise PasteFormatError(
                f"{parsed.item} does not belong on {parsed.species}; it Mega Evolves {_title(base)}."
            )
        # Form-qualified Megas ("tatsugiri-curly-mega") first, then the plain one.
        stem = _MEGA_FORM_STEMS.get(key, key)
        form = next((f for f in (f"{stem}-mega{suffix}", f"{base}-mega{suffix}") if get_mega_ability(f)), None)
    else:
        return parsed
    mega_ability = get_mega_ability(form) if form else None
    if not form or mega_ability is None:
        return parsed
    typed = parsed.ability
    is_base = bool(typed) and normalize_ability(typed or "") != normalize_ability(mega_ability)
    changed = replace(
        parsed,
        species=form,
        item=item,
        ability=mega_ability,
        base_ability=typed if is_base else parsed.base_ability,
    )
    return parsed if changed == parsed else changed


async def resolve_paste_pokemon(pokeapi: Any, parsed: ParsedPokemon) -> tuple[ParsedPokemon, str, Any, list[str]]:
    """Normalise a parsed set and fetch its data: (set, API species name, base stats, types).

    A Mega form the data source lacks falls back to the set exactly as given.
    """
    normalized = normalize_mega_paste(parsed)
    try:
        name = normalized.species.lower().replace(" ", "-")
        return normalized, name, await pokeapi.get_base_stats(name), await pokeapi.get_pokemon_types(name)
    except Exception:
        if normalized is parsed:
            raise
    name = parsed.species.lower().replace(" ", "-")
    return parsed, name, await pokeapi.get_base_stats(name), await pokeapi.get_pokemon_types(name)


def mega_stone_warnings(items: list[Optional[str]]) -> list[str]:
    """Warn when two or more held items are Mega Stones."""
    from ..calc.mega_evolution import is_mega_stone

    count = sum(1 for item in items if is_mega_stone(item))
    if count < 2:
        return []
    return [f"{count} Pokemon hold a Mega Stone; only one can Mega Evolve per battle."]


def export_pokemon_to_showdown(
    species: str,
    nickname: Optional[str] = None,
    gender: Optional[str] = None,
    item: Optional[str] = None,
    ability: Optional[str] = None,
    level: int = 50,
    shiny: bool = False,
    tera_type: Optional[str] = None,
    evs: Optional[dict] = None,
    ivs: Optional[dict] = None,
    nature: str = "Serious",
    moves: Optional[list] = None,
    sps: Optional[dict] = None,
    stat_label: Optional[str] = None,
    as_given: bool = False,
) -> str:
    """
    Export a Pokemon to Showdown paste format, as a tournament team sheet reads it.

    A Mega form is written as its base species holding the Mega Stone, with the
    base ability. Champions Stat Points go on an "EVs:" line unless
    stat_label is "SPs".

    Args:
        species: Pokemon species name
        nickname: Optional nickname
        gender: Optional gender ("M" or "F")
        item: Held item
        ability: Pokemon ability
        level: Pokemon level
        shiny: Whether shiny
        tera_type: Tera type
        evs: EV spread dict
        ivs: IV spread dict
        nature: Nature name
        moves: List of move names
        as_given: Skip the team-sheet rewrite of species, item and ability

    Returns:
        Showdown paste format string
    """
    lines = []
    if not as_given:
        species, item, ability = tournament_identity(species, item, ability)
    label = stat_label or DEFAULT_STAT_LABEL
    if label not in ("EVs", "SPs"):
        raise PasteFormatError('stat_label must be "EVs" or "SPs"')

    # First line: [Nickname (]Species[)] [(Gender)] [@ Item]
    first_line = ""

    if nickname:
        first_line = f"{nickname} ({species})"
    else:
        first_line = species

    if gender:
        first_line += f" ({gender})"

    if item:
        first_line += f" @ {item}"

    lines.append(first_line)

    # Ability
    if ability:
        lines.append(f"Ability: {ability}")

    # Team sheets always state the level.
    lines.append(f"Level: {level}")

    # Shiny
    if shiny:
        lines.append("Shiny: Yes")

    # Tera Type
    if tera_type:
        lines.append(f"Tera Type: {tera_type}")

    # SPs (Champions) take precedence over EVs when present
    if sps:
        sp_parts = []
        for stat in ["hp", "atk", "def", "spa", "spd", "spe"]:
            if sps.get(stat, 0) > 0:
                sp_parts.append(f"{sps[stat]} {STAT_EXPORT_NAMES[stat]}")
        if sp_parts:
            lines.append(f"{label}: {' / '.join(sp_parts)}")
    elif evs:
        ev_parts = []
        for stat in ["hp", "atk", "def", "spa", "spd", "spe"]:
            if evs.get(stat, 0) > 0:
                ev_parts.append(f"{evs[stat]} {STAT_EXPORT_NAMES[stat]}")

        if ev_parts:
            lines.append(f"EVs: {' / '.join(ev_parts)}")

    # Nature
    lines.append(f"{nature} Nature")

    # IVs (only non-31 values)
    if ivs:
        iv_parts = []
        for stat in ["hp", "atk", "def", "spa", "spd", "spe"]:
            if ivs.get(stat, 31) != 31:
                iv_parts.append(f"{ivs[stat]} {STAT_EXPORT_NAMES[stat]}")

        if iv_parts:
            lines.append(f"IVs: {' / '.join(iv_parts)}")

    # Moves
    if moves:
        for move in moves[:4]:
            lines.append(f"- {move}")

    return "\n".join(lines)


def build_dual_paste_payload(
    species: str,
    nature: str,
    evs: dict,
    *,
    format_system: str = "mainline",
    item: Optional[str] = None,
    ability: Optional[str] = None,
    tera_type: Optional[str] = None,
    moves: Optional[list] = None,
    ivs: Optional[dict] = None,
) -> dict:
    """Return both EV and SP showdown pastes plus the spread in both units.

    Tools that build a spread internally as EVs (because the search is
    EV-grained) can call this once to produce the response payload that
    works in either format: mainline tools see an EV paste; Champions
    tools see an SP paste; both are always present. The chosen
    `showdown_paste` follows `format_system`.

    Returns a dict suitable for spreading into success_response().
    """
    from ..calc.conversion import evs_to_sps_spread
    from ..models.pokemon import EVSpread

    ev_obj = EVSpread(
        hp=evs.get("hp", 0),
        attack=evs.get("atk", evs.get("attack", 0)),
        defense=evs.get("def", evs.get("defense", 0)),
        special_attack=evs.get("spa", evs.get("special_attack", 0)),
        special_defense=evs.get("spd", evs.get("special_defense", 0)),
        speed=evs.get("spe", evs.get("speed", 0)),
    )
    ev_dict = {
        "hp": ev_obj.hp,
        "atk": ev_obj.attack,
        "def": ev_obj.defense,
        "spa": ev_obj.special_attack,
        "spd": ev_obj.special_defense,
        "spe": ev_obj.speed,
    }

    mainline_paste = export_pokemon_to_showdown(
        species=species, nature=nature, evs=ev_dict,
        item=item, ability=ability, tera_type=tera_type, moves=moves, ivs=ivs,
    )

    sp_obj = evs_to_sps_spread(ev_obj, round_mode="ceil")
    sp_dict = {
        "hp": sp_obj.hp, "atk": sp_obj.attack, "def": sp_obj.defense,
        "spa": sp_obj.special_attack, "spd": sp_obj.special_defense, "spe": sp_obj.speed,
    }
    champions_paste = export_pokemon_to_showdown(
        species=species, nature=nature, sps=sp_dict,
        item=item, ability=ability, tera_type=tera_type, moves=moves, ivs=ivs,
    )

    primary = champions_paste if format_system == "champions" else mainline_paste
    return {
        "format_system": format_system,
        "showdown_paste": primary,
        "mainline_showdown_paste": mainline_paste,
        "champions_showdown_paste": champions_paste,
        "spread_evs": {**ev_dict, "total": ev_obj.total},
        "spread_sps": {**sp_dict, "total": sp_obj.total},
    }


def export_team_to_showdown(team: list[dict]) -> str:
    """
    Export a full team to Showdown paste format.

    Args:
        team: List of Pokemon dicts with keys matching export_pokemon_to_showdown args

    Returns:
        Full team paste with blank lines between Pokemon
    """
    pokemon_pastes = []

    for pokemon in team[:6]:
        paste = export_pokemon_to_showdown(**pokemon)
        pokemon_pastes.append(paste)

    return "\n\n".join(pokemon_pastes)


def parsed_to_ev_spread(parsed: ParsedPokemon) -> EVSpread:
    """Convert ParsedPokemon EVs to EVSpread model."""
    return EVSpread(
        hp=parsed.evs.get("hp", 0),
        attack=parsed.evs.get("atk", 0),
        defense=parsed.evs.get("def", 0),
        special_attack=parsed.evs.get("spa", 0),
        special_defense=parsed.evs.get("spd", 0),
        speed=parsed.evs.get("spe", 0),
    )


def parsed_to_sp_spread(parsed: ParsedPokemon) -> Optional[StatPointSpread]:
    """Convert ParsedPokemon SPs to StatPointSpread model.

    Returns None if the paste did not declare a Champions SPs line.
    """
    if parsed.sps is None:
        return None

    # Validate per-stat cap with a readable message before Pydantic raises a
    # cryptic ValidationError. Champions caps each stat at 32 SP.
    _SP_LABELS = {
        "hp": "HP", "atk": "Atk", "def": "Def",
        "spa": "SpA", "spd": "SpD", "spe": "Spe",
    }
    for stat, label in _SP_LABELS.items():
        value = parsed.sps.get(stat, 0)
        if value > 32:
            raise ShowdownParseError(
                f"{label} {value} exceeds Champions per-stat cap of 32"
            )

    # StatPointSpread enforces per-stat le=32 but not the 66-point total, so
    # validate the budget here.
    total = sum(parsed.sps.get(s, 0) for s in _SP_LABELS)
    if total > 66:
        raise ShowdownParseError(
            f"Stat Point total ({total}) exceeds Champions budget of 66"
        )

    try:
        return StatPointSpread(
            hp=parsed.sps.get("hp", 0),
            attack=parsed.sps.get("atk", 0),
            defense=parsed.sps.get("def", 0),
            special_attack=parsed.sps.get("spa", 0),
            special_defense=parsed.sps.get("spd", 0),
            speed=parsed.sps.get("spe", 0),
        )
    except pydantic.ValidationError as exc:
        raise ShowdownParseError(f"Invalid Champions stat points: {exc}") from exc


def parsed_to_iv_spread(parsed: ParsedPokemon) -> IVSpread:
    """Convert ParsedPokemon IVs to IVSpread model."""
    return IVSpread(
        hp=parsed.ivs.get("hp", 31),
        attack=parsed.ivs.get("atk", 31),
        defense=parsed.ivs.get("def", 31),
        special_attack=parsed.ivs.get("spa", 31),
        special_defense=parsed.ivs.get("spd", 31),
        speed=parsed.ivs.get("spe", 31),
    )


def evs_line_looks_like_sps(parsed: ParsedPokemon) -> bool:
    """Return True when the paste's ``EVs:`` line plausibly holds SP values.

    Pokemon Showdown's own teambuilder reuses the ``EVs:`` line for Champions
    formats, writing SP-scale numbers (0-32 per stat, 66 total) instead of
    real EVs. A spread qualifies when at least one value is set and every
    value fits the Champions budget.
    """
    if parsed.sps is not None or not parsed.evs:
        return False
    values = list(parsed.evs.values())
    return (
        any(v > 0 for v in values)
        and all(0 <= v <= 32 for v in values)
        and sum(values) <= 66
    )


def has_sp_spread(parsed: ParsedPokemon) -> bool:
    """True when the paste carries a Champions Stat Point spread.

    That is an ``SPs:`` line, or an ``EVs:`` line on the SP scale (see
    ``evs_line_looks_like_sps``). Format detection treats it as a Champions signal.
    """
    return bool(parsed.sps) or evs_line_looks_like_sps(parsed)


def parsed_to_pokemon_build(
    parsed: ParsedPokemon,
    base_stats,
    types: list[str],
    *,
    extra_kwargs: Optional[dict] = None,
    format_hint: Optional[str] = None,
) -> PokemonBuild:
    """Build a PokemonBuild from a ParsedPokemon with the correct format.

    If the paste declared a Champions SPs line (``parsed.sps`` non-empty), the
    build is created with ``format_system="champions"`` and ``sps`` populated
    (``evs`` left at the all-zero default). Otherwise it is a mainline build
    with ``evs`` populated from the paste.

    Official Showdown Champions pastes reuse the ``EVs:`` line with SP-scale
    numbers rather than an ``SPs:`` line. When the active format resolves to
    Champions (via ``format_hint`` or read-only session/name detection) and
    the EV line fits the SP budget (each value 0-32, total <= 66), the EV
    values are reinterpreted as Stat Points.

    Args:
        parsed: ParsedPokemon from ``parse_showdown_pokemon``.
        base_stats: BaseStats for the species (fetched by the caller).
        types: Type list for the species.
        extra_kwargs: Optional dict of additional PokemonBuild kwargs to set
            or override (e.g. a normalized ``name``/``species``).
        format_hint: "champions" or "mainline" to skip detection; None to
            resolve read-only from the session / species name.

    Returns:
        A validated PokemonBuild.

    Raises:
        ShowdownParseError: If the Champions SPs allocation is invalid.
    """
    if parsed.sps is None and format_hint != "mainline" and evs_line_looks_like_sps(parsed):
        if format_hint == "champions":
            is_champions = True
        else:
            from ..rules.format_detect import detect_champions_format
            is_champions = detect_champions_format(parsed.species)
        if is_champions:
            parsed = replace(parsed, sps=dict(parsed.evs), evs={
                "hp": 0, "atk": 0, "def": 0, "spa": 0, "spd": 0, "spe": 0,
            })
    kwargs: dict = {
        "name": parsed.species,
        "base_stats": base_stats,
        "types": types,
        "nature": parsed_to_nature(parsed),
        "ivs": parsed_to_iv_spread(parsed),
        "level": parsed.level,
        "item": parsed.item,
        "ability": parsed.ability,
        "base_ability": parsed.base_ability,
        "tera_type": parsed.tera_type,
        "moves": list(parsed.moves),
    }

    if parsed.sps:
        sps = parsed_to_sp_spread(parsed)
        kwargs["format_system"] = "champions"
        kwargs["sps"] = sps
        kwargs["evs"] = EVSpread()
        # Champions has no IVs (everything acts as 31); ignore any IVs: line.
        kwargs["ivs"] = IVSpread()
    else:
        kwargs["format_system"] = "mainline"
        kwargs["evs"] = parsed_to_ev_spread(parsed)

    if extra_kwargs:
        kwargs.update(extra_kwargs)

    return PokemonBuild(**kwargs)


def parsed_to_nature(parsed: ParsedPokemon) -> Nature:
    """Convert ParsedPokemon nature string to Nature enum."""
    try:
        return Nature(parsed.nature.lower())
    except ValueError:
        return Nature.SERIOUS


def pokemon_build_to_showdown(pokemon: PokemonBuild, stat_label: Optional[str] = None, strict: bool = False) -> str:
    """
    Convert a PokemonBuild model to Showdown paste format.

    Args:
        pokemon: PokemonBuild instance
        stat_label: "EVs" (default) or "SPs" for the Champions Stat Point line
        strict: Raise PasteFormatError for a Mega form with no known Mega Stone
            (the export tools). Otherwise such a set is written as given, so a
            calc result still carries a paste.

    Returns:
        Showdown paste format string
    """
    from ..calc.mega_evolution import get_mega_ability, is_mega_stone, mega_stone_for_form
    from ..utils.normalize import normalize_ability

    # Convert PokemonBuild to dict format for export_pokemon_to_showdown.
    # Preserve hyphenated form suffixes (e.g. "Urshifu-Rapid-Strike").
    species = format_showdown_species(pokemon.name)

    # Champions builds emit an SPs line and skip EVs
    sps_dict = None
    if pokemon.is_champions() and pokemon.sps is not None:
        sps_dict = {
            "hp": pokemon.sps.hp,
            "atk": pokemon.sps.attack,
            "def": pokemon.sps.defense,
            "spa": pokemon.sps.special_attack,
            "spd": pokemon.sps.special_defense,
            "spe": pokemon.sps.speed,
        }

    # Convert EVSpread to dict
    evs_dict = {
        "hp": pokemon.evs.hp,
        "atk": pokemon.evs.attack,
        "def": pokemon.evs.defense,
        "spa": pokemon.evs.special_attack,
        "spd": pokemon.evs.special_defense,
        "spe": pokemon.evs.speed,
    }

    # Convert IVSpread to dict (only include non-31 values)
    ivs_dict = {}
    if pokemon.ivs.hp != 31:
        ivs_dict["hp"] = pokemon.ivs.hp
    if pokemon.ivs.attack != 31:
        ivs_dict["atk"] = pokemon.ivs.attack
    if pokemon.ivs.defense != 31:
        ivs_dict["def"] = pokemon.ivs.defense
    if pokemon.ivs.special_attack != 31:
        ivs_dict["spa"] = pokemon.ivs.special_attack
    if pokemon.ivs.special_defense != 31:
        ivs_dict["spd"] = pokemon.ivs.special_defense
    if pokemon.ivs.speed != 31:
        ivs_dict["spe"] = pokemon.ivs.speed

    # Convert item name (hyphenated to spaced title case)
    item = pokemon.item.replace("-", " ").title() if pokemon.item else None

    # Convert ability name
    # A base ability typed on import is written back; the Mega's own is not sheet-legal.
    # An ability changed since import wins over the stored base ability.
    mega_ability = get_mega_ability(pokemon.name)
    is_mega_own = bool(mega_ability) and normalize_ability(pokemon.ability or "") == normalize_ability(mega_ability or "")
    sheet_ability = (pokemon.base_ability if is_mega_own else None) or pokemon.ability

    # A Mega form with no Mega Stone in the data has no team-sheet spelling.
    stoneless = bool(mega_ability) and mega_stone_for_form(pokemon.name) is None and not is_mega_stone(pokemon.item)
    if stoneless and strict and pokemon.name.lower() == "rayquaza-mega":
        # Rayquaza Mega Evolves by knowing Dragon Ascent, so its sheet names the base species.
        species, stoneless = "Rayquaza", False
        if is_mega_own and not pokemon.base_ability:
            sheet_ability = "air-lock"
    ability = sheet_ability.replace("-", " ").title() if sheet_ability else None

    # Convert tera type
    tera_type = pokemon.tera_type.replace("-", " ").title() if pokemon.tera_type else None

    # Convert nature
    nature = pokemon.nature.value.title()

    return export_pokemon_to_showdown(
        species=species,
        item=item,
        ability=ability,
        level=pokemon.level,
        tera_type=tera_type,
        evs=evs_dict,
        sps=sps_dict,
        ivs=ivs_dict if ivs_dict else None,
        nature=nature,
        moves=pokemon.moves if pokemon.moves else None,
        stat_label=stat_label,
        as_given=stoneless and not strict,
    )
