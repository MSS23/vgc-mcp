"""Pure exact benchmark verification and bounded spread candidate search."""

from bisect import bisect_left
from dataclasses import replace
from fractions import Fraction
from functools import lru_cache
from math import ceil
from typing import Any

from ..formats.showdown import pokemon_build_to_showdown
from ..models.move import GEN9_SPECIAL_MOVES, MoveCategory
from ..models.pokemon import EVSpread, Nature, PokemonBuild, StatPointSpread
from ..models.preparation import ResolvedBenchmark
from ..utils.normalize import normalize_move
from .damage import format_percent
from .mixed_bulk import bulk_score, ranked_bulk_splits
from .outcomes import calculate_move_outcomes
from .paired import Attack, PairRolls, pair_rolls, paired_survival
from .speed_goals import verify_speed_goal
from .stats import calculate_all_stats

STATS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
_LABELS = dict(zip(STATS, ("HP", "Atk", "Def", "SpA", "SpD", "Spe")))
_WHY = {
    "minimum_investment": "Meets the accepted goals with the fewest {units} ({investment}), leaving {spare} unspent.",
    "more_offense": "Meets the accepted goals, then spends the spare {units} on offense first.",
    "more_bulk": "Meets the accepted goals, then spends the spare {units} on bulk.",
}


def _attack(goal: ResolvedBenchmark) -> Attack:
    if goal.move is None:
        raise ValueError("Missing attack in a double target.")
    return goal.opponent, goal.move, goal.modifiers


def _pairs(benchmarks: list[ResolvedBenchmark]) -> dict[str, list[ResolvedBenchmark]]:
    pairs: dict[str, list[ResolvedBenchmark]] = {}
    for goal in benchmarks:
        if goal.request.pair_id:
            pairs.setdefault(goal.request.pair_id, []).append(goal)
    for name, group in pairs.items():
        if len(group) != 2 or len({(b.request.priority, b.request.required_probability,
                                   b.request.prior_damage) for b in group}) != 1:
            raise ValueError(f"Pair {name} needs two attacks with equal priority, survival target and prior damage.")
    return pairs


def verify_benchmarks(pokemon: PokemonBuild, benchmarks: list[ResolvedBenchmark]) -> dict[str, Any]:
    """Recalculate every constraint using the actual final build."""
    stats = calculate_all_stats(pokemon)
    pairs = _pairs(benchmarks)
    combined = {name: paired_survival(pokemon, _attack(a), _attack(b), a.request.prior_damage)
                for name, (a, b) in pairs.items()}
    rows: list[dict[str, Any]] = []
    for benchmark in benchmarks:
        spec = benchmark.request
        row: dict[str, Any] = {
            "kind": spec.kind, "priority": spec.priority, "opponent": benchmark.opponent.name,
            "opponent_showdown_paste": pokemon_build_to_showdown(benchmark.opponent),
            "source": benchmark.source,
        }
        if spec.kind == "outspeed":
            row.update(verify_speed_goal(pokemon, benchmark))
        elif spec.pair_id:
            pair = combined[spec.pair_id]
            hit = "first" if benchmark is pairs[spec.pair_id][0] else "second"
            chance = Fraction(100 * pair["roll_pairs_survived"], pair["roll_pairs_total"])
            row.update(pair, pair_id=spec.pair_id, pair_hit=hit, move=_attack(benchmark)[1].name,
                       damage=f"{pair[hit + '_min']}-{pair[hit + '_max']}",
                       damage_basis="individual hit, with the two moves applied in input order",
                       probability_basis="both attacks land in the same turn, no random secondary effects or end-of-turn recovery",
                       required_probability=spec.required_probability, actual_probability=float(chance),
                       passed=chance >= Fraction(str(spec.required_probability)),
                       attacker_showdown_paste=row["opponent_showdown_paste"],
                       defender_showdown_paste=pokemon_build_to_showdown(pokemon))
        else:
            if benchmark.move is None:
                raise ValueError("Damage benchmark is missing its resolved move")
            attacker, defender = (benchmark.opponent, pokemon) if spec.kind == "survive" else (pokemon, benchmark.opponent)
            outcomes = calculate_move_outcomes(attacker, defender, benchmark.move, benchmark.modifiers,
                                               include_accuracy=False, random_hits=False, max_uses=1)
            actual_probability = 1 - outcomes.ko_chances[0] if spec.kind == "survive" else outcomes.ko_chances[0]
            actual = float(actual_probability * 100)
            low, high = min(outcomes.damage_weights), max(outcomes.damage_weights)
            damage_range = f"{low}-{high} ({format_percent(int(low / outcomes.hp * 1000) / 10)}%-{format_percent(int(high / outcomes.hp * 1000) / 10)}%)"
            row.update({
                "move": benchmark.move.name, "damage": damage_range,
                "damage_basis": "net HP loss after any berry recovery or survival protection",
                "required_probability": spec.required_probability, "actual_probability": actual,
                "passed": actual_probability * 100 >= Fraction(str(spec.required_probability)),
                "attacker_showdown_paste": pokemon_build_to_showdown(attacker),
                "defender_showdown_paste": pokemon_build_to_showdown(defender),
                "conditions": spec.conditions, "probability_basis": "conditional on move landing and specified hit count",
            })
            if spec.kind == "survive":
                row["min_remaining_hp"] = max(0, outcomes.hp - high)
        if spec.kind != "outspeed":
            mods = benchmark.modifiers
            row["conditions"] = {**spec.conditions, "attack_stage": mods.attack_stage,
                                 "special_attack_stage": mods.special_attack_stage, "terrain": mods.terrain,
                                 "weather": mods.weather}
        rows.append(row)
    return {"verified": all(row["passed"] for row in rows), "benchmarks": rows,
            "stats": stats, "showdown_paste": pokemon_build_to_showdown(pokemon)}


