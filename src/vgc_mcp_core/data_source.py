"""The ``data_source`` block every usage, meta or spread output carries.

Two shapes, so a client (or the model) can always tell where numbers came from:

- ``smogon_chaos``: Smogon's monthly chaos file, with the regulation it belongs
  to, the regulation that was asked for, and ``regulation_mismatch`` when an
  older regulation's file had to stand in.
- ``limitless``: tournament team lists from the public Limitless API
  (https://docs.limitlesstcg.com/developer), with the events used.

``source_line`` turns either block into one short sentence for the chat.
"""

from __future__ import annotations

import re
from datetime import datetime
from typing import Any, Optional

LIMITLESS_API = "https://play.limitlesstcg.com/api"
SMOGON_STATS_BASE = "https://www.smogon.com/stats"


def reg_label(code: Optional[str]) -> str:
    """Short name for a regulation code: reg_md_champs -> "Reg M-D", reg_f -> "Reg F"."""
    if not code:
        return "unknown regulation"
    m = re.fullmatch(r"reg_m([a-z])_champs", code)
    if m:
        return f"Reg M-{m.group(1).upper()}"
    m = re.fullmatch(r"reg_([a-z])", code)
    if m:
        return f"Reg {m.group(1).upper()}"
    return code


def _month_label(month: Optional[str]) -> str:
    try:
        return datetime.strptime(month or "", "%Y-%m").strftime("%b %Y")
    except ValueError:
        return month or "unknown month"


def mismatch_warning(requested: Optional[str], used: Optional[str]) -> str:
    return f"{reg_label(requested)} has no Smogon stats yet; showing {reg_label(used)}."


def smogon_source(
    *,
    regulation: Optional[str],
    requested_regulation: Optional[str],
    format_name: Optional[str],
    month: Optional[str],
    rating: Optional[int],
) -> dict[str, Any]:
    """data_source block for a Smogon chaos file."""
    mismatch = bool(requested_regulation and regulation != requested_regulation)
    return {
        "type": "smogon_chaos",
        "regulation": regulation,
        "requested_regulation": requested_regulation,
        "regulation_mismatch": mismatch,
        "format": format_name,
        "month": month,
        "rating": rating,
        "url": f"{SMOGON_STATS_BASE}/{month}/chaos/{format_name}-{rating}.json",
    }


def limitless_source(snapshot: dict[str, Any], now: Optional[float] = None) -> dict[str, Any]:
    """data_source block for a Limitless snapshot (see LimitlessClient)."""
    events = snapshot.get("events") or []
    dates = sorted(e["date"][:10] for e in events if e.get("date"))
    age = snapshot.get("cache_age_seconds", 0)
    return {
        "type": "limitless",
        "regulation": snapshot.get("regulation"),
        "events": len(events),
        "lists": len(snapshot.get("lists") or []),
        "top_cut_lists": sum(1 for t in snapshot.get("lists") or [] if t.get("top_cut")),
        "date_range": {"start": dates[0] if dates else None, "end": dates[-1] if dates else None},
        "event_urls": [e["url"] for e in events],
        "fetched_at": snapshot.get("fetched_at"),
        "cache_age_seconds": int(age),
        "stale": bool(snapshot.get("stale")),
        "api": LIMITLESS_API,
    }


def _day_label(iso_date: Optional[str]) -> str:
    try:
        d = datetime.strptime(iso_date or "", "%Y-%m-%d")
    except ValueError:
        return iso_date or "?"
    return f"{d.day} {d.strftime('%b')}"


def source_line(ds: Optional[dict[str, Any]]) -> str:
    """One human sentence naming the source; says so when the regulation differs."""
    if not ds:
        return "Source: unknown."
    if ds.get("type") == "limitless":
        rng = ds.get("date_range") or {}
        start, end = rng.get("start"), rng.get("end")
        year = (end or start or "")[:4]
        span = _day_label(start) if start == end else f"{_day_label(start)}-{_day_label(end)}"
        events = ds.get("events", 0)
        line = (
            f"Source: Limitless VGC, {events} {reg_label(ds.get('regulation'))} "
            f"event{'s' if events != 1 else ''} ({ds.get('lists', 0)} team lists), {span} {year}."
        )
        if ds.get("stale"):
            line += " Cached data; the latest refresh failed."
        return line
    line = (
        f"Source: Smogon chaos stats, {reg_label(ds.get('regulation'))}, "
        f"{_month_label(ds.get('month'))}, {ds.get('rating')}+ cutoff."
    )
    if ds.get("regulation_mismatch"):
        line += " " + mismatch_warning(ds.get("requested_regulation"), ds.get("regulation"))
    return line
