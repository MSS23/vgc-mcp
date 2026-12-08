"""Usage and meta data with an honest source.

Priority for every usage/meta answer:

1. Smogon chaos, when the requested regulation's own file exists.
2. Limitless tournament team lists (``api/limitless.py``).
3. An older regulation's Smogon file, labelled ``regulation_mismatch: true``.

Each result carries ``data_source`` and ``source_line`` (``data_source.py``).
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Optional

from ..api import limitless as lt
from ..api.smogon import SmogonStatsError
from ..data_source import limitless_source, mismatch_warning, reg_label, smogon_source, source_line
from ..rules.regulation_loader import get_regulation_config
from ..rules.regulation_router import resolve_regulation
from ..utils.errors import ErrorCodes, error_response


@dataclass
class MetaSource:
    """Where a usage/meta answer came from."""

    kind: str  # "smogon" | "limitless"
    regulation: str
    data_source: dict[str, Any]
    stats: Optional[dict[str, Any]] = None
    snapshot: Optional[dict[str, Any]] = None
    warnings: list[str] = field(default_factory=list)

    @property
    def source_line(self) -> str:
        return source_line(self.data_source)

    @property
    def meta(self) -> dict[str, Any]:
        """``_meta`` labels; Smogon keeps its full chaos meta."""
        if self.kind == "smogon" and self.stats is not None:
            meta = dict(self.stats.get("_meta") or {})
            meta.setdefault("data_source", self.data_source)
            meta.setdefault("source_line", self.source_line)
            meta.setdefault("regulation_used", self.data_source.get("regulation"))
            meta.setdefault("requested_regulation", self.regulation)
            meta.setdefault("regulation_mismatch", self.data_source.get("regulation_mismatch", False))
            return meta
        return {
            "source": "limitless",
            "regulation_used": self.regulation,
            "requested_regulation": self.regulation,
            "regulation_mismatch": False,
            "data_source": self.data_source,
            "source_line": self.source_line,
        }

    def attach(self, result: dict[str, Any]) -> dict[str, Any]:
        """Add data_source, source_line, _meta and warnings to ``result``."""
        result["data_source"] = self.data_source
        result["source_line"] = self.source_line
        result["_meta"] = self.meta
        warnings = list(result.get("warnings") or []) + [w for w in self.warnings if w]
        result["warnings"] = list(dict.fromkeys(warnings))
        return result


def smogon_data_source(meta: dict[str, Any], requested: Optional[str] = None) -> dict[str, Any]:
    """The chaos ``_meta`` data_source, built from its fields when missing."""
    if isinstance(meta.get("data_source"), dict):
        return dict(meta["data_source"])
    return smogon_source(
        regulation=meta.get("regulation_used"),
        requested_regulation=meta.get("requested_regulation") or requested,
        format_name=meta.get("format"),
        month=meta.get("month"),
        rating=meta.get("rating"),
    )


def label_smogon_result(result: dict[str, Any]) -> dict[str, Any]:
    """Surface a Smogon result's data_source/source_line at the top level."""
    meta = result.get("_meta") or {}
    if meta:
        ds = smogon_data_source(meta)
        result["data_source"] = ds
        result["source_line"] = meta.get("source_line") or source_line(ds)
        if ds.get("regulation_mismatch"):
            warning = mismatch_warning(ds.get("requested_regulation"), ds.get("regulation"))
            result["warnings"] = list(dict.fromkeys([*(result.get("warnings") or []), warning]))
    return result


def resolve_regulation_arg(smogon: Any, regulation: Optional[str]) -> Optional[str]:
    """Regulation code from a user phrase, or the session's when omitted.

    Returns None for a phrase that names no regulation.
    """
    if regulation:
        return resolve_regulation(regulation)
    return str(smogon.requested_regulation())


