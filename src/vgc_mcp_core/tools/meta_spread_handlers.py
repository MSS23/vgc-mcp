"""optimise_spread_vs_meta: a Champions SP spread against the live tournament meta.

Threats and their sets (item, ability, nature, moves) come from Limitless team
lists. Those lists carry no Stat Points, so every opponent gets an ASSUMED
spread: 32 SP in the stat its chosen move attacks with, 32 SP Speed. The
search reuses the Champions survival search (`_find_champions_survival_allocation`)
and `find_speed_sps_to_outspeed`; no new damage maths.
"""

from __future__ import annotations

import math
from typing import Any, Optional

from ..api import limitless as lt
from ..calc.champions_optimization import SP_PER_STAT_MAX, SP_TOTAL_MAX, find_speed_sps_to_outspeed
from ..calc.damage import calculate_damage
from ..calc.mega_evolution import get_mega_ability
from ..calc.stats import calculate_all_stats
from ..calc.stats_champions import calculate_speed_sp
from ..data_source import limitless_source
from ..formats.showdown import pokemon_build_to_showdown
from ..models.move import GEN9_SPECIAL_MOVES, MoveCategory
from ..models.pokemon import Nature, StatPointSpread
from ..rules.regulation_loader import get_regulation_config
from ..utils.errors import ErrorCodes, error_response, pokemon_not_found_error
from ..utils.normalize import normalize_item, normalize_move, reorder_mega_prefix
from .build_helpers import build_pokemon
from .meta_handlers import MetaSource, resolve_regulation_arg, unknown_regulation
from .spread_champions import _find_champions_survival_allocation, _prepare_single_threat_build
from .spread_common import useful_natures

ASSUMPTION = "Limitless team lists do not include Stat Points; opponent spreads are ASSUMED."
SURVIVAL_TARGET = 93.75  # survive at least 15 of the 16 damage rolls
_STATS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
_BOOSTS = {"attack": ("adamant", "lonely", "naughty", "brave"), "special_attack": ("modest", "mild", "rash", "quiet")}


def _top(d: dict[str, float]) -> Optional[str]:
    return next(iter(d), None)


def _speed_mult(item: Optional[str]) -> float:
    """Held-item Speed multiplier (Choice Scarf), for either side."""
    return 1.5 if item and normalize_item(item) == "choice-scarf" else 1.0


def _root(name: str) -> str:
    return reorder_mega_prefix(name).split("-")[0]


async def _threat(pokeapi: Any, row: dict[str, Any], snap: dict[str, Any], me_base_build: Any) -> dict[str, Any]:
    """Most common Limitless set for a meta threat, with its strongest move vs us."""
    summary = lt.species_summary(snap, row["species"]) or {}
    item = _top(summary.get("items", {}))
    nature = (_top(summary.get("natures", {})) or "Serious").lower()
    ability = _top(summary.get("abilities", {}))
    if row["species"].startswith("Mega "):
        ability = get_mega_ability(row["id"]) or ability
    best = None
    for move_name in list(summary.get("moves", {}))[:6]:
        try:
            built = await _prepare_single_threat_build(
                pokeapi, None, row["id"], normalize_move(move_name), nature, SP_PER_STAT_MAX, item, ability, None,
                defender_ability=me_base_build.ability,
            )
            off_stat = "attack" if built["is_physical"] else "special_attack"
            if GEN9_SPECIAL_MOVES.get(normalize_move(built["move"].name), {}).get("uses_user_defense"):
                off_stat = "defense"
            built["attacker"].sps = StatPointSpread(**{off_stat: 32, "speed": 32})
            built["offensive_stat"] = off_stat
        except Exception:  # noqa: BLE001 - unknown move/species: try the next move
            continue
        if built["move"].category == MoveCategory.STATUS or not built["move"].power:
            continue
        result = calculate_damage(built["attacker"], me_base_build, built["move"], built["modifiers"])
        if best is None or result.max_percent > best[1]:
            best = (built, result.max_percent)
    if best is None:
        raise ValueError("no damaging move in its common set")
    built = best[0]
    off = built["offensive_stat"]
    off_label = {"attack": "Atk", "special_attack": "SpA", "defense": "Def"}[off]
    base_speed = built["attacker"].base_stats.speed
    speed = math.floor(calculate_speed_sp(base_speed, 31, SP_PER_STAT_MAX, 50, Nature(nature)) * _speed_mult(item))
    return {
        **built,
        "species": row["species"],
        "usage_pct": row["usage_pct"],
        "speed": speed,
        "spread_label": "ASSUMED",
        "spread_assumption": (
            f"{nature.title()} 32 SP {off_label} / 32 SP Spe"
            + (" (Choice Scarf x1.5 Speed)" if _speed_mult(item) > 1 else "")
        ),
    }


