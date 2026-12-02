"""Mega Evolution form lookup — base ability vs. mega ability swap.

When a base species mega-evolves it switches to a single fixed ability
(e.g. Manectric → Mega Manectric is Static/Lightning Rod → Intimidate).
The damage calc must use the post-mega ability when computing matchups
or it silently misses Intimidate's -1 Atk drop.

This is the canonical lookup. Use `get_mega_ability(name)` whenever you
have a Mega-form Pokemon and need its battle ability.
"""

from __future__ import annotations

# Mega form -> the single ability the form has after mega-evolving.
# Source: Bulbapedia / official Pokémon data, normalised to lowercase
# hyphen-form. Names match `pokeapi._normalize_name()` output.
MEGA_FORM_ABILITY: dict[str, str] = {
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
    "mewtwo-mega": "Insomnia",  # default Mega Y if unspecified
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
    # Pokemon Champions Megas (Serebii megaabilities.shtml, 2 Dec 2026). Keys
    # match PokeAPI / species_abilities.json spellings.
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
    "meowstic-mega": "Trace",  # no PokeAPI form; both genders share Trace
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
    "tatsugiri-mega": "Special Order",  # no PokeAPI form; all three share it
    "baxcalibur-mega": "Thermal Exchange",
}


def get_mega_ability(pokemon_name: str) -> str | None:
    """Return the ability of a Mega form, or None if not a Mega.

    `pokemon_name` should be the canonical hyphen-form (e.g.
    `manectric-mega`, `charizard-mega-y`). Match is case-insensitive
    and tolerates the `mega-` prefix shape too.
    """
    if not pokemon_name:
        return None
    n = pokemon_name.lower().strip().replace(" ", "-")
    if n in MEGA_FORM_ABILITY:
        return MEGA_FORM_ABILITY[n]
    if n.startswith("mega-"):
        rest = n[len("mega-"):]
        # Mega Charizard X / Mega Lucario Z -> charizard-mega-x / lucario-mega-z
        suffix = ""
        base = rest
        if rest.endswith(("-x", "-y", "-z")):
            base, suffix = rest[:-2], rest[-2:]
        canonical = f"{base}-mega{suffix}"
        if canonical in MEGA_FORM_ABILITY:
            return MEGA_FORM_ABILITY[canonical]
    return None


def is_mega_form(pokemon_name: str) -> bool:
    """True if the name resolves to a Mega-form species."""
    return get_mega_ability(pokemon_name) is not None


# Mega Stone (without its -x/-y/-z suffix) -> base species. Covers every stone
# usable in a Champions regulation (see `legal_mega_stones` in
# regulations.json). Names match canonical_names.json item spellings.
MEGA_STONE_SPECIES: dict[str, str] = {
    "venusaurite": "venusaur", "charizardite": "charizard", "blastoisinite": "blastoise",
    "beedrillite": "beedrill", "pidgeotite": "pidgeot", "clefablite": "clefable",
    "alakazite": "alakazam", "victreebelite": "victreebel", "slowbronite": "slowbro",
    "gengarite": "gengar", "kangaskhanite": "kangaskhan", "starminite": "starmie",
    "pinsirite": "pinsir", "gyaradosite": "gyarados", "aerodactylite": "aerodactyl",
    "dragoninite": "dragonite", "meganiumite": "meganium", "feraligite": "feraligatr",
    "ampharosite": "ampharos", "steelixite": "steelix", "scizorite": "scizor",
    "heracronite": "heracross", "skarmorite": "skarmory", "houndoominite": "houndoom",
    "tyranitarite": "tyranitar", "gardevoirite": "gardevoir", "sablenite": "sableye",
    "aggronite": "aggron", "medichamite": "medicham", "manectite": "manectric",
    "sharpedonite": "sharpedo", "cameruptite": "camerupt", "altarianite": "altaria",
    "banettite": "banette", "chimechite": "chimecho", "absolite": "absol",
    "glalitite": "glalie", "lopunnite": "lopunny", "garchompite": "garchomp",
    "lucarionite": "lucario", "abomasite": "abomasnow", "galladite": "gallade",
    "froslassite": "froslass", "emboarite": "emboar", "excadrite": "excadrill",
    "audinite": "audino", "chesnaughtite": "chesnaught", "delphoxite": "delphox",
    "greninjite": "greninja", "floettite": "floette", "meowsticite": "meowstic",
    "hawluchanite": "hawlucha", "crabominite": "crabominable", "drampanite": "drampa",
    "chandelurite": "chandelure", "golurkite": "golurk", "scovillainite": "scovillain",
    "glimmoranite": "glimmora", "raichunite": "raichu", "sceptilite": "sceptile",
    "blazikenite": "blaziken", "swampertite": "swampert", "mawilite": "mawile",
    "metagrossite": "metagross", "staraptite": "staraptor", "scolipite": "scolipede",
    "scraftinite": "scrafty", "eelektrossite": "eelektross", "pyroarite": "pyroar",
    "malamarite": "malamar", "barbaracite": "barbaracle", "dragalgite": "dragalge",
    "falinksite": "falinks", "salamencite": "salamence", "golisopite": "golisopod",
    "baxcalibrite": "baxcalibur",
    # Regulation M-D additions (not yet on Serebii's Champions items page).
    "heatranite": "heatran", "tatsugirinite": "tatsugiri",
    "latiasite": "latias", "latiosite": "latios",
}

# Held items that end in "ite" but are not Mega Stones.
_NOT_MEGA_STONES = {"eviolite", "meteorite", "black-augurite"}


def _norm_item(item: str) -> str:
    # Canonical normalizer, so Showdown's "GarchompiteZ" matches "garchompite-z".
    from ..utils.normalize import normalize_item

    return normalize_item(item.strip()).replace("'", "")


def is_mega_stone(item: str | None) -> bool:
    """True if a held item is a Mega Stone (e.g. "Garchompite Z", "manectite")."""
    if not item:
        return False
    n = _norm_item(item)
    if n in _NOT_MEGA_STONES:
        return False
    stem = n[:-2] if n[-2:] in ("-x", "-y", "-z") else n
    return stem in MEGA_STONE_SPECIES or stem.endswith("ite")


def mega_stone_for_form(pokemon_name: str) -> str | None:
    """Mega Stone that produces a Mega form, e.g. "garchomp-mega-z" -> "garchompite-z".

    Accepts the `mega-` prefix shape too. Returns None when the name is not a
    Mega form or its stone is not in `MEGA_STONE_SPECIES`.
    """
    n = pokemon_name.lower().strip().replace(" ", "-")
    if n.startswith("mega-"):
        rest = n[len("mega-"):]
        base, suffix = (rest[:-2], rest[-2:]) if rest[-2:] in ("-x", "-y", "-z") else (rest, "")
    elif "-mega" in n:
        base, _, tail = n.partition("-mega")
        suffix = tail if tail in ("-x", "-y", "-z") else ""
    else:
        return None
    # Form-qualified Megas ("tatsugiri-curly-mega", "meowstic-male-mega")
    # share their species' stone.
    for candidate in (base, base.split("-")[0]):
        for stone, species in MEGA_STONE_SPECIES.items():
            if species == candidate:
                return stone + suffix
    return None
