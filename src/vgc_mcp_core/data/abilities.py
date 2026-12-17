"""Offline species -> abilities, baked by scripts/build_species_abilities.py.

The damage card's Ability dropdown reads this first, so it is never empty
when PokeAPI or Smogon is slow or down.
"""

from __future__ import annotations

import json
from functools import lru_cache
from importlib.resources import files

from ..api.pokeapi import POKEAPI_FORM_ALIASES
from ..utils.normalize import reorder_mega_prefix


@lru_cache(maxsize=1)
def _table() -> dict[str, list[str]]:
    raw = json.loads(files("vgc_mcp_core.data").joinpath("species_abilities.json").read_text(encoding="utf-8"))
    return raw["pokemon"]  # type: ignore[no-any-return]


def species_names() -> tuple[str, ...]:
    """Known species and forms from the bundled offline index."""
    return tuple(_table())


def species_abilities(name: str) -> list[str]:
    """PokeAPI ability ids for ``name`` (slot order: 1, 2, hidden); [] if unknown.

    Accepts display or PokeAPI names ("Urshifu-Rapid-Strike", "Mega Garchomp").
    An unknown form falls back to its base species ("ogerpon-hearthflame" ->
    "ogerpon"), so a listed species always resolves.
    """
    key = name.strip().lower().replace(" ", "-").replace("'", "").replace("’", "").replace(".", "")
    if key.startswith("mega-"):
        key = reorder_mega_prefix(key)
    key = POKEAPI_FORM_ALIASES.get(key, key)
    table = _table()
    while key:
        if key in table:
            return list(table[key])
        if "-" not in key:
            break
        key = key.rsplit("-", 1)[0]
    return []
