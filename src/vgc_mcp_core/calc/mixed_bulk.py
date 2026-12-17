"""Rank defensive allocations by estimated damage taken per unit of HP."""

from collections.abc import Iterable

from ..models.pokemon import Nature, PokemonBuild
from .stats_champions import calculate_hp_sp, calculate_stat_sp


def bulk_score(hp: int, defense: int, special_defense: int, defense_bias: float = 0.5) -> float:
    """Harmonic mean of HP × Def and HP × SpD, weighted by physical pressure.

    This compares normalized incoming damage, before move-specific rounding,
    typing, items and abilities. Exact survival checks take precedence.
    """
    return hp * defense * special_defense / (
        defense_bias * special_defense + (1 - defense_bias) * defense
    )


def ranked_bulk_splits(
    seeds: Iterable[PokemonBuild], budget: int, *, free_hp: bool
) -> Iterable[tuple[PokemonBuild, dict[str, int]]]:
    """Rank full-budget Champions upgrades while preserving verified stat floors.

    Keep the minima for this exact HP row. With only Speed goals, the
    caller searched only HP=0 so consider all HP rows here.
    """
    ranked: list[tuple[float, int, int, int, int, PokemonBuild]] = []
    tables: dict[Nature, tuple[list[int], list[int]]] = {}
    for seed in seeds:
        sp = seed.sps
        assert sp is not None
        base = seed.base_stats
        left = budget - sp.attack - sp.special_attack - sp.speed
        if seed.nature not in tables:
            dm = seed.get_nature_modifier("defense")
            sm = seed.get_nature_modifier("special_defense")
            tables[seed.nature] = (
                [calculate_stat_sp(base.defense, 31, n, seed.level, dm) for n in range(33)],
                [calculate_stat_sp(base.special_defense, 31, n, seed.level, sm) for n in range(33)],
            )
        defs, spds = tables[seed.nature]
        for h in range(min(left, 32) + 1) if free_hp else (sp.hp,):
            hp = calculate_hp_sp(base.hp, 31, h, seed.level)
            for d in range(max(sp.defense, left - h - 32), min(32, left - h - sp.special_defense) + 1):
                s = left - h - d
                ranked.append((bulk_score(hp, defs[d], spds[s]), hp, h, d, s, seed))

    ranked.sort(key=lambda row: (row[0], row[1]), reverse=True)
    for _, _, h, d, s, seed in ranked:
        yield seed, {"hp": h, "defense": d, "special_defense": s}