async def optimise_spread_vs_meta(
    pokeapi: Any,
    smogon: Any,
    pokemon: str,
    nature: Optional[str],
    item: Optional[str],
    ability: Optional[str],
    top_n: int,
    survive: bool,
    outspeed: bool,
    regulation: Optional[str],
) -> dict[str, Any]:
    cfg = get_regulation_config()
    code = resolve_regulation_arg(smogon, regulation)
    if code is None:
        return unknown_regulation(regulation)
    if cfg.get_format_system(code) != "champions":
        return error_response(
            ErrorCodes.INVALID_PARAMETER,
            f"optimise_spread_vs_meta needs a Pokemon Champions regulation (Stat Points); {code} uses EVs.",
            suggestions=["Pass regulation='Reg M-D'", "Use optimize_multi_survival_spread for EV spreads"],
        )
    if item and cfg.is_item_banned(item, code):
        return error_response(
            ErrorCodes.INVALID_PARAMETER,
            f"{item} is not available in Pokemon Champions ({code}).",
            suggestions=["Pick another item, e.g. Sitrus Berry or Choice Scarf"],
            banned_item=item,
        )
    try:
        snap = await lt.get_limitless_client().get_snapshot(code)
    except lt.LimitlessError as e:
        return error_response(ErrorCodes.API_ERROR, f"Tournament team lists are unavailable: {e}")
    if not snap.get("lists"):
        return error_response(ErrorCodes.API_ERROR, f"No {code} tournament team lists in the last {snap.get('days')} days.")
    src = MetaSource("limitless", code, limitless_source(snap), snapshot=snap)

    try:
        my_base = await pokeapi.get_base_stats(pokemon)
        my_types = await pokeapi.get_pokemon_types(pokemon)
    except Exception:  # noqa: BLE001
        return pokemon_not_found_error(pokemon)
    mine = lt.species_summary(snap, pokemon) or {}
    item = item or _top(mine.get("items", {}))
    if item and cfg.is_item_banned(item, code):
        item = None
    ability = ability or _top(mine.get("abilities", {}))
    nature_name = (nature or _top(mine.get("natures", {})) or "serious").lower()
    try:
        my_nature = Nature(nature_name)
    except ValueError:
        return error_response(ErrorCodes.INVALID_NATURE, f"Unknown nature: {nature}")

    # Compare identical moves from one snapshot against every candidate.
    baseline = build_pokemon(
        name=pokemon, base_stats=my_base, types=my_types, nature=my_nature if nature else Nature("serious"),
        champions=True, spread=StatPointSpread(), item=item, ability=ability,
    )
    top_n = max(1, min(6, top_n))
    rows = [r for r in lt.usage_rows(snap) if _root(r["id"]) != _root(pokemon)][:top_n]
    threats: list[dict[str, Any]] = []
    skipped: list[dict[str, str]] = []
    for row in rows:
        try:
            threats.append(await _threat(pokeapi, row, snap, baseline))
        except Exception as e:  # noqa: BLE001
            skipped.append({"species": row["species"], "reason": f"Skipped: {e}"})

    def solve(my_nature: Nature) -> dict[str, Any]:
        nature_name = my_nature.value
        uncovered = skipped.copy()

        def my_build(alloc: dict[str, int]) -> Any:
            return build_pokemon(
                name=pokemon, base_stats=my_base, types=my_types, nature=my_nature, champions=True,
                spread=StatPointSpread(**alloc), item=item, ability=ability,
            )

        def survival(targets: list[dict[str, Any]], speed_sps: int) -> Optional[dict[str, Any]]:
            if not targets:
                return {"hp_sp": 0, "def_sp": 0, "spd_sp": 0, "total_sp": speed_sps}
            return _find_champions_survival_allocation(
                pokemon, my_base, my_types, my_nature, targets, item, ability, None,
                SP_TOTAL_MAX - speed_sps, target_survival=SURVIVAL_TARGET, speed_sps=speed_sps,
            )

        my_mult = _speed_mult(item)

        def speed_need(target: int) -> Optional[int]:
            # Without a Speed item this is find_speed_sps_to_outspeed; with Scarf, check the boosted stat.
            if my_mult == 1.0:
                return find_speed_sps_to_outspeed(my_base.speed, target, my_nature)
            return next((sp for sp in range(SP_PER_STAT_MAX + 1)
                         if math.floor(calculate_speed_sp(my_base.speed, 31, sp, 50, my_nature) * my_mult) > target), None)

        need = {t["species"]: speed_need(t["speed"]) for t in threats}
        speed_targets = [t for t in threats if outspeed and need[t["species"]] is not None]
        for t in threats:
            if outspeed and need[t["species"]] is None:
                uncovered.append({"species": t["species"], "reason": f"Cannot outspeed {t['speed']} Speed even with 32 SP."})
        cost: dict[str, int] = {}
        survive_targets = []
        for t in threats if survive else []:
            alone = survival([t], 0)
            if alone is None:
                uncovered.append({"species": t["species"], "reason": "Cannot survive its strongest move even with 66 SP."})
            else:
                cost[t["species"]] = alone["total_sp"]
                survive_targets.append(t)

        # Drop the costliest survival target until survival + Speed fit in 66 SP.
        survive_targets.sort(key=lambda t: cost[t["species"]])
        speed_sps = max((need[t["species"]] or 0 for t in speed_targets), default=0)
        found = survival(survive_targets, speed_sps)
        while found is None and survive_targets:
            dropped = survive_targets.pop()
            uncovered.append({"species": dropped["species"], "reason": "Dropped: survival plus Speed did not fit in 66 SP."})
            found = survival(survive_targets, speed_sps)
        found = found or {"hp_sp": 0, "def_sp": 0, "spd_sp": 0}

        alloc = {"hp": found["hp_sp"], "defense": found["def_sp"], "special_defense": found["spd_sp"], "speed": speed_sps}
        minimum = {**alloc, "total": sum(alloc.values())}
        minimum_build = my_build(alloc)
        minimum_speed = math.floor(calculate_all_stats(minimum_build)["speed"] * my_mult)
        benchmark_coverage = sum(
            (not survive or calculate_damage(t["attacker"], minimum_build, t["move"], t["modifiers"]).survival_percent >= SURVIVAL_TARGET)
            and (not outspeed or minimum_speed > t["speed"])
            for t in threats
        )
        boosted = next((s for s, ns in _BOOSTS.items() if nature_name in ns), None)
        off_stat = boosted or ("attack" if my_base.attack >= my_base.special_attack else "special_attack")
        left = SP_TOTAL_MAX - sum(alloc.values())
        for stat in (off_stat, "hp", "defense", "special_defense"):  # spare points: offense, then bulk
            add = min(SP_PER_STAT_MAX - alloc.get(stat, 0), left)
            alloc[stat] = alloc.get(stat, 0) + add
            left -= add
        final = my_build(alloc)
        stats = calculate_all_stats(final)
        my_speed = math.floor(stats["speed"] * my_mult)

        opponents = []
        for t in threats:
            result = calculate_damage(t["attacker"], final, t["move"], t["modifiers"])
            opponents.append({
                "species": t["species"],
                "usage_pct": t["usage_pct"],
                "set": {"item": t["item"], "ability": t["ability"], "nature": t["nature"].title(), "move": t["move"].name.replace("-", " ").title()},
                "spread_label": "ASSUMED",
                "spread_assumption": t["spread_assumption"],
                "damage_pct": f"{result.min_percent:.1f}-{result.max_percent:.1f}%",
                "survival_pct": result.survival_percent,
                "guaranteed_survival": result.survival_percent == 100,
                "survives": result.survival_percent >= SURVIVAL_TARGET,
                "their_speed": t["speed"],
                "your_speed": my_speed,
                "outspeeds_them": my_speed > t["speed"],
            })
        covered = sum(1 for o in opponents if (not survive or o["survives"]) and (not outspeed or o["outspeeds_them"]))
        paste = pokemon_build_to_showdown(final)
        result_dict = {
            "pokemon": pokemon,
            "regulation": code,
            "nature": nature_name.title(),
            "item": item,
            "ability": ability,
            "recommended_sps": {s: alloc.get(s, 0) for s in _STATS},
            "sp_total": sum(alloc.values()),
            "minimum_investment": minimum,
            "covered_count": covered,
            "benchmark_coverage_count": benchmark_coverage,
            "final_stats": stats,
            "showdown_paste": paste,
            "headline": f"{covered}/{len(opponents)} top meta threats covered ({sum(alloc.values())}/66 SP).",
            "opponents": opponents,
            "uncovered": uncovered,
            "assumptions": ASSUMPTION,
            "method": (
                f"Survive = survive at least {SURVIVAL_TARGET}% of damage rolls (not guaranteed) of the selected common move; "
                "outspeed = beat its assumed 32 SP Speed. Spare points go to offense, then bulk."
            ),
        }
        return src.attach(result_dict)

    if nature is not None:
        return solve(my_nature)
    results = [solve(Nature(candidate)) for candidate in useful_natures(my_base)]
    best = max(results, key=lambda r: (r["covered_count"], r["benchmark_coverage_count"], -r["minimum_investment"]["total"]))
    best["nature_comparison"] = [{
        "nature": r["nature"], "covered_count": r["benchmark_coverage_count"], "final_covered_count": r["covered_count"],
        "minimum_points": r["minimum_investment"]["total"],
    } for r in results]
    best["nature_selection_reasoning"] = (
        "Compared useful natures: most final matchups covered, then benchmark coverage, then lowest cost. "
        "The target-selection search is heuristic, not a global optimum."
    )
    return best
