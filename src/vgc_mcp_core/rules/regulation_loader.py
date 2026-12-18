"""Unified VGC regulation configuration loader.

This module provides a single source of truth for all VGC regulation data,
loading from an external JSON file that can be updated without code changes.
"""

import json
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Optional


def _parse_bound(value: Optional[str], *, is_end: bool) -> Optional[datetime]:
    """Parse a regulation start/end bound into an aware UTC datetime.

    A plain date ("2026-09-09") covers that whole UTC day, so a date-only end
    bound becomes midnight after it (exclusive). A full timestamp
    ("2027-03-03T01:59:00Z") is used as-is; as an end bound it is exclusive.
    Returns None for a missing or unparseable value.
    """
    if not value:
        return None
    try:
        if "T" in value:
            dt = datetime.fromisoformat(value.replace("Z", "+00:00"))
            return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
        day = datetime.strptime(value, "%Y-%m-%d").replace(tzinfo=timezone.utc)
    except ValueError:
        return None
    return day + timedelta(days=1) if is_end else day


class RegulationConfig:
    """Loads and manages VGC regulation configuration from JSON."""

    def __init__(self, config_path: Optional[Path] = None):
        """
        Initialize the regulation configuration.

        Args:
            config_path: Path to regulations.json. If None, uses default location.
        """
        if config_path is None:
            config_path = Path(__file__).parent.parent / "data" / "regulations.json"
        self._config_path = config_path
        self._data: dict = {}
        self._session_override: Optional[str] = None
        # Tracks whether the user explicitly chose the session regulation
        # (via `set_session_regulation` or wording) vs. it being auto-inferred.
        # Auto-inference must never overwrite an explicit choice.
        self._session_set_explicitly: bool = False
        self._last_auto_detection: Optional[dict] = None
        self._load_config()

    def _load_config(self) -> None:
        """Load configuration from JSON file."""
        try:
            with open(self._config_path, "r", encoding="utf-8") as f:
                self._data = json.load(f)
        except FileNotFoundError:
            # Fallback to minimal default if file not found
            self._data = {
                "current_regulation": "reg_f",
                "regulations": {
                    "reg_f": {
                        "name": "Regulation F",
                        "smogon_formats": ["gen9vgc2026regfbo3", "gen9vgc2026regf"],
                        "restricted_limit": 2,
                        "item_clause": True,
                        "species_clause": True,
                        "level": 50,
                        "pokemon_limit": 6,
                        "bring_limit": 4,
                        "restricted_pokemon": [],
                        "banned_pokemon": [],
                    }
                }
            }

    @property
    def current_regulation(self) -> str:
        """
        Get current regulation code.

        Priority:
        1. Session override (set via set_session_regulation)
        2. Explicit current_regulation pin in JSON (normally absent)
        3. The regulation whose start/end window contains now (see
           `active_regulation`)
        """
        # Session override takes priority
        if self._session_override:
            return self._session_override

        # An explicit pin still wins, for emergencies; the shipped file leaves
        # it out so the dates decide.
        if self._data.get("current_regulation"):
            return self._data["current_regulation"]

        return self.active_regulation() or "reg_f"

    def active_regulation(
        self,
        format_system: Optional[str] = None,
        now: Optional[datetime] = None,
    ) -> Optional[str]:
        """Regulation live at `now` (default: the current UTC time).

        Picks the regulation whose window contains `now`; when several do,
        the one that started last. When none does (a gap, or the newest reg
        has ended with no successor yet), falls back to the regulation that
        started most recently, so the default never jumps back to an old one.
        A regulation that has not started yet is never chosen while an
        earlier one exists. `format_system` limits the choice to "champions"
        or "mainline".
        """
        now = now or datetime.now(timezone.utc)
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        started: list[tuple[datetime, str]] = []
        live: list[tuple[datetime, str]] = []
        for code, reg in self._data.get("regulations", {}).items():
            if format_system and reg.get("format_system", "mainline") != format_system:
                continue
            start = _parse_bound(reg.get("start_date"), is_end=False)
            end = _parse_bound(reg.get("end_date"), is_end=True)
            if start is None or start > now:
                continue
            started.append((start, code))
            if end is None or now < end:
                live.append((start, code))
        pool = live or started
        return max(pool)[1] if pool else None

    @property
    def current_regulation_name(self) -> str:
        """Get human-readable name for current regulation (e.g., 'Regulation F')."""
        reg_data = self.get_regulation()
        return reg_data.get("name", self.current_regulation.upper().replace("_", " "))

    def set_session_regulation(self, regulation: str, *, by_user: bool = True) -> bool:
        """
        Override current regulation for this session.

        Args:
            regulation: Regulation code (e.g., "reg_f", "reg_g")
            by_user: True when explicitly set by the user (or by a tool the
                user invoked); False when auto-inferred from Pokemon mentions.
                The distinction lets later auto-detect calls upgrade a guess
                to a more confident answer without overriding the user's
                explicit choice.

        Returns:
            True if valid regulation, False otherwise
        """
        if regulation in self._data.get("regulations", {}):
            self._session_override = regulation
            self._session_set_explicitly = self._session_set_explicitly or by_user
            self._last_auto_detection = None if by_user else self._last_auto_detection
            return True
        return False

    @property
    def session_set_explicitly(self) -> bool:
        """True if the user explicitly set the session regulation this run."""
        return getattr(self, "_session_set_explicitly", False)

    @property
    def session_regulation(self) -> Optional[str]:
        """The active session override, whether explicit or auto-detected."""
        return getattr(self, "_session_override", None)

    @property
    def last_auto_detection(self) -> Optional[dict]:
        """Last auto-detection result (set by `auto_detect_regulation`)."""
        return getattr(self, "_last_auto_detection", None)

    def record_auto_detection(self, result: dict) -> None:
        """Record an auto-detection result so callers can surface it in responses."""
        self._last_auto_detection = result

    def clear_session_override(self) -> None:
        """Clear session regulation override, reverting to default detection."""
        self._session_override = None
        self._session_set_explicitly = False
        self._last_auto_detection = None

    def get_regulation(self, regulation: Optional[str] = None) -> dict:
        """
        Get full regulation data.

        Args:
            regulation: Regulation code. Uses current if None.

        Returns:
            Full regulation dictionary with all fields
        """
        reg = regulation or self.current_regulation
        return self._data.get("regulations", {}).get(reg, {})

    def get_smogon_formats(self, regulation: Optional[str] = None) -> list[str]:
        """
        Get Smogon format strings for a regulation.

        Args:
            regulation: Regulation code. Uses current if None.

        Returns:
            List of Smogon format strings (e.g., ["gen9vgc2026regfbo3"])
        """
        reg_data = self.get_regulation(regulation)
        return reg_data.get("smogon_formats", [])

    def get_all_smogon_formats(self) -> list[str]:
        """
        Get all Smogon format strings from all regulations.

        Returns:
            Deduplicated list of all format strings, current regulation first
        """
        formats = []
        seen = set()

        # Add current regulation formats first
        for fmt in self.get_smogon_formats():
            if fmt not in seen:
                formats.append(fmt)
                seen.add(fmt)

        # Add formats from other regulations
        for reg_code in self._data.get("regulations", {}):
            for fmt in self.get_smogon_formats(reg_code):
                if fmt not in seen:
                    formats.append(fmt)
                    seen.add(fmt)

        return formats

    def get_restricted_pokemon(self, regulation: Optional[str] = None) -> set[str]:
        """
        Get restricted Pokemon for a regulation.

        Args:
            regulation: Regulation code. Uses current if None.

        Returns:
            Set of restricted Pokemon names (lowercase, hyphenated)
        """
        reg_data = self.get_regulation(regulation)
        return set(reg_data.get("restricted_pokemon", []))

    def get_banned_pokemon(self, regulation: Optional[str] = None) -> set[str]:
        """
        Get banned (mythical) Pokemon for a regulation.

        Args:
            regulation: Regulation code. Uses current if None.

        Returns:
            Set of banned Pokemon names (lowercase, hyphenated)
        """
        reg_data = self.get_regulation(regulation)
        return set(reg_data.get("banned_pokemon", []))

    def get_restricted_limit(self, regulation: Optional[str] = None) -> int:
        """
        Get maximum number of restricted Pokemon allowed.

        Args:
            regulation: Regulation code. Uses current if None.

        Returns:
            Number of restricted Pokemon allowed (0, 1, or 2)
        """
        reg_data = self.get_regulation(regulation)
        return reg_data.get("restricted_limit", 2)

    def list_regulation_codes(self) -> list[str]:
        """
        List all available regulation codes.

        Returns:
            List of regulation codes (e.g., ["reg_f", "reg_g", "reg_h"])
        """
        return list(self._data.get("regulations", {}).keys())

    def list_regulations(self) -> list[dict]:
        """
        List all available regulations with summary info.

        Returns:
            List of regulation summaries
        """
        result = []
        for reg_code, reg_data in self._data.get("regulations", {}).items():
            result.append({
                "code": reg_code,
                "name": reg_data.get("name", reg_code),
                "description": reg_data.get("description", ""),
                "restricted_limit": reg_data.get("restricted_limit", 2),
                "start_date": reg_data.get("start_date"),
                "end_date": reg_data.get("end_date"),
                "is_current": reg_code == self.current_regulation
            })
        return result

    def get_format_system(self, regulation: Optional[str] = None) -> str:
        """Get format system: 'mainline' (EVs) or 'champions' (Stat Points).

        Defaults to 'mainline' for any regulation that doesn't declare it,
        which preserves behavior for all existing reg_f/g/h/i entries.
        """
        reg_data = self.get_regulation(regulation)
        return reg_data.get("format_system", "mainline")

    def get_legality_mode(self, regulation: Optional[str] = None) -> str:
        """Get legality mode: 'banlist' (default) or 'allowlist'.

        Banlist mode (default): everything legal except restricted/banned lists.
        Allowlist mode: only Pokemon in `legal_pokemon` are allowed.
        """
        reg_data = self.get_regulation(regulation)
        return reg_data.get("legality_mode", "banlist")

    def get_legal_pokemon(self, regulation: Optional[str] = None) -> set[str]:
        """Get explicit allowlist of legal Pokemon (only meaningful for allowlist mode)."""
        reg_data = self.get_regulation(regulation)
        return set(reg_data.get("legal_pokemon", []))

    def get_legal_mega_stones(self, regulation: Optional[str] = None) -> Optional[set[str]]:
        """Mega Stones usable in a regulation, or None if the reg does not list them.

        Mainline regs return an empty set: no Mega Stone is usable in Scarlet/Violet.
        """
        reg_data = self.get_regulation(regulation)
        if "legal_mega_stones" in reg_data:
            return set(reg_data["legal_mega_stones"])
        if reg_data.get("format_system", "mainline") == "mainline":
            return set()
        return None

    def is_mega_stone_legal(self, item: str, regulation: Optional[str] = None) -> bool:
        """False only for a Mega Stone the regulation does not allow."""
        from ..calc.mega_evolution import _norm_item, is_mega_stone

        if not is_mega_stone(item):
            return True
        stones = self.get_legal_mega_stones(regulation)
        return stones is None or _norm_item(item) in stones

    def get_banned_items(self, regulation: Optional[str] = None) -> set[str]:
        """Held items the regulation bans (normalized names), e.g. {"throat-spray"}."""
        return set(self.get_regulation(regulation).get("banned_items", []))

    def is_item_banned(self, item: Optional[str], regulation: Optional[str] = None) -> bool:
        """True if ``item`` is on the regulation's ``banned_items`` list."""
        from ..utils.normalize import normalize_item

        return bool(item) and normalize_item(str(item)) in self.get_banned_items(regulation)

    def get_sp_limits(self, regulation: Optional[str] = None) -> dict[str, int]:
        """Get Champions stat-point caps. Returns {} for non-champions formats."""
        reg_data = self.get_regulation(regulation)
        if reg_data.get("format_system") != "champions":
            return {}
        return {
            "per_stat_max": reg_data.get("sp_per_stat_max", 32),
            "total_max": reg_data.get("sp_total_max", 66),
        }

    def get_default_smogon_rating(self, regulation: Optional[str] = None) -> int:
        """Get the rating cutoff to use when fetching usage stats. Defaults to 0."""
        reg_data = self.get_regulation(regulation)
        return reg_data.get("default_smogon_rating", 0)

    def is_pokemon_legal(
        self,
        pokemon_name: str,
        regulation: Optional[str] = None
    ) -> bool:
        """Check if a Pokemon is legal in the given regulation.

        For banlist regulations, "legal" = not banned and not restricted-over-limit.
        Restricted Pokemon are reported as legal here (they have their own slot count).
        For allowlist regulations (e.g., reg_ma_champs), only Pokemon in
        `legal_pokemon` are legal.
        """
        # Normalize consistently (strip apostrophes/spaces) via the shared helper.
        from .restricted import normalize_pokemon_name

        name_normalized = normalize_pokemon_name(pokemon_name)
        mode = self.get_legality_mode(regulation)
        if mode == "allowlist":
            allowlist = self.get_legal_pokemon(regulation)
            if name_normalized in allowlist:
                return True
            # A Mega form (e.g. "manectric-mega"/"mega-manectric") is legal when
            # its base species is allowlisted and, where the reg lists
            # `legal_mega_stones`, its stone is on that list (Mega Garchomp Z
            # is M-C only). Checked before the base-form fallback below, which
            # would otherwise accept "garchomp-mega-z" as plain "garchomp".
            if "-mega" in name_normalized or name_normalized.startswith("mega-"):
                from ..calc.mega_evolution import mega_stone_for_form

                stones = self.get_legal_mega_stones(regulation)
                stone = mega_stone_for_form(name_normalized)
                if stones is not None and stone is not None and stone not in stones:
                    return False
                mega_base = (
                    name_normalized.replace("mega-", "", 1)
                    if name_normalized.startswith("mega-")
                    else name_normalized.split("-mega")[0]
                )
                return mega_base.split("-")[0] in allowlist
            # Fall back to the base species (e.g. "rotom-wash" -> "rotom",
            # "tauros-paldea-aqua" -> "tauros"). Allowlists store base forms.
            return name_normalized.split("-")[0] in allowlist
        # Banlist mode
        if name_normalized in self.get_banned_pokemon(regulation):
            return False
        return True

    def is_pokemon_banned(
        self,
        pokemon_name: str,
        regulation: Optional[str] = None
    ) -> bool:
        """
        Check if a Pokemon is banned (mythical).

        Args:
            pokemon_name: Pokemon name (case-insensitive)
            regulation: Regulation code. Uses current if None.

        Returns:
            True if the Pokemon is banned
        """
        name_normalized = pokemon_name.lower().replace(" ", "-")
        banned = self.get_banned_pokemon(regulation)
        return name_normalized in banned


