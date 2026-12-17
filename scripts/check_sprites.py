"""Check that every Pokemon legal today has a Showdown sprite the cards can load.

The cards load images in the player's browser, so the server never sees a
missing one. This walks the same fallback chain as the card (``sprite_urls``:
ani GIF, gen5 PNG, dex PNG) for each species and Mega of the live Champions
regulation. Exit 1 when a name has no image at all (the card would show a type
icon); names that only miss the animated GIF are listed for information.

    python scripts/check_sprites.py            # live regulation
    python scripts/check_sprites.py --self-test
"""

from __future__ import annotations

import sys
from concurrent.futures import ThreadPoolExecutor
from typing import Callable

import httpx

from vgc_mcp.ui.sprites import sprite_urls
from vgc_mcp_core.calc.mega_evolution import MEGA_FORM_ABILITY
from vgc_mcp_core.rules.regulation_loader import RegulationConfig
from vgc_mcp_core.rules.regulation_router import _champions_code

AGENT = "vgc-mcp-sprite-check/1.0 (+https://github.com/MSS23/vgc-mcp)"


def first_available(name: str, exists: Callable[[str], bool]) -> int | None:
    """Index of the first URL in the chain that loads, or None when none does."""
    return next((i for i, url in enumerate(sprite_urls(name)) if exists(url)), None)


def live_names() -> list[str]:
    config = RegulationConfig()
    code = _champions_code(config)
    megas = [m for m in MEGA_FORM_ABILITY if config.is_pokemon_legal(m.split("-mega")[0], code)]
    return sorted({*config.get_legal_pokemon(code), *megas})


def main() -> int:
    if "--self-test" in sys.argv:
        chain = sprite_urls("garchomp")
        assert first_available("garchomp", lambda url: url == chain[1]) == 1
        assert first_available("garchomp", lambda url: False) is None
        print("self-test ok")
        return 0
    names = live_names()
    with httpx.Client(headers={"User-Agent": AGENT}, timeout=15, follow_redirects=True) as client:
        def exists(url: str) -> bool:
            return client.head(url).status_code == 200

        # Four at a time: a few hundred small requests to a static host.
        with ThreadPoolExecutor(max_workers=4) as pool:
            found = dict(zip(names, pool.map(lambda n: first_available(n, exists), names)))
    missing = [n for n, i in found.items() if i is None]
    still = [n for n, i in found.items() if i]
    print(f"{len(names)} names checked: {len(names) - len(missing) - len(still)} animated, "
          f"{len(still)} still image only, {len(missing)} with no sprite")
    if still:
        print("Still image only: " + ", ".join(still))
    if missing:
        print("NO SPRITE (card shows a type icon): " + ", ".join(missing))
    return 1 if missing else 0


if __name__ == "__main__":
    sys.exit(main())
