"""Shared helpers for fetching Smogon spread data.

Two near-identical copies of `_get_common_spread` and `_get_common_spreads`
existed in tool files (damage_tools, item_optimization_tools, plus the lite
forks). They're consolidated here.

These are *async* and take an explicit smogon client — no module-level state.
Callers in MCP tool modules can pass their cached `smogon_client` reference
through to these helpers.
"""

from __future__ import annotations

import logging
from typing import Any, Optional

from ..calc.mega_evolution import get_mega_ability
from ..models.pokemon import StatPointSpread
from ..utils.synergies import get_synergy_ability

logger = logging.getLogger(__name__)


async def get_common_spreads(
    smogon_client: Optional[Any], pokemon_name: str, limit: int = 3
) -> list[dict]:
    """Fetch the top `limit` common spreads for a Pokemon from Smogon usage stats.

    Each spread dict includes `rank`, `nature`, `evs` (or `sps` +
    `format_system="champions"`), `usage`, `item`, `item_usage`, `ability`,
    `ability_usage`, and `meta` (the chaos `_meta`: month/format/rating). Item/ability are derived from
    the top usage of each, with item-ability synergy applied (e.g. Life Orb
    pulls Sheer Force when the Pokemon learns it).

    Returns an empty list if the smogon client is None, the Pokemon is not in
    usage data, or the request fails. Errors are logged at WARNING level so
    callers don't need to wrap this in try/except.
    """
    if smogon_client is None:
        return []
    try:
        usage = await smogon_client.get_pokemon_usage(pokemon_name)
    except Exception as e:  # noqa: BLE001
        logger.warning("Failed to fetch Smogon spreads for %s: %s", pokemon_name, e)
        return []

    if not usage or not usage.get("spreads"):
        return []

    spreads = usage["spreads"][:limit]
    items = usage.get("items", {})
    abilities = usage.get("abilities", {})
    top_item = next(iter(items), None)
    top_item_usage = items[top_item] if top_item else 0

    # Item-ability synergy (e.g., Life Orb -> Sheer Force when the Pokemon has it)
    top_ability, top_ability_usage = get_synergy_ability(top_item, abilities)
    # Usage data records a Mega's base-form ability (Mega Floette: Flower Veil);
    # in battle it has the Mega ability (Fairy Aura), so calcs must use that.
    mega_ability = get_mega_ability(pokemon_name)
    base_ability = top_ability if mega_ability else None
    top_ability = mega_ability or top_ability

    return [
        {
            "rank": i + 1,
            "nature": spread.get("nature", "Serious"),
            "evs": spread.get("evs", {}),
            "sps": spread.get("sps"),
            "format_system": spread.get("format_system", "mainline"),
            "usage": spread.get("usage", 0),
            "item": top_item,
            "item_usage": top_item_usage,
            "ability": top_ability,
            "ability_usage": top_ability_usage,
            # Mega forms only: the pre-Mega ability `ability_usage` refers to.
            "base_ability": base_ability,
            # Chaos provenance (month / format / rating / stale notice) so
            # callers can cite which dataset the spread came from.
            "meta": usage.get("_meta", {}),
        }
        for i, spread in enumerate(spreads)
    ]


async def get_common_spread(
    smogon_client: Optional[Any], pokemon_name: str
) -> Optional[dict]:
    """Fetch the single most common spread for a Pokemon. None if not found."""
    spreads = await get_common_spreads(smogon_client, pokemon_name, limit=1)
    return spreads[0] if spreads else None


def sps_from_smogon_spread(spread: Optional[dict]) -> Optional[StatPointSpread]:
    """Build a StatPointSpread from a Champions-tagged Smogon spread dict.

    Smogon spreads carry `sps` (canonical-stat-name dict) + `format_system`
    alongside `evs`. Returns None when the spread isn't a Champions spread or
    has no SP data, so callers fall back to the mainline path.
    """
    if not spread or spread.get("format_system") != "champions":
        return None
    sps = spread.get("sps")
    if not sps:
        return None
    return StatPointSpread.from_sps_dict(sps)


_STAT_KEYS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")


def custom_spread(spec: Any, *, champions: bool) -> dict:
    """Validate a caller's ``{"nature", six stats}`` spread; return it in usage-spread shape.

    Stats are Stat Points (0-32, 66 total) when ``champions`` else EVs (0-252,
    508 total); a missing stat is 0. Raises ValueError on a bad nature, an
    unknown key or an over-cap value, so nothing is silently dropped.
    """
    from ..models.pokemon import Nature
    from .build_helpers import to_allocation

    if not isinstance(spec, dict) or "nature" not in spec:
        raise ValueError("expected an object with 'nature' and any of " + ", ".join(_STAT_KEYS))
    unknown = sorted(set(spec) - {"nature", *_STAT_KEYS})
    if unknown:
        raise ValueError(f"unknown keys {unknown}; use 'nature' and " + ", ".join(_STAT_KEYS))
    nature = Nature(str(spec["nature"]).strip().lower())
    alloc = to_allocation({k: spec.get(k) or 0 for k in _STAT_KEYS}, champions=champions)
    unit, cap = ("SP", 66) if champions else ("EV", 508)
    if alloc.total > cap:
        raise ValueError(f"{unit} total ({alloc.total}) exceeds maximum of {cap}")
    return {
        "nature": nature.value,
        "sps" if champions else "evs": alloc.model_dump(),
        "format_system": "champions" if champions else "mainline",
        "source": "custom",
    }
