"""MCP Apps UI resources (spec 2026-01-26) for the render tools.

Each card is a static HTML5 page shipped as package data. ``bridge.js`` and
``base.css`` are inlined at load time; the only network requests are Pokemon
Showdown sprite images, allowed through the resource's CSP ``resourceDomains``. Data never goes into the HTML: it
arrives through the ``ui/notifications/tool-result`` message and the page
renders it with ``textContent``.
"""

from __future__ import annotations

from functools import lru_cache
from importlib.resources import files
from typing import Any, Callable

from mcp.server.fastmcp import FastMCP

from vgc_mcp.ui.sprites import SPRITE_ORIGIN

UI_MIME_TYPE = "text/html;profile=mcp-app"

# Hosts cache ui:// resources by URI (Claude kept serving the v1 card after v2
# shipped), so the version is part of every URI. Bump it whenever any file in
# this package that reaches the HTML changes (cards, bridge.js, base.css,
# i18n_strings.json); tests/test_mcp_apps_v3.py fails until the bump and its
# recorded hash agree.
UI_ASSET_VERSION = "v11"

# card id -> (resource title, description)
CARDS: dict[str, tuple[str, str]] = {
    "spread-lab": ("Spread Lab", "Verified optimizer alternatives and matchup matrix."),
    "damage-calc": (
        "Damage calc card",
        "Interactive damage calc: sprites, HP bar, KO badge, 16 rolls, toggles, survival/KO solvers, Speed lock, meta check, 9 languages.",
    ),
    "team-card": (
        "Team card",
        "Six team slots with items, abilities, Tera or Mega Stone, spreads, moves and legality.",
    ),
    "speed-tiers": (
        "Speed tier ladder",
        "Speed ladder with Normal, Tailwind and Trick Room views.",
    ),
}


# Resource ``_meta.ui``. FastMCP 1.28 returns resource meta on both
# resources/list and the resources/read contents item, where the spec reads the
# CSP. Sprites are the only external fetch; connectDomains stays unset.
RESOURCE_UI_META: dict[str, Any] = {
    "prefersBorder": True,
    "csp": {"resourceDomains": [SPRITE_ORIGIN]},
}


def resource_uri(card: str) -> str:
    """Versioned card URI, e.g. ``ui://vgc-mcp/damage-calc/v7.html``."""
    return f"ui://vgc-mcp/{card}/{UI_ASSET_VERSION}.html"


def tool_meta(card: str) -> dict[str, Any]:
    """Tool ``_meta`` linking a render tool to its card (plus the flat compat key)."""
    uri = resource_uri(card)
    return {"ui": {"resourceUri": uri, "visibility": ["model", "app"]}, "ui/resourceUri": uri}


def _read(name: str) -> str:
    return files(__name__).joinpath(name).read_text(encoding="utf-8")


@lru_cache(maxsize=None)
def load_card_html(card: str) -> str:
    """Full HTML document for ``card`` with the shared CSS and bridge inlined."""
    from vgc_mcp import __version__
    from vgc_mcp.ui.i18n import strings_json

    if card not in CARDS:
        raise KeyError(card)
    bridge = _read("bridge.js").replace("__VGC_VERSION__", __version__)
    return (
        _read(f"{card}.html")
        .replace("/*VGC_BASE_CSS*/", _read("base.css"))
        .replace("/*VGC_BRIDGE_JS*/", bridge)
        .replace("/*VGC_I18N*/null", strings_json())
    )


def _reader(card: str) -> Callable[[], str]:
    # FastMCP treats a function with parameters as a URI template, so bind the
    # card through a closure instead of an argument.
    def read() -> str:
        return load_card_html(card)

    return read


def register_ui_resources(mcp: FastMCP) -> None:
    """Register every card as a ``ui://`` resource on ``mcp``."""
    for card, (title, description) in CARDS.items():
        mcp.resource(
            resource_uri(card),
            name=card,
            title=title,
            description=description,
            mime_type=UI_MIME_TYPE,
            # ttlMs / cacheScope: cache hints newer clients read; older ones
            # ignore unknown _meta keys. The versioned URI still busts caches.
            meta={"ui": RESOURCE_UI_META, "ttlMs": 3_600_000, "cacheScope": "private"},
        )(_reader(card))
