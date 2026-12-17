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
from ..calc.effective_speed import mega_form
from ..calc.mega_evolution import get_mega_ability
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


def resolve_name(src: MetaSource, pokemon: str) -> dict[str, Any]:
    """``lt.resolve_query`` on the source's snapshot (empty when not Limitless)."""
    return lt.resolve_query(src.snapshot or {}, pokemon)


def ambiguous_name(src: MetaSource, pokemon: str, candidates: list[str]) -> dict[str, Any]:
    """POKEMON_NOT_FOUND with ``did_you_mean`` when a plain name matches several forms."""
    return src.attach(error_response(
        ErrorCodes.POKEMON_NOT_FOUND,
        f"{pokemon} matches several entries in these team lists: {', '.join(candidates)}",
        suggestions=[f"Ask for '{c}'" for c in candidates[:3]],
        did_you_mean=candidates,
    ))


def _summary(src: MetaSource, pokemon: str) -> tuple[Optional[dict[str, Any]], dict[str, Any]]:
    name = resolve_name(src, pokemon)
    if name["did_you_mean"]:
        return None, name
    return lt.species_summary(src.snapshot or {}, name["query"]), name


def _with_resolution(result: dict[str, Any], name: dict[str, Any]) -> dict[str, Any]:
    if name.get("resolved_from"):
        result["resolved_from"] = name["resolved_from"]
    return result


def limitless_species_usage(src: MetaSource, pokemon: str) -> Optional[dict[str, Any]]:
    """Usage from team lists; None when unseen, a did_you_mean error when ambiguous."""
    summary, name = _summary(src, pokemon)
    if name["did_you_mean"]:
        return ambiguous_name(src, pokemon, name["did_you_mean"])
    if summary is None:
        return None
    return src.attach(_with_resolution(summary, name))


def label_mega_abilities(sets: dict[str, Any]) -> dict[str, Any]:
    """Mark `top_abilities` as the pre-Mega ability and add the Mega's battle ability.

    Team lists and usage files record the ability of the base form (Mega Floette:
    Flower Veil), while the Mega battles, and is calculated, with its own (Fairy
    Aura). Applies to a Mega form or a species whose top item is its Mega Stone.
    Usage numbers are untouched; fields are only added.
    """
    items = sets.get("top_items") or []
    form = mega_form(str(sets.get("pokemon") or ""), items[0].get("name") if items else None)
    ability = get_mega_ability(form) if form else None
    if not form or not ability:
        return sets
    sets["mega_form"] = form
    sets["mega_ability"] = ability
    sets["top_abilities_form"] = "base"
    sets["base_form_abilities"] = sets.get("top_abilities", [])
    sets["ability_note"] = (
        f"top_abilities are the pre-Mega (base form) abilities written on team lists; "
        f"after Mega Evolving it has {ability}, the ability damage calcs use."
    )
    return sets


def limitless_common_sets(src: MetaSource, pokemon: str) -> Optional[dict[str, Any]]:
    usage, name = _summary(src, pokemon)
    if name["did_you_mean"]:
        return ambiguous_name(src, pokemon, name["did_you_mean"])
    if usage is None:
        return None

    def rows(d: dict[str, float], n: int) -> list[dict[str, Any]]:
        return [{"name": k, "usage": v} for k, v in list(d.items())[:n]]

    return src.attach(_with_resolution({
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
    }, name))


def _legal_spread(spread: dict[str, Any]) -> bool:
    """Stat Points within 32/stat and 66 total (EVs within 252/508)."""
    for key, per_stat, total in (("sps", 32, 66), ("evs", 252, 508)):
        alloc = spread.get(key)
        if isinstance(alloc, dict):
            values = list(alloc.values())
            return all(isinstance(v, int) and 0 <= v <= per_stat for v in values) and sum(values) <= total
    return False