async def resolve_meta_source(
    smogon: Any,
    regulation: str,
    days: int = lt.DEFAULT_DAYS,
    rating: Optional[int] = None,
    limitless: Optional[lt.LimitlessClient] = None,
) -> MetaSource:
    """Apply the data priority. Raises SmogonStatsError only if all three fail."""
    try:
        stats = await smogon.get_usage_stats(None, rating, None, regulation=regulation, exact_only=True)
        return MetaSource("smogon", regulation, smogon_data_source(stats.get("_meta") or {}, regulation), stats=stats)
    except SmogonStatsError:
        pass

    notes: list[str] = []
    client = limitless or lt.get_limitless_client()
    try:
        snapshot = await client.get_snapshot(regulation, days)
        if snapshot.get("lists"):
            warnings = list(snapshot.get("warnings") or [])
            if len(snapshot["lists"]) < lt.ANECDOTAL_BELOW:
                warnings.append(lt.anecdotal_warning(len(snapshot["lists"])))
            if snapshot.get("stale"):
                warnings.append("Limitless refresh failed; showing the last cached data.")
            banned = get_regulation_config().get_banned_items(regulation)
            for hit in lt.banned_item_lists(snapshot, banned)[:3]:
                warnings.append(f"List holds an item banned in this regulation: {hit}")
            return MetaSource("limitless", regulation, limitless_source(snapshot), snapshot=snapshot, warnings=warnings)
        notes.append(f"No Limitless events with team lists found for the last {snapshot.get('days', days)} days.")
    except lt.LimitlessError as e:
        notes.append(f"Limitless unavailable ({e}).")

    stats = await smogon.get_usage_stats(None, rating, None, regulation=regulation)
    ds = smogon_data_source(stats.get("_meta") or {}, regulation)
    if ds.get("regulation_mismatch"):
        notes.insert(0, mismatch_warning(regulation, ds.get("regulation")))
    return MetaSource("smogon", regulation, ds, stats=stats, warnings=notes)


def unknown_regulation(regulation: Optional[str]) -> dict[str, Any]:
    codes = get_regulation_config().list_regulation_codes()
    return error_response(
        ErrorCodes.INVALID_PARAMETER,
        f"Unknown regulation: {regulation}",
        suggestions=[f"Use a regulation like 'Reg M-D' or one of: {', '.join(codes)}"],
    )


# ---------- Limitless-shaped answers for the existing usage tools ----------


def limitless_species_usage(src: MetaSource, pokemon: str) -> Optional[dict[str, Any]]:
    summary = lt.species_summary(src.snapshot or {}, pokemon)
    if summary is None:
        return None
    return src.attach(summary)


def limitless_common_sets(src: MetaSource, pokemon: str) -> Optional[dict[str, Any]]:
    usage = lt.species_summary(src.snapshot or {}, pokemon)
    if usage is None:
        return None

    def rows(d: dict[str, float], n: int) -> list[dict[str, Any]]:
        return [{"name": k, "usage": v} for k, v in list(d.items())[:n]]

    return src.attach({
        "pokemon": usage["name"],
        "usage_percent": usage["usage_percent"],
        "top_cut_percent": usage["top_cut_percent"],
        "top_items": rows(usage["items"], 3),
        "top_abilities": rows(usage["abilities"], 2),
        "top_moves": rows(usage["moves"], 8),
        "top_natures": rows(usage["natures"], 3),
        "top_spreads": [],
        "spreads_note": usage["spreads_note"],
        "top_tera_types": [],
        "sample": usage["sample"],
        "warnings": usage["warnings"],
        "set_methodology": (
            "Counts from Limitless tournament team lists. Items, abilities, natures and "
            "moves are marginal frequencies; see get_top_teams for complete lists."
        ),
    })


def _legal_spread(spread: dict[str, Any]) -> bool:
    """Stat Points within 32/stat and 66 total (EVs within 252/508)."""
    for key, per_stat, total in (("sps", 32, 66), ("evs", 252, 508)):
        alloc = spread.get(key)
        if isinstance(alloc, dict):
            values = list(alloc.values())
            return all(isinstance(v, int) and 0 <= v <= per_stat for v in values) and sum(values) <= total
    return False