# Regulation choice is mutable user state. A process-global singleton is safe
# for stdio, but leaks format choices between users on the hosted HTTP service.
# Keep one config per MCP session, using the same request context identity as
# the team/build/battle session registry. The default key preserves the old
# single-process behavior for stdio, scripts, and unit tests.
_regulation_configs: dict[object, RegulationConfig] = {}
_regulation_session_refs: dict[object, object] = {}
_regulation_lock = threading.Lock()
_MAX_REGULATION_SESSIONS = 512


def _current_session() -> tuple[object, Optional[object]]:
    try:
        from mcp.server.lowlevel.server import request_ctx

        ctx = request_ctx.get()
    except (ImportError, LookupError):
        return "default", None
    session = getattr(ctx, "session", None)
    if session is None:
        return "default", None
    return id(session), session


def get_regulation_config() -> RegulationConfig:
    """Get or create the regulation config for the calling MCP session."""
    from ..state.session_registry import _rescued_scope

    scope = _rescued_scope()
    if scope is not None:
        # A rescued call has no session: a default config that lives only for
        # this request, never in the store (no growth, no eviction of live ones).
        return scope.setdefault("vgc_mcp.regulation_config", RegulationConfig())
    key, session = _current_session()
    with _regulation_lock:
        existing = _regulation_configs.get(key)
        if existing is not None:
            return existing
        if len(_regulation_configs) >= _MAX_REGULATION_SESSIONS:
            for oldest in list(_regulation_configs):
                if oldest != "default":
                    _regulation_configs.pop(oldest, None)
                    _regulation_session_refs.pop(oldest, None)
                    break
        config = RegulationConfig()
        _regulation_configs[key] = config
        if session is not None:
            # Prevent id(session) reuse while its config remains cached.
            _regulation_session_refs[key] = session
        return config


def reset_regulation_config() -> None:
    """Reset all cached session configs (useful for testing)."""
    with _regulation_lock:
        _regulation_configs.clear()
        _regulation_session_refs.clear()
