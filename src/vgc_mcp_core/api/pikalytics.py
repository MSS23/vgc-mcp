"""Pikalytics in-game ladder spreads (documented AI endpoint only).

Pikalytics documents ``/ai/pokedex/{format}/{species}`` as an API for AI
agents (https://www.pikalytics.com/llms.txt); robots.txt allows it. Their
guidelines: attribute ("According to Pikalytics"), name the format, note
freshness and link the standard page. Only that endpoint is read, and only
two facts from it: the ``Top on ladder`` line and ``Data Updated``.

The page reports the top nature and the top spread as separate shares, so a
spread built from them is labelled as an unobserved pairing.

Never raises into tools: a 404, timeout, parse miss or illegal spread gives
None. Results are cached in memory per (format, species): 6 h for a hit,
1 h for a miss, with one request in flight per key.
"""

from __future__ import annotations

import asyncio
import re
import time
from typing import Any, Callable, Optional
from urllib.parse import quote

import httpx

from ..config import logger

BASE_URL = "https://www.pikalytics.com"
USER_AGENT = "vgc-mcp (+https://github.com/MSS23/vgc-mcp)"
TIMEOUT_S = 5.0
TTL_HIT_S = 6 * 3600
TTL_MISS_S = 3600
MAX_CACHE_ENTRIES = 512
ATTRIBUTION = "According to Pikalytics"

_STATS = {"hp": "hp", "atk": "attack", "def": "defense", "spa": "special_attack", "spd": "special_defense", "spe": "speed"}
_ORDER = ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]


def _label(label: str, sep: str) -> str:
    """``label`` then ``sep``, plain or in one matched markdown wrapper.

    The live page bolds its labels ("**Top on ladder**:"); the colon may also
    sit inside ("**Top on ladder:**"). Mixed wrappers ("*_x**") never match.
    """
    alts = [label + sep]
    for w in (r"\*\*", "__", r"\*", "_"):
        alts.append(f"{w}{label}{w}{sep}")
        if sep.endswith(":"):
            alts.append(f"{w}{label}:{w}")
    return r"(?<![*_])(?:" + "|".join(alts) + ")"


_TOP_LINE = re.compile(
    _label("Top on ladder", r"\s*:") + r"\s*(?P<nature>[A-Za-z]+) nature \((?P<nature_pct>[\d.]+)%\),\s*"
    r"(?P<spread>[^()]+?)\s+(?P<unit>SP|EV) spread \((?P<spread_pct>[\d.]+)%\)"
    r"(?:,\s*from (?P<origin>.+?) captured (?P<captured>\d{4}-\d{2}-\d{2}))?",
    re.IGNORECASE,
)
# Table row ("| **Data Updated** | 2026-12-11 |") or plain ("Data Updated: 2026-12-11").
_UPDATED = re.compile(
    r"(?:" + _label("Data Updated", r"\s*\|") + "|" + _label("Data Updated", r"\s*:") + r")\s*(\d{4}-\d{2}-\d{2})",
    re.IGNORECASE,
)
_ALLOC = re.compile(r"(\d+)\s+(HP|Atk|Def|SpA|SpD|Spe)\b", re.IGNORECASE)


def ai_url(fmt: str, species: str, base_url: str = BASE_URL) -> str:
    return f"{base_url.rstrip('/')}/ai/pokedex/{fmt}/{quote(species)}"


def page_url(fmt: str, species: str, base_url: str = BASE_URL) -> str:
    return f"{base_url.rstrip('/')}/pokedex/{fmt}/{quote(species)}"


def _parse_alloc(text: str, per_stat: int, total: int) -> Optional[dict[str, int]]:
    alloc = dict.fromkeys(_ORDER, 0)
    pairs = _ALLOC.findall(text)
    if not pairs:
        return None
    seen: set[str] = set()
    for value, stat in pairs:
        name = _STATS[stat.lower()]
        if name in seen:  # "4 HP / 8 HP" is malformed, not a spread
            return None
        seen.add(name)
        alloc[name] = int(value)
    values = list(alloc.values())
    if any(v > per_stat for v in values) or sum(values) > total:
        return None
    return alloc


