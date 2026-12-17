"""Read-only Spread Lab snapshots. The result travels in the URL fragment only."""

from __future__ import annotations

import base64
import json
import secrets
import zlib
from functools import lru_cache
from importlib.resources import files
from typing import Any

from starlette.requests import Request
from starlette.responses import HTMLResponse, RedirectResponse

from vgc_mcp_core.formats.showdown import format_showdown_species

SHARE_PREFIX = "https://vgc-mcp.onrender.com/share#1."
MAX_URL = 1950
MAX_JSON = 16384
STATS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")


def _pct(value: float) -> str:
    return f"{value:.2f}".rstrip("0").rstrip(".") + "%"


def _details(row: dict[str, Any]) -> str:
    """Only share the relevant set and battle inputs. Never include source URLs."""
    parts = []
    source = row.get("source") or {}
    if source.get("month"):
        parts.append(" · ".join(str(source[k]) for k in ("format", "month", "rating") if source.get(k)))
    if source.get("kind") == "usage_components":
        parts.append("Set assembled from separate usage tables.")
    if row.get("opponent_showdown_paste"):
        parts.append(row["opponent_showdown_paste"])
    if row.get("damage"):
        parts.append(f"{row['move'].replace('-', ' ').title()} · {row['damage']} damage")
    conditions = [f"{k.replace('_', ' ')} {v}" for k, v in row.get("conditions", {}).items()
                  if v is not None and not (k == "special_attack_stage" and v == 0)]
    if conditions:
        parts.append(", ".join(conditions))
    effect = (source.get("intimidate") or {}).get("label")
    if effect:
        parts.append(effect)
    if row.get("outspeed_percent") is not None:
        parts.append("Weighted Speed tiers, ties excluded from wins.")
    return "\n".join(parts)


def _check(group: list[dict[str, Any]]) -> dict[str, Any]:
    row = group[0]
    opponents = " + ".join(format_showdown_species(r["opponent"]) for r in group)
    if row["kind"] == "outspeed":
        title = f"Outspeed {opponents}"
        if row.get("outspeed_percent") is not None:
            result = (f"{row['speed']} Speed · beats {_pct(row['outspeed_percent'])} · "
                      f"{_pct(row['tie_percent'])} tied · target {_pct(row['required_percentile'])}")
        else:
            result = f"{row['speed']} vs {row['opponent_speed']} Speed"
    else:
        if len(group) == 2:
            title = f"Survive {opponents} together"
        else:
            move = row["move"].replace("-", " ").title()
            title = f"KO {opponents} with {move}" if row["kind"] == "ko" else f"Survive {opponents} · {move}"
        pieces = [_pct(row["actual_probability"]), f"target {_pct(row['required_probability'])}"]
        if row.get("roll_pairs_total"):
            pieces.append(f"{row['roll_pairs_survived']}/{row['roll_pairs_total']} pairs lived")
        if row.get("prior_damage"):
            pieces.append(f"{row['prior_damage']} prior damage")
        if row.get("min_remaining_hp") is not None:
            pieces.append(f"{max(0, row['min_remaining_hp'])} HP at worst")
        result = " · ".join(pieces)
    return {"title": title, "result": result, "passed": row["passed"],
            "details": "\n\n".join(_details(r) for r in group)}


def share_fields(build: dict[str, Any], regulation: str | None = None) -> dict[str, str]:
    """Project one server-generated build onto a small, explicitly public schema."""
    groups: dict[object, list[dict[str, Any]]] = {}
    for i, row in enumerate(build["benchmarks"]):
        key = row.get("pair_id")
        groups.setdefault(key if key is not None else i, []).append(row)
    checks = [_check(group) for group in groups.values()]
    paste = build["showdown_paste"]
    label = (regulation or ("Champions" if "SPs:" in paste else "Mainline")).replace("_", " ")
    public = {"format": label, "paste": paste, "stats": [build["stats"][key] for key in STATS],
              "checks": checks}
    raw = json.dumps(public, ensure_ascii=False, separators=(",", ":")).encode()
    link = ""
    if len(raw) <= MAX_JSON:
        token = base64.urlsafe_b64encode(zlib.compress(raw)).decode().rstrip("=")
        if len(SHARE_PREFIX) + len(token) <= MAX_URL:
            link = SHARE_PREFIX + token

    # Use a single Discord code block. Keep complete results if verbose input
    # would push the optional matchup details over one message.
    summary = [f"VGC MCP · Spread Lab · {label}", paste]
    for check in checks:
        mark = "PASS" if check["passed"] else "MISS"
        summary.append(f"{mark}  {check['title']}\n{check['result']}")
    summary.append("Assumes both moves land. No random secondary effects or end-of-turn recovery."
                   if any(r.get("pair_id") for r in build["benchmarks"])
                   else "Odds assume attacks land. KO moves may be hypothetical.")
    full = [*summary, *(c["details"] for c in checks if c["details"])]
    text = "\n\n".join(full)
    if len(text.encode("utf-16-le")) > 3900:
        text = "\n\n".join(summary)
    if len(text.encode("utf-16-le")) > 3900:
        text = ""
    return {"share_url": link, "share_text": "```\n" + text.replace("`", "'") + "\n```" if text else ""}


@lru_cache(maxsize=1)
def _template() -> str:
    return files("vgc_mcp").joinpath("share.html").read_text(encoding="utf-8")


async def example_page(request: Request) -> RedirectResponse:
    """One published sample, independent of the live ladder and all user sessions."""
    raw = files("vgc_mcp").joinpath("example.json").read_text(encoding="utf-8")
    compact = json.dumps(json.loads(raw), ensure_ascii=False, separators=(",", ":")).encode()
    token = base64.urlsafe_b64encode(zlib.compress(compact)).decode().rstrip("=")
    return RedirectResponse("/share#1." + token, headers={"Referrer-Policy": "no-referrer"})


async def share_page(request: Request) -> HTMLResponse:
    """Static viewer. Request parameters, sessions and cookies are never used."""
    nonce = secrets.token_urlsafe(24)
    return HTMLResponse(_template().replace("__NONCE__", nonce), headers={
        "Content-Security-Policy": (
            f"default-src 'none'; script-src 'nonce-{nonce}'; style-src 'nonce-{nonce}'; "
            "base-uri 'none'; frame-ancestors 'none'; form-action 'none'"
        ),
        "Referrer-Policy": "no-referrer",
        "X-Content-Type-Options": "nosniff",
        "Cache-Control": "no-store",
    })
