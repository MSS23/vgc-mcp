"""Smogon usage stats client with caching and retry logic."""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from datetime import datetime
from types import TracebackType
from typing import Any, Optional
from weakref import WeakKeyDictionary

import httpx

from ..config import logger, settings
from ..data_source import mismatch_warning, smogon_source, source_line
from ..rules.format_detect import inferred_regulation
from ..rules.regulation_loader import RegulationConfig, get_regulation_config
from ..utils.normalize import reorder_mega_prefix
from .cache import APICache

# Map form names to Smogon's naming convention
# Smogon uses the base form name for certain Pokemon
FORM_ALIASES = {
    # Forces of Nature - base form is Incarnate
    "landorus-incarnate": "landorus",
    "tornadus-incarnate": "tornadus",
    "thundurus-incarnate": "thundurus",
    "enamorus-incarnate": "enamorus",
    # Urshifu - base form is Single Strike
    "urshifu-single-strike": "urshifu",
    # Ogerpon - base form is Teal Mask
    "ogerpon-teal-mask": "ogerpon",
    "ogerpon-teal": "ogerpon",
    # Indeedee - base form is Male
    "indeedee-m": "indeedee",
    "indeedee-male": "indeedee",
    # Basculegion - base form is Male
    "basculegion-m": "basculegion",
    "basculegion-male": "basculegion",
    # Ursaluna - base form is regular (not Bloodmoon)
    "ursaluna-normal": "ursaluna",
}


class SmogonStatsError(Exception):
    """Error fetching Smogon stats."""

    pass


@dataclass
class _SmogonSessionState:
    """Mutable Smogon metadata isolated to one MCP regulation session."""

    current_format: Optional[str] = None
    current_month: Optional[str] = None
    first_month: Optional[str] = None
    data_upgraded: bool = False
    upgrade_notice: Optional[str] = None