async def fill_spreads_from_chaos(
    smogon: Any,
    src: MetaSource,
    pokemon_name: str,
    result: dict[str, Any],
    key: str,
    limit: int = 10,
    rating: Optional[int] = None,
) -> dict[str, Any]:
    """Fill a Limitless answer's empty spreads from the nearest Smogon chaos reg.

    Limitless lists carry no Stat Points, so spreads come from the newest older
    regulation's chaos file and get their own ``spreads_data_source``. Usage,
    items, moves and the top-level source stay Limitless. Never raises: on any
    miss the empty list and the honest note stay.
    """
    if src.kind != "limitless" or result.get(key):
        return result
    try:
        # Borrowed lookup must not leave the session pointing at the older reg's file.
        with smogon.preserved_session_state():
            stats = await smogon.get_usage_stats(None, rating, None, regulation=src.regulation)
            meta = stats.get("_meta") or {}
            usage = await smogon.get_pokemon_usage(
                pokemon_name, meta.get("format"), meta.get("rating"), meta.get("month")
            )
    except Exception:  # SmogonStatsError, network, parse: keep the Limitless answer
        return result
    used = meta.get("regulation_used")
    spreads = [
        {**s, "source": "smogon_chaos", "regulation": used}
        for s in (usage or {}).get("spreads") or []
        if _legal_spread(s)
    ][:limit]
    if not spreads:
        return result
    ds = smogon_source(
        regulation=used,
        requested_regulation=src.regulation,
        format_name=meta.get("format"),
        month=meta.get("month"),
        rating=meta.get("rating"),
    )
    # "Spreads: Smogon chaos stats, Reg M-C, Nov 2026, 1630+ cutoff."
    line = source_line({**ds, "regulation_mismatch": False}).replace("Source:", "Spreads:", 1)
    if ds["regulation_mismatch"]:
        req, got = reg_label(src.regulation), reg_label(used)
        line = line[:-1] + f" ({req} has no Smogon stats yet; spreads are from {got} and may differ)."
        note = (
            f"Spreads are from {got} Smogon chaos stats ({req} has none yet), so they and their "
            f"usage rates may differ; usage, items, abilities, moves and natures come from Limitless {req} lists."
        )
    else:
        note = "Spreads are from Smogon chaos stats; everything else comes from Limitless lists."
    result[key] = spreads
    result["spreads_data_source"] = ds
    result["spreads_source_line"] = line
    result["spreads_note"] = note
    warning = f"Spreads come from {reg_label(used)} Smogon stats, not {reg_label(src.regulation)}."
    result["warnings"] = list(dict.fromkeys([*(result.get("warnings") or []), warning]))
    return result


def limitless_teammates(src: MetaSource, pokemon: str, limit: int) -> Optional[dict[str, Any]]:
    usage = lt.species_summary(src.snapshot or {}, pokemon)
    if usage is None:
        return None
    return src.attach({
        "pokemon": usage["name"],
        "suggested_teammates": [
            {"name": k, "usage_with": v} for k, v in list(usage["teammates"].items())[:limit]
        ],
        "sample": usage["sample"],
        "warnings": usage["warnings"],
    })


def limitless_top_pokemon(src: MetaSource, limit: int) -> dict[str, Any]:
    rows = lt.usage_rows(src.snapshot or {})[:limit]
    return src.attach({
        "format": None,
        "regulation": src.regulation,
        "top_pokemon": [
            {"name": r["species"], "usage_percent": r["usage_pct"], "top_cut_percent": r["top_cut_pct"]}
            for r in rows
        ],
    })


# ---------- New meta tools ----------


def _smogon_rows(stats: dict[str, Any], top: int) -> list[dict[str, Any]]:
    rows = [
        {"species": name, "usage_pct": round(d.get("usage", 0) * 100, 1), "top_cut_pct": None}
        for name, d in (stats.get("data") or {}).items()
        if d.get("usage", 0) > 0
    ]
    rows.sort(key=lambda r: -r["usage_pct"])
    return rows[:top]


