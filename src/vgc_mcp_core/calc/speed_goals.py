"""Strict Speed benchmarks for an exact set or a weighted ladder sample."""

from fractions import Fraction
from typing import Any

from ..models.pokemon import PokemonBuild
from ..models.preparation import ResolvedBenchmark
from .roll_math import speed_to_beat
from .stats import calculate_all_stats


def verify_speed_goal(pokemon: PokemonBuild, benchmark: ResolvedBenchmark) -> dict[str, Any]:
    spec = benchmark.request
    speed = int(calculate_all_stats(pokemon)["speed"] * Fraction(str(spec.speed_multiplier)))
    multiplier = Fraction(str(spec.opponent_speed_multiplier))
    result: dict[str, Any] = {}
    if spec.required_percentile is None:
        other = int(calculate_all_stats(benchmark.opponent)["speed"] * multiplier)
    else:
        tiers = [{"speed": int(value * multiplier), "usage": weight}
                 for value, weight in benchmark.speed_distribution if weight > 0]
        threshold = speed_to_beat(tiers, spec.required_percentile)
        if threshold is None:
            raise ValueError("No weighted Speed distribution available for this goal")
        other = threshold
        total = sum(t["usage"] for t in tiers)
        wins = sum(t["usage"] for t in tiers if t["speed"] < speed)
        ties = sum(t["usage"] for t in tiers if t["speed"] == speed)
        result.update(
            required_percentile=spec.required_percentile,
            outspeed_percent=round(100 * wins / total, 2), tie_percent=round(100 * ties / total, 2),
            opponent_showdown_paste="",
            assumption="Level 50, 31 Speed IV equivalent. Only explicit Speed multipliers apply. Ties excluded.",
        )
    result.update(speed=speed, opponent_speed=other, passed=speed > other, margin=speed - other)
    return result