class SmogonStatsClient:
    """Client for Smogon usage stats (chaos JSON format)."""

    def __init__(
        self, cache: Optional[APICache] = None, regulation_config: Optional[RegulationConfig] = None
    ):
        """Initialize client with optional cache and regulation config."""
        self.cache = cache or APICache()
        self._regulation_config = regulation_config
        self._client: Optional[httpx.AsyncClient] = None
        self._state_lock = threading.Lock()
        self._session_states: WeakKeyDictionary[RegulationConfig, _SmogonSessionState] = (
            WeakKeyDictionary()
        )

    @property
    def regulation_config(self) -> RegulationConfig:
        """Get the caller's session config unless one was explicitly injected."""
        return self._regulation_config or get_regulation_config()

    def _session_state(self) -> _SmogonSessionState:
        config = self.regulation_config
        with self._state_lock:
            state = self._session_states.get(config)
            if state is None:
                state = _SmogonSessionState()
                self._session_states[config] = state
            return state

    @contextmanager
    def preserved_session_state(self) -> Iterator[None]:
        """Run side lookups (e.g. another reg's file) without changing this
        session's current format/month or data-freshness notices."""
        state = self._session_state()
        saved = replace(state)
        try:
            yield
        finally:
            state.__dict__.update(vars(saved))

    def requested_regulation(self) -> str:
        """Regulation the caller is playing: the session's, else the one this
        call inferred from the Pokemon involved, else the live default."""
        cfg = self.regulation_config
        regulation = cfg.current_regulation
        if cfg.session_regulation is None:
            regulation = inferred_regulation() or regulation
        return str(regulation)

    def regulation_for_format(self, fmt: Optional[str]) -> Optional[str]:
        """Regulation code whose Smogon formats include ``fmt``."""
        cfg = self.regulation_config
        return next((c for c in cfg.list_regulation_codes() if fmt in cfg.get_smogon_formats(c)), None)

    def formats_for_regulation(self, regulation: str, exact_only: bool = False) -> list[str]:
        """Smogon formats to try for ``regulation``.

        Champions regs append the older Champions regs' formats (newest first)
        unless ``exact_only``; the response then says the regulation differs.
        """
        cfg = self.regulation_config
        formats = cfg.get_smogon_formats(regulation)
        if exact_only:
            return formats
        if cfg.get_format_system(regulation) == "champions":
            # A Champions calc never falls back to mainline usage (EVs). On a
            # new reg's first month its own file does not exist yet, so walk
            # the older Champions regs, newest first.
            older = self._formats_for_system("champions", started_by=regulation)
            return formats + [f for f in older if f not in formats]
        return formats or cfg.get_all_smogon_formats()

    @property
    def ACTIVE_VGC_FORMATS(self) -> list[str]:  # noqa: N802
        """Smogon formats for the calling session's active regulation.

        When the session has no regulation of its own and this tool call
        inferred one from the Pokemon involved, use that regulation's formats,
        so usage data matches the format the calc is running in.
        """
        return self.formats_for_regulation(self.requested_regulation())

    def _formats_for_system(self, system: str, started_by: Optional[str] = None) -> list[str]:
        """Smogon formats of every regulation in `system`, newest start first.

        With `started_by`, only regulations that started no later than it.
        """
        cfg = self.regulation_config

        def start(code: str) -> str:
            return str((cfg.get_regulation(code) or {}).get("start_date") or "")

        codes = [c for c in cfg.list_regulation_codes() if cfg.get_format_system(c) == system]
        if started_by:
            codes = [c for c in codes if start(c) <= start(started_by)]
        codes.sort(key=start, reverse=True)
        return list(dict.fromkeys(f for c in codes for f in cfg.get_smogon_formats(c)))

    @property
    def VGC_FORMATS(self) -> list[str]:  # noqa: N802 — legacy constant-style API, callers depend on the name
        """List formats with the active regulation first, then fallbacks."""
        active = self.ACTIVE_VGC_FORMATS
        if active and all(self._is_champions_format(f) for f in active):
            return active  # Champions sessions never list mainline formats
        return active + [
            fmt for fmt in self.regulation_config.get_all_smogon_formats() if fmt not in active
        ]

    @property
    def RATING_CUTOFFS(self) -> list[int]:  # noqa: N802 — legacy constant-style API, callers depend on the name
        """Get available Smogon rating cutoffs.

        Returns:
            List of available ratings: [0, 1500, 1630, 1760]
            - 0: Unweighted ladder data
            - 1500: Average ladder weighting
            - 1630: Standard competitive weighting (default)
            - 1760: Elite-player weighting
        """
        return settings.SMOGON_RATING_CUTOFFS

    @property
    def current_regulation_from_data(self) -> Optional[str]:
        """Extract regulation letter from the current format string.

        e.g., 'gen9vgc2026regi' -> 'I', Champions Reg MB -> 'MB'

        Returns:
            Single uppercase letter (e.g., 'F', 'G', 'H') or None if not detected
        """
        current_format = self._session_state().current_format
        if not current_format:
            return None
        import re

        match = re.search(r"reg([a-z]{1,2})(?:bo3)?$", current_format.lower())
        if match:
            return match.group(1).upper()
        return None

    async def _get_client(self) -> httpx.AsyncClient:
        """Get or create HTTP client with connection pooling."""
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                timeout=httpx.Timeout(settings.API_TIMEOUT_SECONDS),
                headers={"User-Agent": "VGC-MCP-Server/0.1.0"},
                follow_redirects=True,
                limits=httpx.Limits(max_keepalive_connections=5, max_connections=10),
            )
        return self._client

    def _get_recent_months(self, count: int = 4) -> list[str]:
        """Get list of recent months in YYYY-MM format.

        Smogon stats are typically released ~2 weeks after month end.
        So on Jan 1, December stats likely aren't available yet.
        We try current month -1, -2, -3, etc. to find latest available.
        """
        # Decrement whole calendar months. Using timedelta(days=30*i) drifts
        # near month boundaries (from the 31st it can repeat or skip a month),
        # so step year/month explicitly instead.
        now = datetime.now()
        year, month = now.year, now.month
        months = []
        for _ in range(1, count + 1):
            month -= 1
            if month == 0:
                month = 12
                year -= 1
            months.append(f"{year:04d}-{month:02d}")
        return months

    async def _try_fetch_stats(self, month: str, format_name: str, rating: int) -> Optional[dict[str, Any]]:
        """Try to fetch stats for a specific month/format/rating combination."""
        cache_key = f"{month}/{format_name}/{rating}"
        cached: Optional[dict[str, Any]] = self.cache.get("smogon", cache_key)
        if cached is not None:
            return cached
        # Month/format/rating combos that 404'd recently (unpublished month,
        # retired format) are skipped; otherwise every lookup re-walks them.
        if self.cache.get("smogon_missing", cache_key) is True:
            return None

        client = await self._get_client()
        url = f"{settings.SMOGON_STATS_BASE_URL}/{month}/chaos/{format_name}-{rating}.json"

        try:
            response = await client.get(url)
            if response.status_code == 200:
                try:
                    data = response.json()
                except ValueError:
                    logger.warning(f"Invalid Smogon JSON for {url}")
                    return None
                if not isinstance(data, dict) or not isinstance(data.get("data"), dict):
                    logger.warning(f"Invalid Smogon chaos payload for {url}")
                    return None
                self.cache.set("smogon", cache_key, value=data)
                logger.debug(f"Fetched Smogon stats: {month}/{format_name}/{rating}")
                return data
            elif response.status_code == 404:
                logger.debug(f"Smogon stats not found: {month}/{format_name}/{rating}")
                # Champions files appear once a month; remember a miss longer.
                expire = 21600 if self._is_champions_format(format_name) else 3600
                self.cache.set("smogon_missing", cache_key, value=True, expire=expire)
        except httpx.RequestError as e:
            logger.warning(f"Smogon request error for {url}: {e}")

        return None

    @staticmethod
    def _is_champions_format(fmt: str) -> bool:
        """True if this Smogon format string is for Pokemon Champions."""
        return "champions" in (fmt or "").lower()

    def _ratings_to_try(
        self,
        rating: Optional[int],
        formats: list[str],
    ) -> list[int]:
        """Resolve which rating cutoffs to try.

        When the caller omits ``rating``, we look up each format's regulation
        and prepend its configured `default_smogon_rating`. Current VGC formats
        declare 1630, Smogon's standard competitive weighting.

        Always falls back to 1500 then 0 so we still find data if a regulation
        somehow lacks a default and the user didn't pass an explicit cutoff.
        """
        if rating is not None:
            return [rating]

        ratings: list[int] = []
        seen: set[int] = set()
        cfg = self.regulation_config
        # Walk every reg whose Smogon format string we're about to try and
        # collect its declared default rating.
        for fmt in formats:
            for reg_code in cfg.list_regulation_codes():
                if fmt in cfg.get_smogon_formats(reg_code):
                    default = cfg.get_default_smogon_rating(reg_code)
                    if default not in seen:
                        ratings.append(default)
                        seen.add(default)
                    break
        # Fallback chain: average ladder, then the unweighted baseline.
        for fallback in (1500, 0):
            if fallback not in seen:
                ratings.append(fallback)
                seen.add(fallback)
        return ratings

    async def get_usage_stats(
        self,
        format_name: Optional[str] = None,
        rating: Optional[int] = None,
        month: Optional[str] = None,
        *,
        regulation: Optional[str] = None,
        exact_only: bool = False,
    ) -> dict[str, Any]:
        """
        Fetch chaos.json usage stats with auto-detection.

        Args:
            format_name: e.g., "gen9vgc2025regg". If None, auto-detect latest.
            rating: Rating cutoff; omit for 1630 competitive weighting.
                Explicit 0 requests unweighted data.
            month: Format "YYYY-MM", defaults to latest available
            regulation: Regulation to fetch for (default: the session's).
            exact_only: Only that regulation's own files; never an older reg's.

        Returns:
            Usage stats data with metadata about source. ``_meta`` always says
            which regulation the file belongs to (``regulation_used``), which
            one was asked for (``requested_regulation``) and whether they
            differ (``regulation_mismatch``), plus ``data_source`` and
            ``source_line``.
        """
        if format_name:
            formats = [format_name]
            requested = regulation or self.regulation_for_format(format_name)
        else:
            requested = regulation or self.requested_regulation()
            formats = self.formats_for_regulation(requested, exact_only=exact_only)
        ratings = self._ratings_to_try(rating, formats)
        champions_only = all(self._is_champions_format(f) for f in formats)
        # Champions walks several regs' formats, so keep the walk short:
        # 2 months x 2 ratings per format (a missing file is cached for 6 h).
        months = [month] if month else self._get_recent_months(2 if champions_only else 12)
        if champions_only and rating is None:
            ratings = ratings[:2]

        # Try combinations until we find one that works
        for m in months:
            for fmt in formats:
                for r in ratings:
                    data = await self._try_fetch_stats(m, fmt, r)
                    if data:
                        resolved_rating = r
                        break
                else:
                    continue
                if data:
                    state = self._session_state()
                    state.current_format = fmt
                    state.current_month = m
                    self._check_for_data_upgrade(m)  # Track data freshness

                    # Cache entries are shared across MCP sessions. Copy the
                    # top-level payload before attaching request-specific
                    # metadata so one caller cannot overwrite another
                    # session's requested cutoff or source information.
                    data = dict(data)

                    # Format month for display (e.g., "2025-12" -> "December 2025")
                    try:
                        month_display = datetime.strptime(m, "%Y-%m").strftime("%B %Y")
                    except ValueError:
                        month_display = m

                    data["_meta"] = {
                        "format": fmt,
                        "month": m,
                        "month_display": f"{month_display} Usage Stats",
                        "rating": resolved_rating,
                        "requested_rating": rating,
                        "source_url": (
                            f"{settings.SMOGON_STATS_BASE_URL}/{m}/chaos/"
                            f"{fmt}-{resolved_rating}.json"
                        ),
                    }

                    used = self.regulation_for_format(fmt)
                    source = smogon_source(
                        regulation=used,
                        requested_regulation=requested,
                        format_name=fmt,
                        month=m,
                        rating=resolved_rating,
                    )
                    data["_meta"].update(
                        regulation_used=used,
                        requested_regulation=requested,
                        regulation_mismatch=source["regulation_mismatch"],
                        data_source=source,
                        source_line=source_line(source),
                    )
                    if source["regulation_mismatch"]:
                        data["_meta"]["warning"] = mismatch_warning(requested, used)

                    # Add notice if data source upgraded mid-session
                    notice = self.check_data_freshness()
                    if notice:
                        data["_meta"]["notice"] = notice

                    return data

        raise SmogonStatsError(
            f"Could not find usage stats. Tried formats: {formats[:3]}, months: {months}"
        )

    async def get_pokemon_usage(
        self,
        pokemon_name: str,
        format_name: Optional[str] = None,
        rating: Optional[int] = None,
        month: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get usage stats for a specific Pokemon."""
        stats = await self.get_usage_stats(format_name, rating, month)

        # Reorder a leading "Mega X" into Smogon's "X-Mega" key order before
        # applying form aliases / stripping hyphens. Without this, "Mega
        # Manectric" never matches the dataset key "Manectric-Mega".
        name_lower = reorder_mega_prefix(pokemon_name)
        pokemon_name = FORM_ALIASES.get(name_lower, name_lower)

        # Normalize name for matching
        name_normalized = pokemon_name.lower().replace(" ", "").replace("-", "")

        data = stats.get("data", {})
        for mon_name, mon_data in data.items():
            if mon_name.lower().replace(" ", "").replace("-", "") == name_normalized:
                # Process raw data into percentages
                usage_raw = mon_data.get("usage", 0)

                # Process items
                items = mon_data.get("Items", {})
                item_total = sum(items.values()) or 1
                items_pct = {
                    k: round(v / item_total * 100, 1)
                    for k, v in sorted(items.items(), key=lambda x: -x[1])
                    if v / item_total > 0.01
                }

                # Chaos stores weighted Pokemon occurrences, not percentages.
                # Each Pokemon contributes one ability/item/spread, up to four
                # moves and up to five teammates. Normalize all inclusion rates
                # by Pokemon weight (never by the number of move/team slots).
                pokemon_weight = (
                    sum(mon_data.get("Abilities", {}).values())
                    or sum(items.values())
                    or sum(mon_data.get("Spreads", {}).values())
                    or 1
                )

                # Process moves
                moves = mon_data.get("Moves", {})
                moves_pct = {
                    k: round(v / pokemon_weight * 100, 1)
                    for k, v in sorted(moves.items(), key=lambda x: -x[1])
                    if v / pokemon_weight > 0.01 and k.lower() not in ("", "nothing")
                }

                # Process abilities
                abilities = mon_data.get("Abilities", {})
                ability_total = sum(abilities.values()) or 1
                abilities_pct = {
                    k: round(v / ability_total * 100, 1)
                    for k, v in sorted(abilities.items(), key=lambda x: -x[1])
                    if v / ability_total > 0.01
                }

                # Process spreads
                spreads = mon_data.get("Spreads", {})
                spread_total = sum(spreads.values()) or 1
                spreads_processed = []
                is_champions = self._is_champions_format(stats.get("_meta", {}).get("format", ""))
                for spread_str, weight in sorted(spreads.items(), key=lambda x: -x[1]):
                    pct = weight / spread_total
                    if pct < 0.01:
                        continue
                    parsed = self._parse_spread(spread_str, champions=is_champions)
                    parsed["usage"] = round(pct * 100, 1)
                    spreads_processed.append(parsed)

                # Process teammates
                teammates = mon_data.get("Teammates", {})
                teammates_pct = {
                    k: round(v / pokemon_weight * 100, 1)
                    for k, v in sorted(teammates.items(), key=lambda x: -x[1])[:15]
                    if v / pokemon_weight > 0.01
                }

                # Process Tera types
                tera_types = mon_data.get("Tera Types", {})
                tera_total = sum(tera_types.values()) or 1
                tera_pct = {
                    k: round(v / tera_total * 100, 1)
                    for k, v in sorted(tera_types.items(), key=lambda x: -x[1])
                    if v / tera_total > 0.01
                }

                return {
                    "name": mon_name,
                    "usage_percent": round(usage_raw * 100, 2),
                    "abilities": abilities_pct,
                    "items": items_pct,
                    "moves": moves_pct,
                    "spreads": spreads_processed[:10],
                    "teammates": teammates_pct,
                    "tera_types": tera_pct,
                    "_meta": stats.get("_meta", {}),
                }

        return None

    def _parse_spread(self, spread_str: str, champions: bool = False) -> dict[str, Any]:
        """Parse spread string like 'Modest:252/0/4/252/0/0' into structured data.

        For Champions formats (`champions=True`), the same `Nature:N/N/N/N/N/N`
        syntax holds but values are 0-32 stat points. The result includes a
        `sps` dict and a `format_system` tag instead of `evs`, so downstream
        consumers can dispatch on the right stat formula.
        """
        try:
            nature, allocs = spread_str.split(":")
            hp, atk, def_, spa, spd, spe = map(int, allocs.split("/"))
            stat_dict = {
                "hp": hp,
                "attack": atk,
                "defense": def_,
                "special_attack": spa,
                "special_defense": spd,
                "speed": spe,
            }
            if champions:
                return {
                    "nature": nature,
                    "sps": stat_dict,
                    "format_system": "champions",
                    "spread_string": spread_str,
                }
            return {
                "nature": nature,
                "evs": stat_dict,
                "format_system": "mainline",
                "spread_string": spread_str,
            }
        except Exception:
            return {"raw": spread_str}

    async def get_common_sets(
        self,
        pokemon_name: str,
        format_name: Optional[str] = None,
        rating: Optional[int] = None,
        limit: int = 5,
        month: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get the most common competitive sets for a Pokemon."""
        usage = await self.get_pokemon_usage(pokemon_name, format_name, rating, month)
        if not usage:
            return None

        # Get top items
        top_items = list(usage["items"].items())[:3]
        # Get top abilities
        top_abilities = list(usage["abilities"].items())[:2]
        # Get top moves
        top_moves = list(usage["moves"].items())[:8]
        # Get top spreads
        top_spreads = usage["spreads"][:limit]
        # Get top tera types
        top_tera = list(usage["tera_types"].items())[:3]

        return {
            "pokemon": usage["name"],
            "usage_percent": usage["usage_percent"],
            "top_items": [{"name": k, "usage": v} for k, v in top_items],
            "top_abilities": [{"name": k, "usage": v} for k, v in top_abilities],
            "top_moves": [{"name": k, "usage": v} for k, v in top_moves],
            "top_spreads": top_spreads,
            "top_tera_types": [{"type": k, "usage": v} for k, v in top_tera],
            "set_methodology": (
                "Independent usage rankings from Smogon chaos stats. Items, abilities, "
                "moves and spreads are marginal frequencies, not observed complete sets."
            ),
            "_meta": usage.get("_meta", {}),
        }

    async def suggest_teammates(
        self,
        pokemon_name: str,
        format_name: Optional[str] = None,
        rating: Optional[int] = None,
        limit: int = 10,
        month: Optional[str] = None,
    ) -> Optional[dict[str, Any]]:
        """Get suggested teammates based on usage data."""
        usage = await self.get_pokemon_usage(pokemon_name, format_name, rating, month)
        if not usage:
            return None

        teammates = list(usage["teammates"].items())[:limit]

        return {
            "pokemon": usage["name"],
            "suggested_teammates": [{"name": name, "usage_with": rate} for name, rate in teammates],
            "_meta": usage.get("_meta", {}),
        }

    @property
    def current_format(self) -> Optional[str]:
        """Get the last successfully used format."""
        return self._session_state().current_format

    @property
    def current_month(self) -> Optional[str]:
        """Get the last successfully used month."""
        return self._session_state().current_month

    def check_data_freshness(self) -> Optional[str]:
        """Check if newer data became available since session started.

        Returns:
            Notice message if newer data was found, None otherwise.
            Notice is cleared after being read (shown once per upgrade).
        """
        state = self._session_state()
        if state.data_upgraded and state.upgrade_notice:
            notice = state.upgrade_notice
            state.upgrade_notice = None  # Clear after reading (show once)
            return notice
        return None

    def _check_for_data_upgrade(self, new_month: str) -> None:
        """Check if we've upgraded to a newer month mid-session.

        Called each time stats are fetched. If the month is newer than
        the first month used in this session, sets a notification.
        """
        state = self._session_state()
        if state.first_month is None:
            state.first_month = new_month
        elif new_month > state.first_month and not state.data_upgraded:
            state.data_upgraded = True
            # Format: "2024-12" -> "December 2024"
            try:
                month_name = datetime.strptime(new_month, "%Y-%m").strftime("%B %Y")
                prev_name = datetime.strptime(state.first_month, "%Y-%m").strftime("%B %Y")
                state.upgrade_notice = (
                    f"New data available! Now using {month_name} Smogon stats "
                    f"(previously {prev_name}). Spreads and usage rates are updated."
                )
            except ValueError:
                # Fallback if date parsing fails
                state.upgrade_notice = (
                    f"New data available! Now using {new_month} stats "
                    f"(previously {state.first_month})."
                )

    async def compare_pokemon_usage(
        self,
        pokemon_name: str,
        format_name: Optional[str] = None,
        rating: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """
        Compare a Pokemon's usage between current and previous month.

        Useful for identifying meta shifts - shows changes in:
        - Overall usage percentage
        - Popular spreads (speed tiers shifting)
        - Item preferences
        - Move preferences
        - Tera type preferences

        Args:
            pokemon_name: The Pokemon to analyze
            format_name: Specific format (auto-detects if None)
            rating: Rating cutoff; omit for 1630 competitive weighting.

        Returns:
            Comparison data showing current vs previous month
        """
        # Resolve the actual latest dataset first. During publication delays,
        # the previous calendar month may be unavailable; comparing against a
        # guessed month could otherwise compare the same dataset to itself.
        try:
            current_stats = await self.get_pokemon_usage(pokemon_name, format_name, rating)
        except SmogonStatsError:
            return None
        if not current_stats:
            return None

        meta = current_stats["_meta"]
        current_month = meta["month"]
        year, month_number = map(int, current_month.split("-"))
        if month_number == 1:
            year, month_number = year - 1, 12
        else:
            month_number -= 1
        previous_month = f"{year:04d}-{month_number:02d}"

        # Compare like-for-like: the same ladder and resolved rating, with an
        # explicit month. Reuse normal parsing so form aliases and SPs work too.
        previous_stats = None
        state = self._session_state()
        try:
            previous_stats = await self.get_pokemon_usage(
                pokemon_name, meta["format"], meta["rating"], previous_month
            )
            if previous_stats:
                previous_stats = dict(previous_stats)
                previous_stats["month"] = previous_month
                previous_stats["format"] = meta["format"]
        except SmogonStatsError:
            pass
        finally:
            # Historical comparisons must not change the session's active source.
            state.current_format = meta["format"]
            state.current_month = current_month

        # Build comparison
        comparison = {
            "pokemon": pokemon_name,
            "current_month": current_month,
            "previous_month": previous_month,
            "current": current_stats,
            "previous": previous_stats,
            "changes": [],
        }

        if current_stats and previous_stats:
            # Usage change
            usage_change = current_stats["usage_percent"] - previous_stats["usage_percent"]
            if abs(usage_change) >= 1:
                direction = "increased" if usage_change > 0 else "decreased"
                comparison["changes"].append(
                    f"Usage {direction} by {abs(usage_change):.1f}% "
                    f"({previous_stats['usage_percent']:.1f}% → {current_stats['usage_percent']:.1f}%)"
                )

            # Compare top spreads for speed tier shifts
            if current_stats.get("spreads") and previous_stats.get("spreads"):
                current_top_spread = (
                    current_stats["spreads"][0] if current_stats["spreads"] else None
                )
                prev_top_spread = (
                    previous_stats["spreads"][0] if previous_stats["spreads"] else None
                )

                if current_top_spread and prev_top_spread:
                    is_champ = (
                        current_top_spread.get("format_system") == "champions"
                        or prev_top_spread.get("format_system") == "champions"
                    )
                    units = "SPs" if is_champ else "EVs"
                    key = "sps" if is_champ else "evs"
                    curr_spe = current_top_spread.get(key, {}).get("speed", 0)
                    prev_spe = prev_top_spread.get(key, {}).get("speed", 0)

                    if curr_spe != prev_spe:
                        if curr_spe > prev_spe:
                            comparison["changes"].append(
                                f"Speed investment increased: {prev_spe} {units} → {curr_spe} {units} (running faster)"
                            )
                        else:
                            comparison["changes"].append(
                                f"Speed investment decreased: {prev_spe} {units} → {curr_spe} {units} (running slower/bulkier)"
                            )

        return comparison

    async def get_speed_distribution(
        self,
        pokemon_name: str,
        base_speed: int,
        format_name: Optional[str] = None,
        rating: Optional[int] = None,
    ) -> Optional[dict[str, Any]]:
        """
        Get speed distribution from Smogon spreads.

        Parses all spreads for a Pokemon and calculates the final speed stat
        for each, then builds a usage-weighted distribution.

        Args:
            pokemon_name: Pokemon name to look up
            base_speed: Pokemon's base speed stat (from PokeAPI)
            format_name: Specific format (auto-detects if None)
            rating: Rating cutoff (default 1630 competitive weighting)

        Returns:
            Distribution data or None if not found:
            {
                "pokemon": "Flutter Mane",
                "base_speed": 135,
                "distribution": [
                    {"speed": 205, "usage": 44.0},
                    {"speed": 187, "usage": 30.0},
                    ...
                ],
                "stats": {
                    "min": 135, "max": 205, "median": 187,
                    "mean": 183.5, "iqr_low": 157, "iqr_high": 205
                }
            }
        """
        from ..calc.stats import calculate_speed
        from ..calc.stats_champions import calculate_speed_sp
        from ..models.pokemon import Nature

        # Nature name -> Nature enum mapping
        NATURE_MAP = {
            "adamant": Nature.ADAMANT,
            "bashful": Nature.BASHFUL,
            "bold": Nature.BOLD,
            "brave": Nature.BRAVE,
            "calm": Nature.CALM,
            "careful": Nature.CAREFUL,
            "docile": Nature.DOCILE,
            "gentle": Nature.GENTLE,
            "hardy": Nature.HARDY,
            "hasty": Nature.HASTY,
            "impish": Nature.IMPISH,
            "jolly": Nature.JOLLY,
            "lax": Nature.LAX,
            "lonely": Nature.LONELY,
            "mild": Nature.MILD,
            "modest": Nature.MODEST,
            "naive": Nature.NAIVE,
            "naughty": Nature.NAUGHTY,
            "quiet": Nature.QUIET,
            "quirky": Nature.QUIRKY,
            "rash": Nature.RASH,
            "relaxed": Nature.RELAXED,
            "sassy": Nature.SASSY,
            "serious": Nature.SERIOUS,
            "timid": Nature.TIMID,
        }

        usage = await self.get_pokemon_usage(pokemon_name, format_name, rating)
        if not usage or not usage.get("spreads"):
            return None

        # Calculate speed for each spread and aggregate by speed value.
        # Champions spreads carry `sps` + format_system="champions"; mainline
        # spreads carry `evs`. Dispatch to the matching stat formula.
        speed_usage: dict[int, float] = {}
        for spread in usage["spreads"]:
            nature_str = spread.get("nature", "Serious").lower()
            spread_usage = spread.get("usage", 0)
            nature = NATURE_MAP.get(nature_str, Nature.SERIOUS)

            if spread.get("format_system") == "champions":
                speed_sps = spread.get("sps", {}).get("speed", 0)
                final_speed = calculate_speed_sp(base_speed, 31, speed_sps, 50, nature)
            else:
                speed_evs = spread.get("evs", {}).get("speed", 0)
                final_speed = calculate_speed(base_speed, 31, speed_evs, 50, nature)

            if final_speed in speed_usage:
                speed_usage[final_speed] += spread_usage
            else:
                speed_usage[final_speed] = spread_usage

        if not speed_usage:
            return None

        # Build distribution sorted by speed
        distribution = [
            {"speed": speed, "usage": round(usage_pct, 1)}
            for speed, usage_pct in sorted(speed_usage.items())
        ]

        # Calculate statistics
        speeds = list(speed_usage.keys())
        usages = list(speed_usage.values())
        total_usage = sum(usages)

        # Weighted mean
        weighted_sum = sum(s * u for s, u in zip(speeds, usages))
        mean_speed = weighted_sum / total_usage if total_usage > 0 else speeds[0]

        # Median (by usage weight)
        cumulative: float = 0
        median_speed = speeds[0]
        for s, u in sorted(zip(speeds, usages)):
            cumulative += u
            if cumulative >= total_usage / 2:
                median_speed = s
                break

        # IQR (25th and 75th percentile by usage)
        cumulative = 0
        iqr_low = speeds[0]
        iqr_high = speeds[-1]
        for s, u in sorted(zip(speeds, usages)):
            cumulative += u
            if cumulative >= total_usage * 0.25 and iqr_low == speeds[0]:
                iqr_low = s
            if cumulative >= total_usage * 0.75:
                iqr_high = s
                break

        return {
            "pokemon": usage["name"],
            "base_speed": base_speed,
            "distribution": distribution,
            "stats": {
                "min": min(speeds),
                "max": max(speeds),
                "median": median_speed,
                "mean": round(mean_speed, 1),
                "iqr_low": iqr_low,
                "iqr_high": iqr_high,
            },
            "_meta": usage.get("_meta", {}),
        }

    async def close(self) -> None:
        """Close the HTTP client."""
        if self._client:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> "SmogonStatsClient":
        return self

    async def __aexit__(
        self,
        exc_type: Optional[type[BaseException]],
        exc_val: Optional[BaseException],
        exc_tb: Optional[TracebackType],
    ) -> None:
        await self.close()