def parse_ai_page(text: str) -> Optional[dict[str, Any]]:
    """The ``Top on ladder`` facts of an /ai/pokedex page, or None.

    Drops a spread outside 32/stat, 66 total (SP) or 252/508 (EV).
    """
    m = _TOP_LINE.search(text or "")
    if not m:
        return None
    champions = m["unit"].upper() == "SP"
    alloc = _parse_alloc(m["spread"], 32, 66) if champions else _parse_alloc(m["spread"], 252, 508)
    if alloc is None:
        return None
    updated = _UPDATED.search(text)
    nature = m["nature"].capitalize()
    return {
        "nature": nature,
        "nature_share": float(m["nature_pct"]),
        "alloc": alloc,
        "spread_share": float(m["spread_pct"]),
        "format_system": "champions" if champions else "mainline",
        "spread_string": f"{nature}:" + "/".join(str(alloc[s]) for s in _ORDER),
        "captured": m["captured"],
        "origin": (m["origin"] or "").strip() or None,
        "data_updated": updated.group(1) if updated else None,
    }


class PikalyticsClient:
    """Cached reader for Pikalytics /ai/pokedex pages."""

    def __init__(
        self,
        base_url: str = BASE_URL,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._clock = clock
        self._cache: dict[tuple[str, str], tuple[float, Optional[dict[str, Any]]]] = {}
        # One lock per key while a fetch for it is pending; dropped when its last user leaves.
        self._locks: dict[tuple[str, str], asyncio.Lock] = {}
        self._lock_users: dict[tuple[str, str], int] = {}
        self.requests_made = 0

    def _cached(self, key: tuple[str, str]) -> tuple[bool, Optional[dict[str, Any]]]:
        hit = self._cache.get(key)
        if hit is None:
            return False, None
        stamp, value = hit
        ttl = TTL_HIT_S if value is not None else TTL_MISS_S
        return (True, value) if self._clock() - stamp < ttl else (False, None)

    async def top_spread(self, fmt: str, species: str) -> Optional[dict[str, Any]]:
        """Parsed top-on-ladder facts plus ``url``/``page_url``, or None."""
        key = (fmt.lower(), species.lower())
        found, value = self._cached(key)
        if found:
            return value
        lock = self._locks.setdefault(key, asyncio.Lock())
        self._lock_users[key] = self._lock_users.get(key, 0) + 1
        try:
            async with lock:
                found, value = self._cached(key)
                if found:
                    return value
                value = await self._fetch(fmt, species)
                if len(self._cache) >= MAX_CACHE_ENTRIES:
                    self._cache.pop(next(iter(self._cache)))
                self._cache[key] = (self._clock(), value)
                return value
        finally:
            self._lock_users[key] -= 1
            if not self._lock_users[key]:
                del self._lock_users[key], self._locks[key]

    async def _fetch(self, fmt: str, species: str) -> Optional[dict[str, Any]]:
        url = ai_url(fmt, species, self.base_url)
        try:
            async with httpx.AsyncClient(
                timeout=httpx.Timeout(TIMEOUT_S),
                headers={"User-Agent": USER_AGENT},
                transport=self._transport,
                follow_redirects=True,
            ) as client:
                self.requests_made += 1
                response = await client.get(url)
            if response.status_code != 200:
                return None
            parsed = parse_ai_page(response.text)
        except Exception as e:  # noqa: BLE001 - network/parse: no spread, never an error
            logger.info("Pikalytics fetch failed for %s/%s: %s", fmt, species, e)
            return None
        if parsed is None:
            return None
        return {**parsed, "species": species, "format": fmt, "url": url, "page_url": page_url(fmt, species, self.base_url)}


_default_client: Optional[PikalyticsClient] = None


def get_pikalytics_client() -> PikalyticsClient:
    """Process-wide client, so the cache is shared."""
    global _default_client
    if _default_client is None:
        _default_client = PikalyticsClient()
    return _default_client


def set_pikalytics_client(client: Optional[PikalyticsClient]) -> None:
    """Swap the process-wide client (tests)."""
    global _default_client
    _default_client = client
