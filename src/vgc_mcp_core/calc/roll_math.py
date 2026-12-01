"""Exact roll arithmetic for the damage card's solvers.

Damage rolls are the engine's 16 equally likely values. Thresholds count
rolls survived; two-hit odds enumerate all 16 x 16 roll pairs with the
defender's recovery between the hits:

- Sitrus Berry: once, right after a hit leaves the holder at or below 1/2 max HP
  (and alive), heals floor(max HP / 4) - the Gen 9 / Champions rule, same as
  calc/outcomes.py.
- Leftovers: floor(max HP / 16) (at least 1) at the end of the turn between
  the two hits, capped at max HP.

No other chip or healing is assumed.
"""

from __future__ import annotations

from typing import Optional

# survival_threshold value -> rolls (of 16) the defender must survive
SURVIVAL_THRESHOLDS = {"100": 16, "93.75": 15, "87.5": 14, "81.25": 13}


def rolls_survived(rolls: list[int], hp: int) -> int:
    return sum(r < hp for r in rolls)


def rolls_ko(rolls: list[int], hp: int) -> int:
    return sum(r >= hp for r in rolls)


def after_first_hit(hp: int, roll: int, item: Optional[str]) -> int:
    """HP left going into the second hit (<= 0 means the first hit KOs)."""
    left = hp - roll
    if left <= 0:
        return left
    if item == "sitrus-berry" and left <= hp // 2:
        left = min(hp, left + hp // 4)
    if item == "leftovers":
        left = min(hp, left + max(1, hp // 16))
    return left


def two_hit_ko_chance(rolls: list[int], hp: int, item: Optional[str] = None) -> float:
    """Chance (%) that two hits KO, OHKOs included, over all roll pairs."""
    if not rolls or hp <= 0:
        return 0.0
    kos = 0
    for first in rolls:
        left = after_first_hit(hp, first, item)
        kos += len(rolls) if left <= 0 else sum(second >= left for second in rolls)
    return round(100 * kos / (len(rolls) ** 2), 2)


def speed_to_beat(distribution: list[dict[str, float]], pct: float) -> Optional[int]:
    """Speed stat to exceed so that ``pct``% of a usage-weighted speed spread is slower.

    ``distribution`` is SmogonStatsClient.get_speed_distribution's list of
    {"speed", "usage"}; usage is renormalized over the listed spreads.
    """
    rows = sorted((d for d in distribution if d.get("usage", 0) > 0), key=lambda d: d["speed"])
    total = sum(d["usage"] for d in rows)
    if not rows or total <= 0:
        return None
    cumulative = 0.0
    for d in rows:
        cumulative += d["usage"]
        if cumulative / total * 100 >= pct - 1e-9:
            return int(d["speed"])
    return int(rows[-1]["speed"])