def pikalytics_format(regulation: str) -> Optional[str]:
    """Pikalytics format id: the regulation's Smogon format (best-of-one)."""
    formats = get_regulation_config().get_smogon_formats(regulation)
    return next((f for f in formats if not f.endswith("bo3")), formats[0] if formats else None)


def pikalytics_names(src: MetaSource, pokemon_name: str) -> list[str]:
    """Pikalytics page names to try: Mega form first ("Raichu-Mega-Y"), then base ("Floette-Eternal")."""
    from ..formats.showdown import format_showdown_species
    from ..utils.normalize import normalize_pokemon_name, reorder_mega_prefix

    name = resolve_name(src, pokemon_name)
    ids = [name.get("mega_id"), name.get("species")]
    if not any(ids):
        slug = reorder_mega_prefix(normalize_pokemon_name(pokemon_name))
        ids = [slug, slug.split("-mega")[0] if "-mega" in slug else None]
    return list(dict.fromkeys(format_showdown_species(i) for i in ids if i))


async def pikalytics_spread(src: MetaSource, pokemon_name: str) -> Optional[dict[str, Any]]:
    """Same-regulation ladder spread from Pikalytics, labelled, or None. Never raises."""
    from ..api import pikalytics as pk

    fmt = pikalytics_format(src.regulation)
    if not fmt:
        return None
    client = pk.get_pikalytics_client()
    try:
        for species in pikalytics_names(src, pokemon_name):
            top = await client.top_spread(fmt, species)
            if top:
                break
        else:
            return None
    except Exception:  # noqa: BLE001 - a spread source must never break the answer
        return None
    alloc_key = "sps" if top["format_system"] == "champions" else "evs"
    ds = {
        "type": "pikalytics_ladder",
        "regulation": src.regulation,
        "requested_regulation": src.regulation,
        "format": fmt,
        "species": top["species"],
        "captured": top.get("captured"),
        "data_updated": top.get("data_updated"),
        "url": top["url"],
        "page_url": top["page_url"],
        "regulation_mismatch": False,
        "attribution": pk.ATTRIBUTION,
    }
    spread = {
        "nature": top["nature"],
        alloc_key: top["alloc"],
        "format_system": top["format_system"],
        "spread_string": top["spread_string"],
        "usage": top["spread_share"],
        "nature_usage": top["nature_share"],
        "pairing_note": (
            "Pikalytics reports the top nature and the top spread as separate ladder shares; "
            "this pairing of them is not an observed set."
        ),
        "source": "pikalytics_ladder",
        "regulation": src.regulation,
    }
    return {"spread": spread, "data_source": ds}


def pikalytics_line(ds: dict[str, Any]) -> str:
    """'Spreads: According to Pikalytics, Reg M-D in-game ranked ladder (gen9...), captured 2026-12-11.'"""
    when = ds.get("captured") or ds.get("data_updated") or "unknown date"
    return (
        f"Spreads: {ds['attribution']}, {reg_label(ds['regulation'])} in-game ranked ladder "
        f"({ds['format']}), captured {when}. {ds['page_url']}"
    )


async def _chaos_spreads(
    smogon: Any, src: MetaSource, pokemon_name: str, limit: int, rating: Optional[int]
) -> Optional[tuple[list[dict[str, Any]], dict[str, Any]]]:
    """Nearest-regulation chaos spreads and their data_source, or None."""
    try:
        # Borrowed lookup must not leave the session pointing at the older reg's file.
        with smogon.preserved_session_state():
            stats = await smogon.get_usage_stats(None, rating, None, regulation=src.regulation)
            meta = stats.get("_meta") or {}
            usage = await smogon.get_pokemon_usage(
                pokemon_name, meta.get("format"), meta.get("rating"), meta.get("month")
            )
    except Exception:  # SmogonStatsError, network, parse: keep the Limitless answer
        return None
    used = meta.get("regulation_used")
    spreads = [
        {**s, "source": "smogon_chaos", "regulation": used}
        for s in (usage or {}).get("spreads") or []
        if _legal_spread(s)
    ][:limit]
    if not spreads:
        return None
    ds = smogon_source(
        regulation=used,
        requested_regulation=src.regulation,
        format_name=meta.get("format"),
        month=meta.get("month"),
        rating=meta.get("rating"),
    )
    return spreads, ds


