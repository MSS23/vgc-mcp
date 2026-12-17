"""Pokemon Showdown sprite URLs for the MCP Apps cards.

Pure functions, no network. The cards load these images from
``SPRITE_ORIGIN`` (declared in each card's CSP ``resourceDomains``) and fall
back to a type icon when an image is missing.

Each Pokemon gets a fallback chain: the animated ``ani`` GIF, then the
``gen5`` PNG, then the ``dex`` PNG. All three sets share one id convention
(checked live, Dec 2026). ``ani`` and ``dex`` lack the newer Champions Megas
(Garchomp-Mega-Z, Baxcalibur-Mega, Golisopod-Mega, ...) and some formes, while
``gen5`` has them, so the card walks the chain on image errors and ends on a
type icon. With reduced motion the card tries the PNGs before the GIF.
"""

from __future__ import annotations

import re
from typing import Optional

from vgc_mcp_core.formats.showdown import _SPACED_SPECIES, _SPECIES_EXACT_OVERRIDES

SPRITE_ORIGIN = "https://play.pokemonshowdown.com"
SPRITE_BASE = f"{SPRITE_ORIGIN}/sprites/gen5/"
SPRITE_SETS = (("ani", "gif"), ("gen5", "png"), ("dex", "png"))

# Hyphenated base species whose Showdown id joins the parts ("chi-yu" ->
# "chiyu"); anything after one of these is a forme ("mr-mime-galar").
_JOINED_BASES = (
    set(_SPACED_SPECIES)
    | set(_SPECIES_EXACT_OVERRIDES)
    | {"chi-yu", "chien-pao", "ting-lu", "wo-chien", "nidoran-f", "nidoran-m"}
)

# PokeAPI default-forme suffixes Showdown leaves off the id.
_DEFAULT_FORMES = {"incarnate", "male", "m", "single-strike", "ordinary", "altered", "normal", "average"}
_FORME_ALIASES = {"female": "f"}
# Megas Showdown files under a forme the rule below cannot derive
# (found by scripts/check_sprites.py, Dec 2026).
_ID_ALIASES = {
    "meowstic-mega": "meowstic-mmega",
    "meowstic-malemega": "meowstic-mmega",
    "meowstic-femalemega": "meowstic-fmega",
    "tatsugiri-mega": "tatsugiri-curlymega",
}


def _id(text: str) -> str:
    return re.sub(r"[^a-z0-9]", "", text)


def sprite_id(name: Optional[str]) -> Optional[str]:
    """Showdown sprite id: base id, plus ``-`` and the forme id when there is one.

    'Urshifu-Rapid-Strike' -> 'urshifu-rapidstrike', 'Flutter Mane' -> 'fluttermane',
    'indeedee-female' -> 'indeedee-f', 'Mega Garchomp' -> 'garchomp-mega'.
    """
    if not name:
        return None
    key = re.sub(r"[’'.:%]", "", name.strip().lower())
    key = re.sub(r"[^a-z0-9-]+", "-", key)
    key = re.sub(r"-+", "-", key).strip("-")
    if not key:
        return None
    if key.startswith("mega-"):  # "Mega Charizard X" -> "charizard-mega-x"
        rest = key[5:]
        tail = re.match(r"(.+)-([xyz])$", rest)
        key = f"{tail.group(1)}-mega-{tail.group(2)}" if tail else f"{rest}-mega"
    base = next(
        (j for j in sorted(_JOINED_BASES, key=len, reverse=True) if key == j or key.startswith(j + "-")),
        None,
    )
    if base is None:
        base, _, forme = key.partition("-")
    else:
        forme = key[len(base) + 1:]
    forme = re.sub(r"-mask$", "", forme)  # "ogerpon-wellspring-mask"
    forme = _FORME_ALIASES.get(forme, forme)
    if forme in _DEFAULT_FORMES:
        forme = ""
    base_id, forme_id = _id(base), _id(forme)
    if not base_id:
        return None
    sid = f"{base_id}-{forme_id}" if forme_id else base_id
    return _ID_ALIASES.get(sid, sid)


def sprite_urls(name: Optional[str]) -> list[str]:
    """Fallback chain for ``name``: ani GIF, gen5 PNG, dex PNG (empty if unresolvable)."""
    sid = sprite_id(name)
    return [f"{SPRITE_ORIGIN}/sprites/{d}/{sid}.{ext}" for d, ext in SPRITE_SETS] if sid else []


def sprite_url(name: Optional[str]) -> Optional[str]:
    """First URL of the chain (the animated GIF), or None when it cannot be resolved."""
    urls = sprite_urls(name)
    return urls[0] if urls else None
