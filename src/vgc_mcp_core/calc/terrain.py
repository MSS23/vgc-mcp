"""Terrain effects depend on the battler on the relevant side of the move."""

from ..models.move import Move
from ..models.pokemon import PokemonBuild
from ..utils.normalize import normalize_ability, normalize_item, normalize_move
from .modifiers import DamageModifiers


def grounded(pokemon: PokemonBuild, mods: DamageModifiers, *, defending: bool = False) -> bool:
    """Infer ordinary field contact. An explicit flag covers Gravity, Smack Down etc."""
    if defending:
        override = mods.defender_grounded
        ability, item = mods.defender_ability, mods.defender_item
        tera = mods.defender_tera_type if mods.defender_tera_active else None
    else:
        override = mods.attacker_grounded
        ability, item = mods.attacker_ability, mods.attacker_item
        tera = mods.tera_type if mods.tera_active else None
    if override is not None:
        return override
    active_item = normalize_item((pokemon.item if item is None else item) or "")
    active_ability = normalize_ability((pokemon.ability if ability is None else ability) or "")
    if active_ability != "klutz":
        if active_item == "iron-ball":
            return True
        if active_item == "air-balloon":
            return False
    types = [tera] if tera and tera.lower() != "stellar" else pokemon.types
    return active_ability != "levitate" and not any(t.lower() == "flying" for t in types)


def spread_attack(attacker: PokemonBuild, move: Move, mods: DamageModifiers) -> bool:
    """Whether to apply doubles reduction and suppress Parental Bond for this hit."""
    if not mods.is_doubles or mods.multiple_targets is False:
        return False
    if mods.terrain == "psychic" and normalize_move(move.name) == "expanding-force":
        return grounded(attacker, mods)
    return move.is_spread and mods.multiple_targets is True