def _chaos_line(src: MetaSource, ds: dict[str, Any]) -> tuple[str, str]:
    """(spreads_source_line, note) for a chaos spread source."""
    # "Spreads: Smogon chaos stats, Reg M-C, Nov 2026, 1630+ cutoff."
    line = source_line({**ds, "regulation_mismatch": False}).replace("Source:", "Spreads:", 1)
    if ds["regulation_mismatch"]:
        req, got = reg_label(src.regulation), reg_label(ds["regulation"])
        line = line[:-1] + f" ({req} has no Smogon stats yet; spreads are from {got} and may differ)."
        note = (
            f"Spreads are from {got} Smogon chaos stats ({req} has none yet), so they and their "
            f"usage rates may differ; usage, items, abilities, moves and natures come from Limitless {req} lists."
        )
    else:
        note = "Spreads are from Smogon chaos stats; everything else comes from Limitless lists."
    return line, note


async def fill_spreads_from_chaos(
    smogon: Any,
    src: MetaSource,
    pokemon_name: str,
    result: dict[str, Any],
    key: str,
    limit: int = 10,
    rating: Optional[int] = None,
) -> dict[str, Any]:
    """Fill a Limitless answer's empty spreads, best same-regulation source first.

    Limitless lists carry no Stat Points. Order: 1) Pikalytics in-game ladder
    top spread for the same regulation; 2) the newest older regulation's
    Smogon chaos spreads (``regulation_mismatch`` true). Every spread keeps
    ``source`` and ``regulation``; ``spreads_data_source`` is the first
    source used and ``spreads_data_sources`` lists all. Usage, items, moves and
    the top-level source stay Limitless. Never raises: on any miss the empty
    list and the honest note stay.
    """
    if src.kind != "limitless" or result.get(key):
        return result
    pika = await pikalytics_spread(src, pokemon_name)
    chaos = await _chaos_spreads(smogon, src, pokemon_name, limit, rating)
    sources: list[dict[str, Any]] = []
    spreads: list[dict[str, Any]] = []
    lines: list[str] = []
    notes: list[str] = []
    warnings: list[str] = []
    if pika:
        spreads.append(pika["spread"])
        sources.append(pika["data_source"])
        lines.append(pikalytics_line(pika["data_source"]))
        notes.append(
            f"The first spread is Pikalytics' top {reg_label(src.regulation)} in-game ladder spread "
            f"(captured {pika['data_source'].get('captured') or pika['data_source'].get('data_updated')}); "
            "its nature is the separate top-nature share, so the pairing is not observed."
        )
    if chaos:
        chaos_spreads, ds = chaos
        spreads.extend(chaos_spreads[: max(0, limit - len(spreads))])
        sources.append(ds)
        line, note = _chaos_line(src, ds)
        lines.append(line)
        notes.append(note if not pika else note.replace("Spreads are from", "Later spreads are from", 1))
        if ds["regulation_mismatch"]:
            warnings.append(
                f"{'Later spreads' if pika else 'Spreads'} come from {reg_label(ds['regulation'])} "
                f"Smogon stats, not {reg_label(src.regulation)}."
            )
    if not spreads:
        return result
    result[key] = spreads
    result["spreads_data_source"] = sources[0]
    result["spreads_data_sources"] = sources
    result["spreads_source_line"] = " ".join(lines)
    result["spreads_note"] = " ".join(notes)
    result["warnings"] = list(dict.fromkeys([*(result.get("warnings") or []), *warnings]))
    return result