def _allocation(pokemon: PokemonBuild) -> dict[str, int]:
    spread = pokemon.sps if pokemon.format_system == "champions" else pokemon.evs
    return {stat: int(getattr(spread, stat, 0)) for stat in STATS}


def _build(pokemon: PokemonBuild, nature: Nature, allocation: dict[str, int]) -> PokemonBuild:
    key = "sps" if pokemon.format_system == "champions" else "evs"
    spread = StatPointSpread(**allocation) if key == "sps" else EVSpread(**allocation)
    return pokemon.model_copy(update={"nature": nature, key: spread})


def _physical(goal: ResolvedBenchmark) -> bool:
    assert goal.move is not None
    special = GEN9_SPECIAL_MOVES.get(normalize_move(goal.move.name), {})
    return goal.move.category == MoveCategory.PHYSICAL or bool(special.get("targets_physical_defense"))


def _pair_candidates(
    pokemon: PokemonBuild, nature: Nature, mandatory: dict[str, int],
    goals: list[ResolvedBenchmark], values: list[int], budget: int,
) -> list[PokemonBuild]:
    """Joint defensive search. Cache per-move rolls by the stat the move hits.

    For fixed offense, Speed and nature, each ordinary hit uses just one defensive
    stat. This permits a mixed pair without a damage-engine call per HP/Def/SpD
    triple. Exact verification in the caller catches stat-dependent exceptions.
    """
    d_min = mandatory["defense"]
    mandatory = mandatory | {"defense": 0}
    left = budget - sum(mandatory.values())
    if left < 0:
        return []
    # One set of rolls per defense investment, even for mixed attacking pairs.
    # Independent single-stat probes avoid ever constructing an over-budget set.
    def probe(stat: str, amount: int) -> PokemonBuild:
        return _build(pokemon, nature, mandatory | {stat: amount})

    amounts = [n for n in values if n <= left]
    hps = [calculate_all_stats(probe("hp", n))["hp"] for n in amounts]
    defenses = [probe("defense", n) for n in amounts]
    specials = [probe("special_defense", n) for n in amounts]
    d_stats = [calculate_all_stats(p)["defense"] for p in defenses]
    s_stats = [calculate_all_stats(p)["special_defense"] for p in specials]
    singles: list[tuple[bool, list[tuple[int, int]]]] = []
    for goal in goals:
        if goal.request.kind != "survive" or goal.request.pair_id:
            continue
        attacker, move, mods = _attack(goal)
        limits: list[tuple[int, int]] = []
        for defender in defenses if _physical(goal) else specials:
            summary = calculate_move_outcomes(attacker, defender, move, mods,
                                              include_accuracy=False, random_hits=False, max_uses=1)
            cumulative = Fraction()
            for damage, weight in sorted(summary.damage_weights.items()):
                cumulative += weight
                if cumulative * 100 >= Fraction(str(goal.request.required_probability)):
                    limits.append((damage + 1, max(summary.damage_weights)))
                    break
        singles.append((_physical(goal), limits))

    tables: list[tuple[bool, bool, list[PairRolls], list[PairRolls], int]] = []
    for first, second in _pairs(goals).values():
        a, b = _physical(first), _physical(second)
        def table(builds: list[PokemonBuild]) -> list[PairRolls]:
            return [pair_rolls(mon, _attack(first), _attack(second), first.request.prior_damage) for mon in builds]
        hits = table(defenses if a else specials)
        other = hits if a == b else table(defenses if b else specials)
        target = ceil(Fraction(str(first.request.required_probability)) * len(hits[0].first) * len(hits[0].second) / 100)
        tables.append((a, b, hits, other, target))

    # Cache only within this nature. When both attacks hit the same defense the
    # other defense can vary without changing any of the roll pairs.
    @lru_cache(maxsize=4096)
    def hp_result(rolls: PairRolls, hp: int) -> tuple[int, int, int]:
        return rolls.evaluate(hp)

    # Rank the least investment and the highest guaranteed HP independently.
    minimum: list[tuple[int, int, int, int]] = []
    margins: list[tuple[int, float, int, int, int]] = []
    for i, d in enumerate(amounts):
        if d < d_min:
            continue
        for j, s in enumerate(amounts):
            if d + s > left:
                break
            last = min(len(hps) - 1, (left - d - s) // values[1])
            lower, loss = 1, 0
            for physical, limits in singles:
                needed, worst = limits[i if physical else j]
                lower, loss = max(lower, needed), max(loss, worst)
            first_hp = bisect_left(hps, lower)
            if first_hp > last:
                continue
            checks: list[tuple[PairRolls, int]] = []
            for a, b, hits, other, target in tables:
                rolls = hits[i if a else j]
                if a != b:
                    rolls = replace(rolls, second=other[i if b else j].second)
                checks.append((rolls, target))
            if any(rolls.heal_at for rolls, _ in checks):
                # A larger HP investment can delay a berry until after a lethal
                # second hit. Neither pruning at max HP nor bisection is valid.
                passing = []
                for k in range(first_hp, last + 1):
                    hp = hps[k]
                    worst = loss
                    for rolls, target in checks:
                        survived, _, damage = hp_result(rolls, hp)
                        if survived < target:
                            break
                        worst = max(worst, rolls.prior + damage)
                    else:
                        passing.append(k)
                        margins.append((hp - worst, bulk_score(hp, d_stats[i], s_stats[j]), amounts[k], d, s))
                if not passing:
                    continue
                first_hp = passing[0]
            else:
                hp = hps[last]
                if any(rolls.survived(hp) < target for rolls, target in checks):
                    continue
                for rolls, _ in checks:
                    loss = max(loss, rolls.prior + hp_result(rolls, hp)[2])
                margins.append((hp - loss, bulk_score(hp, d_stats[i], s_stats[j]), amounts[last], d, s))
                right = last
                while first_hp < right:
                    mid = (first_hp + right) // 2
                    if all(rolls.survived(hps[mid]) >= target for rolls, target in checks):
                        right = mid
                    else:
                        first_hp = mid + 1
            minimum.append((amounts[first_hp] + d + s, amounts[first_hp], d, s))

    # Retain alternatives in case coupled stat effects invalidate the top seed.
    allocations = [row[1:] for row in sorted(minimum)[:4]] + [row[2:] for row in sorted(margins, reverse=True)[:4]]
    return [_build(pokemon, nature, mandatory | {"hp": h, "defense": d, "special_defense": s})
            for h, d, s in dict.fromkeys(allocations)]


def _goal(index: int, row: dict[str, Any]) -> str:
    move = f" ({row['move']})" if row.get("move") else ""
    return f"goal {index}: {row['kind']} {row['opponent']}{move}"


def _explain(candidate: dict[str, Any], original: PokemonBuild, build: PokemonBuild, preferred: list[int]) -> None:
    """Say why this spread was offered and what the player gives up for it."""
    units, lost = candidate["units"], candidate["lost_indices"]
    rows = dict(enumerate(candidate["benchmarks"], 1))
    why = [_WHY[candidate["purpose"]].format(
        units=units, investment=candidate["investment"],
        spare=(66 if units == "SP" else 508) - candidate["investment"])]
    if build.nature != original.nature:
        why.append(f"Nature changes from {original.nature.value.title()} to {build.nature.value.title()}.")
    why += [f"Newly passes {_goal(i, rows[i])}." for i in candidate["gained_indices"]]
    sacrifices = [f"{delta} {_LABELS[stat]} (now {candidate['stats'][stat]})"
                  for stat, delta in candidate["stat_changes"].items() if delta < 0]
    sacrifices += [f"No longer passes {_goal(i, rows[i])}" for i in lost]
    sacrifices += [f"Still misses optional {_goal(i, rows[i])}"
                   for i in preferred if not rows[i]["passed"] and i not in lost]
    candidate.update(why=" ".join(why), sacrifices=sacrifices)


def recommend_verified_candidates(
    pokemon: PokemonBuild, benchmarks: list[ResolvedBenchmark], natures: list[Nature] | None = None
) -> dict[str, Any]:
    """Keep hard goals and passing protected benchmarks, then try optional goals in order."""
    current = verify_benchmarks(pokemon, benchmarks)
    before = {i for i, row in enumerate(current["benchmarks"], 1) if row["passed"]}
    protected = [i for i, b in enumerate(benchmarks, 1) if b.request.priority == "protect" and i in before]
    required = [i for i, b in enumerate(benchmarks, 1) if b.request.priority == "required" or i in protected]
    preferred = [i for i in range(1, len(benchmarks) + 1) if i not in required]
    active = required.copy()
    result = _search(pokemon, [benchmarks[i - 1] for i in active], natures)
    evaluations = result["candidates_evaluated"]
    result.update(current=current, protected_indices=protected, required_indices=required)
    if not result["verified"]:
        return result

    for index in preferred:
        pair_id = benchmarks[index - 1].request.pair_id
        indices = [i for i in preferred if benchmarks[i - 1].request.pair_id == pair_id] if pair_id else [index]
        if indices[0] != index:
            continue
        trial = _search(pokemon, [benchmarks[i - 1] for i in [*active, *indices]], natures)
        evaluations += trial["candidates_evaluated"]
        if trial["verified"]:
            result = trial
            active.extend(indices)

    candidates = result["candidates"]
    for candidate in candidates:
        build = candidate.pop("_build")
        final = verify_benchmarks(build, benchmarks)
        after = {i for i, row in enumerate(final["benchmarks"], 1) if row["passed"]}
        candidate.update(
            benchmarks=final["benchmarks"], all_goals_met=final["verified"],
            preferred_passed=len(after.intersection(preferred)),
            gained_indices=sorted(after - before), lost_indices=sorted(before - after),
        )
        _explain(candidate, pokemon, build, preferred)
    result.update(
        current=current, protected_indices=protected, required_indices=required,
        preferred_indices=preferred, accepted_indices=sorted(active), candidates_evaluated=evaluations,
        tradeoff_note="Verified means all required and previously passing protected goals passed. "
        "Optional goals are attempted in input order. Check all_goals_met and lost_indices. Indices start at 1. "
        "Each candidate's why and sacrifices compare it with the original build.",
    )
    return result


def _search(
    pokemon: PokemonBuild, benchmarks: list[ResolvedBenchmark], natures: list[Nature] | None
) -> dict[str, Any]:
    """Find low-investment candidates then offer verified offense/bulk variants.

    Enumerates HP and the minimum independently satisfying offensive/speed and
    defensive investments per nature. Final exact verification rejects coupled
    effects that invalidate an independently found minimum. Reports the search
    scope instead of claiming global optimality across every possible build.
    """
    champions = pokemon.format_system == "champions"
    # All four-EV grains are needed for even IVs and non-level-50 builds.
    values = list(range(33)) if champions else list(range(0, 253, 4))
    cap, budget = (32, 66) if champions else (252, 508)
    offense = "attack" if pokemon.base_stats.attack >= pokemon.base_stats.special_attack else "special_attack"
    # Infer offense from requested KO moves when they point to one attacking stat.
    attacks = {b.move.category for b in benchmarks if b.request.kind == "ko" and b.move is not None}
    if attacks == {MoveCategory.SPECIAL}:
        offense = "special_attack"
    elif attacks == {MoveCategory.PHYSICAL}:
        offense = "attack"
    chosen_natures = natures or list(dict.fromkeys([
        pokemon.nature, Nature.ADAMANT if offense == "attack" else Nature.MODEST,
        Nature.JOLLY if offense == "attack" else Nature.TIMID,
        Nature.IMPISH if offense == "attack" else Nature.BOLD,
        Nature.CAREFUL if offense == "attack" else Nature.CALM,
    ]))
    if champions and not natures and len(attacks) > 1:
        chosen_natures = list(dict.fromkeys([*chosen_natures, Nature.SERIOUS, Nature.NAIVE, Nature.HASTY,
                                            Nature.LONELY, Nature.NAUGHTY, Nature.MILD, Nature.RASH]))
    candidates: list[PokemonBuild] = []
    evaluations = 0

    def passed(candidate: PokemonBuild, subset: list[ResolvedBenchmark]) -> bool:
        nonlocal evaluations
        evaluations += 1
        return bool(verify_benchmarks(candidate, subset)["verified"])

    paired = any(b.request.pair_id for b in benchmarks)
    groups: dict[str, list[ResolvedBenchmark]] = {stat: [] for stat in STATS}
    for benchmark in benchmarks:
        if benchmark.request.kind == "outspeed":
            groups["speed"].append(benchmark)
        elif benchmark.move is not None and not (paired and benchmark.request.kind == "survive"):
            special = GEN9_SPECIAL_MOVES.get(normalize_move(benchmark.move.name), {})
            if benchmark.request.kind == "ko":
                stat = "defense" if special.get("uses_user_defense") else (
                    "attack" if benchmark.move.category == MoveCategory.PHYSICAL else "special_attack"
                )
            else:
                stat = "defense" if benchmark.move.category == MoveCategory.PHYSICAL or special.get("targets_physical_defense") else "special_defense"
            groups[stat].append(benchmark)

    free_hp = all(b.request.kind == "outspeed" for b in benchmarks)
    for nature in chosen_natures:
        mandatory = {stat: 0 for stat in STATS}
        possible = True
        for stat in ("attack", "special_attack", "speed", "defense") if paired else ("attack", "special_attack", "speed"):
            if not groups[stat]:
                continue
            for investment in values:
                trial = mandatory | {stat: investment}
                if sum(trial.values()) <= budget and passed(_build(pokemon, nature, trial), groups[stat]):
                    mandatory = trial
                    break
            else:
                possible = False
                break
        if not possible:
            continue
        if paired:
            for candidate in _pair_candidates(pokemon, nature, mandatory, benchmarks, values, budget):
                if passed(candidate, benchmarks):
                    candidates.append(candidate)
            continue
        for hp in [0] if free_hp else values:
            allocation = mandatory | {"hp": hp}
            if sum(allocation.values()) > budget:
                break
            for stat in ("defense", "special_defense"):
                if not groups[stat]:
                    continue
                for investment in values:
                    trial = allocation | {stat: investment}
                    if sum(trial.values()) > budget:
                        break
                    if passed(_build(pokemon, nature, trial), groups[stat]):
                        allocation = trial
                        break
                else:
                    possible = False
                    break
                if not passed(_build(pokemon, nature, allocation), groups[stat]):
                    possible = False
                    break
            if possible:
                candidate = _build(pokemon, nature, allocation)
                if passed(candidate, benchmarks):
                    candidates.append(candidate)
            possible = True

    if not candidates:
        return {"verified": False, "status": "no_verified_candidate", "candidates_evaluated": evaluations,
                "current": verify_benchmarks(pokemon, benchmarks),
                "reason": "No candidate passed within the evaluated natures and allocation search; this is not proof of impossibility."}
    minimum = min(candidates, key=lambda p: sum(_allocation(p).values()))

    def fill(candidate: PokemonBuild, order: tuple[str, ...]) -> PokemonBuild:
        allocation = _allocation(candidate)
        for stat in order:
            for investment in reversed(values):
                if investment < allocation[stat] or investment > cap:
                    continue
                trial = allocation | {stat: investment}
                if sum(trial.values()) <= budget:
                    build = _build(candidate, candidate.nature, trial)
                    if passed(build, benchmarks):
                        candidate, allocation = build, trial
                        break
        return candidate

    offensive = max(candidates, key=lambda p: calculate_all_stats(fill(p, (offense,)))[offense])
    bulk = None
    if paired:
        def margin_score(candidate: PokemonBuild) -> tuple[int, float, int]:
            result = verify_benchmarks(candidate, benchmarks)
            stats = result["stats"]
            margin = min(row["min_remaining_hp"] for row in result["benchmarks"] if row["kind"] == "survive")
            return margin, bulk_score(stats["hp"], stats["defense"], stats["special_defense"]), stats["hp"]
        bulk = max(candidates, key=margin_score)
    elif champions:
        # Recheck exact damage because HP thresholds and abilities can couple stats.
        for rank, (seed, split) in enumerate(ranked_bulk_splits(candidates, budget, free_hp=free_hp)):
            if rank >= 64:
                break
            trial_build = _build(seed, seed.nature, _allocation(seed) | split)
            if passed(trial_build, benchmarks):
                bulk = trial_build
                break
    if bulk is None:
        bulk = fill(minimum, ("hp", "defense", "special_defense", offense, "speed"))
    variants = [("minimum_investment", minimum),
                ("more_offense", fill(offensive, (offense, "speed", "hp", "defense", "special_defense"))),
                ("more_bulk", bulk)]
    original_stats = calculate_all_stats(pokemon)
    results: list[dict[str, Any]] = []
    for label, candidate in variants:
        verified = verify_benchmarks(candidate, benchmarks)
        if not verified["verified"]:
            continue
        results.append({"_build": candidate, "purpose": label, **verified,
                        "investment": sum(_allocation(candidate).values()), "units": "SP" if champions else "EV",
                        "stat_changes": {stat: verified["stats"][stat] - original_stats[stat] for stat in STATS}})
    scope = ("Item, ability, moves, IVs and level retained. Evaluated selected natures and "
             "independent stat minima, followed by exact final verification.")
    if paired:
        scope += (" Paired attacks resolve in input order. More bulk ranks the worst remaining HP across "
                  "accepted survival checks, then mixed bulk. Up to four low-cost and four high-margin "
                  "allocations per nature are rechecked. Coupled effects can change the best spread.")
    elif champions:
        scope += (" More bulk ranks legal upgrades by the harmonic mean of HP × Def and HP × SpD "
                  "with equal weights. Up to 64 ranked builds are verified before fallback.")
    return {"verified": True, "candidates": results, "candidates_evaluated": evaluations,
            "current_showdown_paste": pokemon_build_to_showdown(pokemon),
            "search_scope": scope,
            "tradeoff_note": "Only the supplied benchmarks are guaranteed; inspect stat_changes for lost offense, bulk or Speed."}