def _smogon_meta_counts(stats: dict[str, Any], n: int = 10) -> dict[str, list[dict[str, Any]]]:
    """Weighted item/ability/move shares across every species in a chaos file."""
    out: dict[str, Counter[str]] = {"items": Counter(), "abilities": Counter(), "moves": Counter()}
    weight = 0.0
    for d in (stats.get("data") or {}).values():
        weight += sum((d.get("Abilities") or {}).values())
        for key, chaos in (("items", "Items"), ("abilities", "Abilities"), ("moves", "Moves")):
            for name, w in (d.get(chaos) or {}).items():
                if name and name.lower() != "nothing":
                    out[key][name] += w
    return {
        key: [{"name": k, "usage": round(v / weight * 100, 1) if weight else 0.0} for k, v in c.most_common(n)]
        for key, c in out.items()
    }


async def get_meta_snapshot(smogon: Any, regulation: Optional[str], days: int, top: int) -> dict[str, Any]:
    code = resolve_regulation_arg(smogon, regulation)
    if code is None:
        return unknown_regulation(regulation)
    try:
        src = await resolve_meta_source(smogon, code, days)
    except SmogonStatsError as e:
        return error_response(ErrorCodes.API_ERROR, f"No usage data for {code}: {e}")
    if src.kind == "limitless":
        snap = src.snapshot or {}
        result: dict[str, Any] = {
            "regulation": code,
            "usage": [
                {"species": r["species"], "usage_pct": r["usage_pct"], "top_cut_pct": r["top_cut_pct"]}
                for r in lt.usage_rows(snap)[:top]
            ],
            **{f"top_{k}": v for k, v in lt.meta_counts(snap).items()},
            "standout_teams": lt.standout_teams(snap),
            "sample": {"events": len(snap.get("events") or []), "lists": len(snap.get("lists") or [])},
        }
    else:
        stats = src.stats or {}
        result = {
            "regulation": code,
            "usage": _smogon_rows(stats, top),
            **{f"top_{k}": v for k, v in _smogon_meta_counts(stats).items()},
            "standout_teams": [],
            "standout_teams_note": "Smogon chaos stats have no team lists; use get_top_teams for tournament teams.",
            "sample": {"events": 0, "lists": None, "battles": (stats.get("info") or {}).get("number of battles")},
        }
    return src.attach(result)


async def get_top_teams(
    smogon: Any, pokemon: str, regulation: Optional[str], limit: int, days: int
) -> dict[str, Any]:
    """Tournament teams containing ``pokemon``. Limitless only: Smogon has no team lists."""
    code = resolve_regulation_arg(smogon, regulation)
    if code is None:
        return unknown_regulation(regulation)
    try:
        snap = await lt.get_limitless_client().get_snapshot(code, days)
    except lt.LimitlessError as e:
        return error_response(
            ErrorCodes.API_ERROR,
            f"Tournament team lists are unavailable: {e}",
            suggestions=["Try again in a few minutes", "Use get_usage_stats for Smogon usage"],
        )
    src = MetaSource("limitless", code, limitless_source(snap), snapshot=snap)
    if snap.get("stale"):
        src.warnings.append("Limitless refresh failed; showing the last cached data.")
    teams = lt.teams_with(snap, pokemon)
    total = len(snap.get("lists") or [])
    if not teams:
        return src.attach(error_response(
            ErrorCodes.POKEMON_NOT_FOUND,
            f"No {code} team lists in the last {snap.get('days', days)} days include {pokemon}.",
            suggestions=["Check the spelling (e.g. 'Mega Tatsugiri', 'Hisuian Arcanine')", "Try days=30"],
            appearances=0,
            total_lists=total,
        ))
    summary = lt.species_summary(snap, pokemon) or {}
    result = {
        "pokemon": summary.get("name") or pokemon,
        "regulation": code,
        "appearances": len(teams),
        "total_lists": total,
        "teams": [lt.team_entry(snap, t) for t in teams[:limit]],
        "teammates": summary.get("teammates", {}),
        "items": summary.get("items", {}),
        "abilities": summary.get("abilities", {}),
        "moves": summary.get("moves", {}),
        "natures": summary.get("natures", {}),
        "paste_note": "Pastes are Level 50 with no EVs/SPs lines and no Tera line: Limitless lists carry neither.",
        "warnings": summary.get("warnings", []),
    }
    return src.attach(result)
