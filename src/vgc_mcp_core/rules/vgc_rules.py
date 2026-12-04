"""VGC regulation definitions and rule sets.

This module provides VGC regulation definitions, loading data from the
unified regulations.json configuration file via RegulationConfig.
"""

from dataclasses import dataclass
from typing import Optional

from .regulation_loader import get_regulation_config


@dataclass
class VGCRegulation:
    """Definition of a VGC regulation format."""
    name: str
    code: str  # e.g., "reg_f"
    restricted_limit: int  # Max restricted Pokemon allowed
    item_clause: bool  # No duplicate held items
    species_clause: bool  # No duplicate Pokemon species
    level: int  # Battle level
    pokemon_limit: int  # Max Pokemon on team
    bring_limit: int  # Pokemon brought to each battle
    description: str


def _build_regulation_from_config(code: str) -> Optional[VGCRegulation]:
    """Build a VGCRegulation from the config data."""
    config = get_regulation_config()
    reg_data = config.get_regulation(code)

    if not reg_data:
        return None

    return VGCRegulation(
        name=reg_data.get("name", code),
        code=code,
        restricted_limit=reg_data.get("restricted_limit", 2),
        item_clause=reg_data.get("item_clause", True),
        species_clause=reg_data.get("species_clause", True),
        level=reg_data.get("level", 50),
        pokemon_limit=reg_data.get("pokemon_limit", 6),
        bring_limit=reg_data.get("bring_limit", 4),
        description=reg_data.get("description", "")
    )


def get_regulation(code: str = None) -> Optional[VGCRegulation]:
    """
    Get a VGC regulation by code.

    Args:
        code: Regulation code (e.g., "reg_f"). If None, returns current regulation.

    Returns:
        VGCRegulation or None if not found
    """
    config = get_regulation_config()

    if code is None:
        code = config.current_regulation

    code = code.lower().replace(" ", "_").replace("-", "_")

    # Handle various input formats
    if not code.startswith("reg_"):
        code = f"reg_{code}"

    return _build_regulation_from_config(code)


def list_regulations() -> list[dict]:
    """Get all available regulations with basic info."""
    config = get_regulation_config()
    regulations = []

    for code in config.list_regulation_codes():
        reg = _build_regulation_from_config(code)
        if reg:
            regulations.append({
                "code": reg.code,
                "name": reg.name,
                "restricted_limit": reg.restricted_limit,
                "description": reg.description
            })

    return regulations


def get_current_regulation() -> VGCRegulation:
    """Get the current/default regulation."""
    config = get_regulation_config()
    reg = _build_regulation_from_config(config.current_regulation)
    if reg is None:
        # Misconfigured regulations.json — fail loudly here rather than leaking
        # None into every caller as a confusing AttributeError.
        raise ValueError(
            f"current_regulation {config.current_regulation!r} is not defined in regulations.json"
        )
    return reg


def validate_team_rules(team, regulation_code: str = None) -> dict:
    """
    Validate a team against VGC regulation rules.

    Args:
        team: Team object to validate
        regulation_code: Regulation to validate against (default: current)

    Returns:
        Dict with validation results
    """
    from .item_clause import check_item_clause
    from .restricted import count_restricted, find_banned, get_restricted_status

    regulation = get_regulation(regulation_code)
    if not regulation:
        return {
            "valid": False,
            "error": f"Unknown regulation: {regulation_code}"
        }

    config = get_regulation_config()
    reg_code = regulation.code
    legality_mode = config.get_legality_mode(reg_code)

    violations = []
    warnings = []

    # Get Pokemon names and items
    pokemon_names = [slot.pokemon.name for slot in team.slots]
    items = [slot.pokemon.item for slot in team.slots]

    # Check team size
    if len(team.slots) > regulation.pokemon_limit:
        violations.append(f"Team has {len(team.slots)} Pokemon (max {regulation.pokemon_limit})")

    if legality_mode == "allowlist":
        # Allowlist formats (e.g. Champions Reg MA): a species is legal only if
        # it's on the allowlist. The mainline banlist/restricted-limit logic does
        # not apply (restricted_limit is 0 / restricted list empty here), so
        # running it would be misleading.
        not_legal = [
            name for name in pokemon_names
            if not config.is_pokemon_legal(name, reg_code)
        ]
        if not_legal:
            violations.append(
                f"Not legal in {regulation.name}: {', '.join(not_legal)}"
            )
        restricted_count = 0
        restricted_pokemon = []
    else:
        # Check for banned Pokemon (validate against this regulation, not the
        # global session default — those can differ, e.g. a Champions default).
        banned = find_banned(pokemon_names, reg_code)
        if banned:
            violations.append(f"Banned Pokemon on team: {', '.join(banned)}")

        # Check restricted count
        restricted_count = count_restricted(pokemon_names, reg_code)
        restricted_pokemon = [
            name for name in pokemon_names
            if get_restricted_status(name, reg_code) == "restricted"
        ]

        if restricted_count > regulation.restricted_limit:
            violations.append(
                f"Too many restricted Pokemon: {restricted_count}/{regulation.restricted_limit} "
                f"({', '.join(restricted_pokemon)})"
            )

    # Mega Stones are regulation-specific (Garchompite Z is M-C only) and
    # unusable in mainline regs.
    illegal_stones = [
        f"{slot.pokemon.item} ({slot.pokemon.name})"
        for slot in team.slots
        if slot.pokemon.item and not config.is_mega_stone_legal(slot.pokemon.item, reg_code)
    ]
    if illegal_stones:
        violations.append(
            f"Mega Stone not usable in {regulation.name}: {', '.join(illegal_stones)}"
        )

    # Items a regulation bans outright (Throat Spray is not in Pokemon Champions).
    banned_items = [
        f"{slot.pokemon.item} ({slot.pokemon.name})"
        for slot in team.slots
        if config.is_item_banned(slot.pokemon.item, reg_code)
    ]
    if banned_items:
        violations.append(f"Item not usable in {regulation.name}: {', '.join(banned_items)}")

    # Check item clause
    if regulation.item_clause:
        item_result = check_item_clause(items)
        if not item_result["valid"]:
            violations.append(item_result["message"])

    # Check species clause
    if regulation.species_clause:
        # Normalize names for comparison (handle forms)
        base_names = []
        for name in pokemon_names:
            # Extract base species (before first hyphen for most forms)
            base = name.lower().split("-")[0]
            base_names.append(base)

        seen = set()
        duplicates = []
        for name in base_names:
            if name in seen:
                duplicates.append(name)
            seen.add(name)

        if duplicates:
            violations.append(f"Species clause violation: duplicate {', '.join(set(duplicates))}")

    return {
        "valid": len(violations) == 0,
        "violations": violations,
        "warnings": warnings,
        "restricted_count": restricted_count,
        "restricted_limit": regulation.restricted_limit,
        "restricted_pokemon": restricted_pokemon,
        "illegal_mega_stones": illegal_stones,
        "banned_items": banned_items,
        "team_size": len(team.slots),
        "message": (
            "Team is legal for " + regulation.name
            if len(violations) == 0
            else f"Team has {len(violations)} violation(s)"
        )
    }