def limitless_teammates(src: MetaSource, pokemon: str, limit: int) -> Optional[dict[str, Any]]:
    usage, name = _summary(src, pokemon)
    if name["did_you_mean"]:
        return ambiguous_name(src, pokemon, name["did_you_mean"])
    if usage is None:
        return None
    return src.attach(_with_resolution({
        "pokemon": usage["name"],
        "suggested_teammates": [
            {"name": k, "usage_with": v} for k, v in list(usage["teammates"].items())[:limit]
        ],
        "sample": usage["sample"],
        "warnings": usage["warnings"],
    }, name))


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
    name = lt.resolve_query(snap, pokemon)
    teams = lt.teams_with(snap, name["query"])
    total = len(snap.get("lists") or [])
    if not teams:
        return src.attach(error_response(
            ErrorCodes.POKEMON_NOT_FOUND,
            f"No {code} team lists in the last {snap.get('days', days)} days include {pokemon}.",
            suggestions=["Check the spelling (e.g. 'Mega Tatsugiri', 'Hisuian Arcanine')", "Try days=30"],
            appearances=0,
            total_lists=total,
        ))
    summary = lt.species_summary(snap, name["query"]) or {}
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
    if name["resolved_from"]:
        result["resolved_from"] = name["resolved_from"]
    if name["did_you_mean"]:
        result["did_you_mean"] = name["did_you_mean"]
    return src.attach(result)


async def usage_spreads(
    smogon: Any,
    pokemon_names: list[str],
    rating: Optional[int] = None,
    custom: Optional[dict[str, dict[str, Any]]] = None,
) -> dict[str, Optional[dict[str, Any]]]:
    """Top usage spread per Pokemon for a calc, by the ``get_common_sets`` lookup. Never raises.

    Limitless regulation: Pikalytics same-regulation ladder spread, then the
    nearest Smogon chaos spread (``fill_spreads_from_chaos``). Otherwise, or
    when that finds nothing, the session's Smogon chaos top spread with its
    item and ability. Each spread carries ``source``; None means no source has one.

    ``custom`` (normalized name -> spread) replaces the lookup for those names.
    A spread with no item or ability (custom, Pikalytics) takes the top usage
    one: Limitless team lists, else Smogon chaos.
    """
    import asyncio

    from ..utils.normalize import normalize_pokemon_name
    from .smogon_helpers import get_common_spread

    src = None
    if smogon is not None:
        try:
            src = await resolve_meta_source(smogon, str(smogon.requested_regulation()), rating=rating)
        except Exception:  # noqa: BLE001 - a spread source must never break the calc
            src = None

    async def one(name: str) -> Optional[dict[str, Any]]:
        chosen = (custom or {}).get(normalize_pokemon_name(name))
        if chosen is None and src is not None and src.kind == "limitless":
            lookup = resolve_name(src, name)["query"]
            found = await fill_spreads_from_chaos(
                smogon, src, lookup, {"top_spreads": []}, "top_spreads", limit=1, rating=rating
            )
            if found["top_spreads"]:
                chosen = found["top_spreads"][0]
        if chosen is None:
            spread = await get_common_spread(smogon, name)
            return {**spread, "source": "smogon_chaos"} if spread else None
        if chosen.get("item") and chosen.get("ability"):
            return chosen
        summary = _summary(src, name)[0] if src is not None and src.kind == "limitless" else None
        top: dict[str, Any]
        if summary:
            top = {
                "item": next(iter(summary["items"]), None),
                # Lists record a Mega's base ability; a Mega-named defender battles with the Mega one.
                "ability": get_mega_ability(name) or next(iter(summary["abilities"]), None),
            }
        else:
            top = await get_common_spread(smogon, name) or {}
        return {
            **chosen,
            "item": chosen.get("item") or top.get("item"),
            "ability": chosen.get("ability") or top.get("ability"),
        }

    return dict(zip(pokemon_names, await asyncio.gather(*[one(n) for n in pokemon_names])))
