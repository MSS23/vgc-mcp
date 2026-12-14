"""Limitless VGC tournament data (public API, no key).

Docs: https://docs.limitlesstcg.com/developer and
https://docs.limitlesstcg.com/developer/tournaments

Only two endpoints are used:

- ``GET /tournaments?game=VGC&limit=100`` lists recent events.
- ``GET /tournaments/{id}/standings`` gives placings plus each player's team
  list (``decklist``: ``{id, name, item, ability, attacks[], nature, tera}``).

Team lists carry no EVs or Stat Points, so anything built from them that needs
a spread must say the spread is assumed.

New regulations are often tagged ``CUSTOM`` or the previous reg's format id on
Limitless, so events are picked by name (``M-D`` for ``reg_md_champs``), dated
inside the regulation's window. One refresh costs at most 1 + ``MAX_EVENTS``
requests; results are cached per (regulation, days) in memory for 30-60
minutes, refreshed once for concurrent callers, and served stale (labelled) if
a refresh fails. A sliding-window limiter keeps the process under the API's
"50-in-5min" limit, and a 429 or ``r=0`` header stops fetching until it resets.
"""

from __future__ import annotations

import asyncio
import os
import re
import time
import unicodedata
from collections import Counter, OrderedDict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Optional

import httpx

from ..config import logger
from ..data_source import LIMITLESS_API

USER_AGENT = "VGC-MCP-Server"
MAX_EVENTS = 10
MIN_PLAYERS = 8
TOP_CUT = 8  # standings carry no cut size without /details; 8 is the common cut
DEFAULT_DAYS = 7
MAX_DAYS = 30
RATE_LIMIT_REQUESTS = 40
RATE_LIMIT_WINDOW_S = 300.0
TTL_DEFAULT_S = 2700
TTL_MIN_S, TTL_MAX_S = 1800, 3600
MAX_CACHE_ENTRIES = 4  # (regulation, days) snapshots kept; ~1 MB each at 500 lists
ANECDOTAL_BELOW = 5
EVENT_URL = "https://play.limitlesstcg.com/tournament/{id}/standings"

# Official Limitless format ids. Regs without one (M-D so far) match by name only.
LIMITLESS_FORMAT_IDS = {
    "reg_ma_champs": "M-A",
    "reg_mb_champs": "M-B",
    "reg_mc_champs": "M-C",
}

_NO_RESTRICTION = re.compile(r"no\s*restriction", re.IGNORECASE)
_REGIONAL = {"hisuian": "hisui", "alolan": "alola", "galarian": "galar", "paldean": "paldea"}
_NAME_OVERRIDES = {"eternal-flower-floette": "floette-eternal"}


class LimitlessError(Exception):
    """Limitless data could not be fetched and nothing is cached."""


def ttl_seconds() -> int:
    """Cache TTL from ``VGC_LIMITLESS_TTL_SECONDS``, clamped to 30-60 minutes."""
    try:
        value = int(os.environ.get("VGC_LIMITLESS_TTL_SECONDS", TTL_DEFAULT_S))
    except ValueError:
        value = TTL_DEFAULT_S
    return max(TTL_MIN_S, min(TTL_MAX_S, value))


def _fold(text: str) -> str:
    """NFKC-fold so styled names ("𝗠-𝐃") read as plain text ("M-D")."""
    return unicodedata.normalize("NFKC", text or "")


def name_pattern(regulation: str) -> Optional[re.Pattern[str]]:
    """Event-name regex for a reg code: reg_md_champs -> r"\\bM-?D\\b", reg_f -> "Reg F"."""
    m = re.fullmatch(r"reg_m([a-z])_champs", regulation or "")
    if m:
        return re.compile(rf"\bM-?{m.group(1)}\b", re.IGNORECASE)
    m = re.fullmatch(r"reg_([a-z])", regulation or "")
    if m:
        return re.compile(rf"\bReg(?:ulation)?\.?\s*{m.group(1)}\b", re.IGNORECASE)
    return None


def event_matches(event: dict[str, Any], regulation: str, all_codes: list[str]) -> bool:
    """True if a tournament belongs to ``regulation`` (name first, then format id).

    A format-id match is dropped when the name names a different regulation, so
    an M-D event mislabelled ``M-C`` counts for M-D, not M-C.
    """
    name = _fold(str(event.get("name") or ""))
    if _NO_RESTRICTION.search(name):
        return False
    own = name_pattern(regulation)
    if own and own.search(name):
        return True
    fmt_id = LIMITLESS_FORMAT_IDS.get(regulation)
    if not fmt_id or event.get("format") != fmt_id:
        return False
    for other in all_codes:
        pat = name_pattern(other) if other != regulation else None
        if pat and pat.search(name):
            return False
    return True


def _parse_iso(value: Optional[str]) -> Optional[datetime]:
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed if parsed.tzinfo else parsed.replace(tzinfo=timezone.utc)


def select_events(
    tournaments: list[dict[str, Any]],
    regulation: str,
    start_date: Optional[str],
    all_codes: list[str],
    days: int = DEFAULT_DAYS,
    now: Optional[datetime] = None,
) -> list[dict[str, Any]]:
    """Largest ``MAX_EVENTS`` events of ``regulation`` in the last ``days`` days."""
    now = now or datetime.now(timezone.utc)
    floor = now - timedelta(days=max(1, min(MAX_DAYS, days)))
    reg_start = _parse_iso(start_date)
    if reg_start and reg_start > floor:
        floor = reg_start
    picked = []
    for t in tournaments:
        when = _parse_iso(t.get("date"))
        if when is None or not floor <= when <= now:
            continue
        if int(t.get("players") or 0) < MIN_PLAYERS:
            continue
        if event_matches(t, regulation, all_codes):
            picked.append(t)
    picked.sort(key=lambda t: int(t.get("players") or 0), reverse=True)
    return picked[:MAX_EVENTS]


# ---------- Species, items, Megas ----------


def _species_table() -> set[str]:
    from ..data.abilities import _table

    return set(_table())


def _slug(text: str) -> str:
    s = _fold(text).replace("♀", " f").replace("♂", " m").lower()
    s = re.sub(r"[.'’:]", "", s)
    return re.sub(r"[\s_]+", "-", s.strip()).strip("-")


def _parse_display_name(name: str) -> str:
    """'Hisuian Arcanine' -> 'arcanine-hisui', 'Tatsugiri Stretchy Form' -> 'tatsugiri-stretchy'."""
    slug = _slug(name)
    if slug in _NAME_OVERRIDES:
        return _NAME_OVERRIDES[slug]
    slug = re.sub(r"-(forme?|style|mode)$", "", slug)
    head, _, rest = slug.partition("-")
    if head in _REGIONAL and rest:
        return f"{rest}-{_REGIONAL[head]}"
    return slug


def canonical_species(mon_id: Optional[str], name: Optional[str]) -> str:
    """Server species id for a Limitless team-list entry."""
    from .pokeapi import POKEAPI_FORM_ALIASES

    table = _species_table()
    parsed = _parse_display_name(name or "") if name else ""
    raw = _slug(mon_id or "")
    for cand in (parsed, raw, POKEAPI_FORM_ALIASES.get(raw, ""), POKEAPI_FORM_ALIASES.get(parsed, "")):
        if cand and cand in table:
            return cand
    return raw or parsed


def mega_info(species: str, item: Optional[str]) -> Optional[tuple[str, str]]:
    """(display, id) when ``item`` is this species' Mega Stone, else None.

    Handles X/Y/Z stones ("Garchompite Z" -> "Mega Garchomp Z") and never
    treats Eviolite and other '-ite' items as stones.
    """
    from ..calc.mega_evolution import MEGA_STONE_SPECIES, _norm_item, is_mega_stone

    if not item or not is_mega_stone(item):
        return None
    stone = _norm_item(item)
    suffix = stone[-2:] if stone[-2:] in ("-x", "-y", "-z") else ""
    stem = stone[: -len(suffix)] if suffix else stone
    root = species.split("-")[0]
    stone_species = MEGA_STONE_SPECIES.get(stem, root)
    if stone_species != root:
        return None
    table = _species_table()
    mega_id = next(
        (c for c in (f"{species}-mega{suffix}", f"{root}-mega{suffix}") if c in table),
        f"{root}-mega{suffix}",
    )
    display = f"Mega {root.replace('-', ' ').title()}" + (f" {suffix[-1].upper()}" if suffix else "")
    return display, mega_id


def _title(text: Optional[str]) -> Optional[str]:
    if not text:
        return None
    return " ".join(w[:1].upper() + w[1:] for w in str(text).split())


def compact_mon(raw: dict[str, Any]) -> dict[str, Any]:
    """Trimmed, normalized team-list entry kept in the cache."""
    species = canonical_species(raw.get("id"), raw.get("name"))
    mega = mega_info(species, raw.get("item"))
    return {
        "species": species,
        "name": _fold(str(raw.get("name") or species)),
        "mega": mega[0] if mega else None,
        "mega_id": mega[1] if mega else None,
        "item": _title(raw.get("item")),
        "ability": _title(raw.get("ability")),
        "nature": _title(raw.get("nature")),
        "moves": [_title(m) for m in (raw.get("attacks") or []) if m][:4],
    }


def entry_key(mon: dict[str, Any]) -> str:
    """Usage key: Megas count separately ("Mega Garchomp Z")."""
    return str(mon["mega"] or mon["name"])


# ---------- Rate limiting ----------


class _RateLimiter:
    """Sliding window: at most ``limit`` requests per ``window`` seconds."""

    def __init__(self, limit: int, window: float, clock: Callable[[], float]):
        self.limit, self.window, self.clock = limit, window, clock
        self.sent: deque[float] = deque()
        self.blocked_until = 0.0

    def try_acquire(self) -> bool:
        now = self.clock()
        if now < self.blocked_until:
            return False
        while self.sent and now - self.sent[0] >= self.window:
            self.sent.popleft()
        if len(self.sent) >= self.limit:
            return False
        self.sent.append(now)
        return True

    def note_response(self, response: httpx.Response) -> None:
        header = response.headers.get("ratelimit", "")
        reset = re.search(r"\bt=(\d+)", header)
        wait = float(reset.group(1)) if reset else 60.0
        if response.status_code == 429:
            retry = response.headers.get("retry-after", "")
            self.blocked_until = self.clock() + (float(retry) if retry.isdigit() else wait)
            return
        remaining = re.search(r"\br=(\d+)", header)
        if remaining and int(remaining.group(1)) == 0:
            self.blocked_until = self.clock() + wait


class _RateLimitStopError(Exception):
    """Rate limit reached mid-refresh; keep what was fetched."""


# ---------- Client ----------


class LimitlessClient:
    """Cached, rate-limited reader for Limitless VGC tournaments."""

    def __init__(
        self,
        base_url: str = LIMITLESS_API,
        *,
        transport: Optional[httpx.AsyncBaseTransport] = None,
        clock: Callable[[], float] = time.monotonic,
        ttl: Optional[int] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._transport = transport
        self._clock = clock
        self._ttl = ttl
        self._limiter = _RateLimiter(RATE_LIMIT_REQUESTS, RATE_LIMIT_WINDOW_S, clock)
        self._cache: OrderedDict[tuple[str, int], tuple[float, dict[str, Any]]] = OrderedDict()
        self._locks: dict[tuple[str, int], asyncio.Lock] = {}
        self.requests_made = 0

    @property
    def ttl(self) -> int:
        return self._ttl if self._ttl is not None else ttl_seconds()

    async def _get(self, client: httpx.AsyncClient, path: str, **params: Any) -> Any:
        if not self._limiter.try_acquire():
            raise _RateLimitStopError()
        self.requests_made += 1
        response = await client.get(f"{self.base_url}{path}", params=params or None)
        self._limiter.note_response(response)
        if response.status_code == 429:
            raise _RateLimitStopError()
        response.raise_for_status()
        return response.json()

    async def get_snapshot(self, regulation: str, days: int = DEFAULT_DAYS) -> dict[str, Any]:
        """Events + trimmed team lists for ``regulation`` over the last ``days`` days.

        Cached; concurrent callers share one refresh. On a failed refresh the
        last good snapshot comes back with ``stale: True``. Raises
        LimitlessError only when there is nothing cached to serve.
        """
        days = max(1, min(MAX_DAYS, int(days)))
        key = (regulation, days)
        cached = self._cache.get(key)
        if cached and self._clock() - cached[0] < self.ttl:
            self._cache.move_to_end(key)
            return self._view(cached, stale=False)
        lock = self._locks.setdefault(key, asyncio.Lock())
        async with lock:
            cached = self._cache.get(key)
            if cached and self._clock() - cached[0] < self.ttl:
                return self._view(cached, stale=False)
            try:
                snapshot = await self._refresh(regulation, days)
            except Exception as e:  # noqa: BLE001 - serve stale data on any failure
                logger.warning("Limitless refresh failed for %s: %s", regulation, e)
                if cached:
                    return self._view(cached, stale=True)
                raise LimitlessError(f"Limitless API unavailable: {e}") from e
            entry = (self._clock(), snapshot)
            self._store(key, entry)
            return self._view(entry, stale=False)

    def _store(self, key: tuple[str, int], entry: tuple[float, dict[str, Any]]) -> None:
        """LRU of MAX_CACHE_ENTRIES snapshots, so memory stays bounded on a 512 MB host."""
        self._cache[key] = entry
        self._cache.move_to_end(key)
        while len(self._cache) > MAX_CACHE_ENTRIES:
            old, _ = self._cache.popitem(last=False)
            lock = self._locks.get(old)
            if lock is not None and not lock.locked():
                del self._locks[old]

    def _view(self, entry: tuple[float, dict[str, Any]], stale: bool) -> dict[str, Any]:
        view = dict(entry[1])
        view["cache_age_seconds"] = int(self._clock() - entry[0])
        view["stale"] = stale
        return view

    async def _refresh(self, regulation: str, days: int) -> dict[str, Any]:
        from ..rules.regulation_loader import get_regulation_config

        cfg = get_regulation_config()
        start = (cfg.get_regulation(regulation) or {}).get("start_date")
        warnings: list[str] = []
        async with httpx.AsyncClient(
            timeout=httpx.Timeout(10.0),
            headers={"User-Agent": USER_AGENT},
            transport=self._transport,
            follow_redirects=True,
        ) as client:
            try:
                tournaments = await self._get(client, "/tournaments", game="VGC", limit=100)
            except _RateLimitStopError:
                raise LimitlessError("Limitless rate limit reached") from None
            if not isinstance(tournaments, list):
                raise LimitlessError("Unexpected /tournaments payload")
            chosen = select_events(tournaments, regulation, start, cfg.list_regulation_codes(), days)
            events: list[dict[str, Any]] = []
            lists: list[dict[str, Any]] = []
            failed = 0
            for t in chosen:
                try:
                    standings = await self._get(client, f"/tournaments/{t['id']}/standings")
                except _RateLimitStopError:
                    warnings.append("Limitless rate limit reached; some events were skipped.")
                    failed += 1
                    break
                except (httpx.HTTPError, ValueError) as e:
                    logger.warning("Limitless standings failed for %s: %s", t.get("id"), e)
                    failed += 1
                    continue
                kept = _trim_standings(standings, len(events))
                if not kept:
                    continue  # no team lists published
                events.append({
                    "id": t["id"],
                    "name": _fold(str(t.get("name") or "")),
                    "date": t.get("date"),
                    "players": int(t.get("players") or 0),
                    "url": EVENT_URL.format(id=t["id"]),
                })
                lists.extend(kept)
            if failed and not lists:
                # Errors, not a genuine "no lists": never replace a good cache with an empty one.
                raise LimitlessError(f"{failed} standings request(s) failed and none succeeded")
        return {
            "regulation": regulation,
            "days": days,
            "fetched_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "events": events,
            "lists": lists,
            "warnings": warnings,
        }


def _trim_standings(standings: Any, event_index: int) -> list[dict[str, Any]]:
    if not isinstance(standings, list):
        return []
    kept = []
    for row in standings:
        deck = row.get("decklist") if isinstance(row, dict) else None
        if isinstance(deck, dict):  # tolerate {"pokemon": [...]} shapes
            deck = next((v for v in deck.values() if isinstance(v, list)), None)
        if not isinstance(deck, list) or not deck:
            continue
        rec = row.get("record") or {}
        placing = row.get("placing")
        kept.append({
            "event": event_index,
            "player": _fold(str(row.get("name") or row.get("player") or "")),
            "placing": placing,
            "record": f"{rec.get('wins', 0)}-{rec.get('losses', 0)}-{rec.get('ties', 0)}",
            "top_cut": isinstance(placing, int) and placing <= TOP_CUT,
            "mons": [compact_mon(m) for m in deck if isinstance(m, dict)][:6],
        })
    return kept


_default_client: Optional[LimitlessClient] = None


def get_limitless_client() -> LimitlessClient:
    """Process-wide client, so the cache and rate limit are shared."""
    global _default_client
    if _default_client is None:
        _default_client = LimitlessClient()
    return _default_client


def set_limitless_client(client: Optional[LimitlessClient]) -> None:
    """Swap the process-wide client (tests)."""
    global _default_client
    _default_client = client


# ---------- Aggregation ----------


def _pct(count: int, total: int) -> float:
    return round(count / total * 100, 1) if total else 0.0


def _top(counter: Counter[str], total: int, n: int) -> list[dict[str, Any]]:
    return [{"name": k, "usage": _pct(v, total), "count": v} for k, v in counter.most_common(n)]


def usage_rows(snapshot: dict[str, Any]) -> list[dict[str, Any]]:
    """Every species (Megas separate), by share of team lists."""
    lists = snapshot.get("lists") or []
    total = len(lists)
    cut_total = sum(1 for t in lists if t["top_cut"])
    seen: Counter[str] = Counter()
    cut: Counter[str] = Counter()
    ids: dict[str, str] = {}
    for team in lists:
        for key in {entry_key(m) for m in team["mons"]}:
            seen[key] += 1
            cut[key] += team["top_cut"]
        for m in team["mons"]:
            ids.setdefault(entry_key(m), m["mega_id"] or m["species"])
    return [
        {
            "species": k,
            "id": ids[k],
            "usage_pct": _pct(v, total),
            "top_cut_pct": _pct(cut[k], cut_total),
            "count": v,
        }
        for k, v in seen.most_common()
    ]


def _query_keys(query: str) -> tuple[str, bool, str]:
    """(normalized query, is_mega, mega suffix)."""
    from ..utils.normalize import reorder_mega_prefix

    q = reorder_mega_prefix(_slug(query))
    is_mega = "-mega" in q
    suffix = q[-2:] if is_mega and q[-2:] in ("-x", "-y", "-z") else ""
    return q, is_mega, suffix


def mon_matches(mon: dict[str, Any], query: str, include_megas: bool = True) -> bool:
    """Mega-aware species match: "Mega Tatsugiri" matches any Tatsugiri holding its stone.

    ``include_megas=False`` keeps a plain query ("Garchomp") off Mega entries,
    matching how usage rows count Megas separately.
    """
    q, is_mega, suffix = _query_keys(query)
    species = mon["species"]
    root = species.split("-")[0]
    if is_mega:
        if not mon["mega_id"]:
            return False
        q_root = q.split("-mega")[0].split("-")[0]
        return q_root == root and str(mon["mega_id"]).endswith(f"mega{suffix}")
    if mon["mega"] and not include_megas:
        return False
    return q in (species, root, _slug(mon["name"]), _parse_display_name(mon["name"]))


def resolve_query(snapshot: dict[str, Any], query: str) -> dict[str, Any]:
    """Map a user name onto the entry the lists actually hold.

    Returns ``{"query", "resolved_from", "did_you_mean", "species", "mega_id"}``.
    "Floette" / "Floette-Eternal" resolve to "Mega Floette" when every Floette
    in the sample holds Floettite; "Raichu-Mega-Y" and "Mega Raichu Y" are the
    same entry. A plain name with an exact plain entry stays plain; one that
    only matches several Megas returns them in ``did_you_mean``.
    """
    mons = [m for team in snapshot.get("lists") or [] for m in team["mons"]]
    q, is_mega, _ = _query_keys(query)
    exact = next((m for m in mons if mon_matches(m, query, include_megas=False)), None)
    if exact is not None:
        return {"query": query, "resolved_from": None, "did_you_mean": [],
                "species": exact["species"], "mega_id": exact["mega_id"] if is_mega else None}
    if is_mega:
        root = q.split("-mega")[0].split("-")[0]
        hits = [m for m in mons if m["mega_id"] and m["species"].split("-")[0] == root]
    else:
        hits = [m for m in mons if mon_matches(m, query)]
    keys = list(dict.fromkeys(entry_key(m) for m in hits))
    if len(keys) == 1:
        first = hits[0]
        same = keys[0] == query or _query_keys(keys[0])[0] == q
        return {"query": keys[0], "resolved_from": None if same else query, "did_you_mean": [],
                "species": first["species"], "mega_id": first["mega_id"]}
    return {"query": query, "resolved_from": None, "did_you_mean": keys[:5], "species": None, "mega_id": None}


def species_summary(snapshot: dict[str, Any], pokemon: str) -> Optional[dict[str, Any]]:
    """Per-species usage built from team lists, or None if never seen."""
    lists = snapshot.get("lists") or []
    total = len(lists)
    cut_total = sum(1 for t in lists if t["top_cut"])
    items: Counter[str] = Counter()
    abilities: Counter[str] = Counter()
    natures: Counter[str] = Counter()
    moves: Counter[str] = Counter()
    mates: Counter[str] = Counter()
    hits = cut_hits = 0
    label = None
    for team in lists:
        mon = next((m for m in team["mons"] if mon_matches(m, pokemon, include_megas=False)), None)
        if mon is None:
            continue
        hits += 1
        cut_hits += team["top_cut"]
        label = label or (mon["mega"] if _query_keys(pokemon)[1] else mon["name"])
        for counter, value in ((items, mon["item"]), (abilities, mon["ability"]), (natures, mon["nature"])):
            if value:
                counter[value] += 1
        moves.update(set(mon["moves"]))
        mates.update({entry_key(m) for m in team["mons"] if m is not mon})
    if not hits:
        return None
    result: dict[str, Any] = {
        "name": label,
        "usage_percent": _pct(hits, total),
        "top_cut_percent": _pct(cut_hits, cut_total),
        "items": {d["name"]: d["usage"] for d in _top(items, hits, 10)},
        "abilities": {d["name"]: d["usage"] for d in _top(abilities, hits, 5)},
        "natures": {d["name"]: d["usage"] for d in _top(natures, hits, 6)},
        "moves": {d["name"]: d["usage"] for d in _top(moves, hits, 12)},
        "teammates": {d["name"]: d["usage"] for d in _top(mates, hits, 15)},
        "spreads": [],
        "spreads_note": "Limitless team lists have no Stat Points.",
        "tera_types": {},
        "sample": {"appearances": hits, "lists": total, "top_cut_appearances": cut_hits},
        "warnings": [],
    }
    if hits < ANECDOTAL_BELOW:
        result["warnings"].append(anecdotal_warning(hits))
    return result


def anecdotal_warning(count: int) -> str:
    return f"Only {count} team list{'s' if count != 1 else ''}; treat these numbers as anecdotal."


def meta_counts(snapshot: dict[str, Any], n: int = 10) -> dict[str, list[dict[str, Any]]]:
    """Top items, abilities and moves across every Pokemon entry (share of entries)."""
    items: Counter[str] = Counter()
    abilities: Counter[str] = Counter()
    moves: Counter[str] = Counter()
    entries = 0
    for team in snapshot.get("lists") or []:
        for mon in team["mons"]:
            entries += 1
            if mon["item"]:
                items[mon["item"]] += 1
            if mon["ability"]:
                abilities[mon["ability"]] += 1
            moves.update(set(mon["moves"]))
    return {
        "items": _top(items, entries, n),
        "abilities": _top(abilities, entries, n),
        "moves": _top(moves, entries, n),
    }


def team_paste(team: dict[str, Any]) -> str:
    """Showdown paste of a team list: Level 50, no EV/SP lines, no Tera line."""
    from ..formats.showdown import format_showdown_species

    blocks = []
    for mon in team["mons"]:
        head = format_showdown_species(mon["species"])
        lines = [f"{head} @ {mon['item']}" if mon["item"] else head]
        if mon["ability"]:
            lines.append(f"Ability: {mon['ability']}")
        lines.append("Level: 50")
        if mon["nature"]:
            lines.append(f"{mon['nature']} Nature")
        lines.extend(f"- {m}" for m in mon["moves"])
        blocks.append("\n".join(lines))
    return "\n\n".join(blocks)


def team_entry(snapshot: dict[str, Any], team: dict[str, Any], paste: bool = True) -> dict[str, Any]:
    event = snapshot["events"][team["event"]]
    entry = {
        "player": team["player"],
        "event": event["name"],
        "event_url": event["url"],
        "event_players": event["players"],
        "date": (event.get("date") or "")[:10],
        "placing": team["placing"],
        "record": team["record"],
        "species": [entry_key(m) for m in team["mons"]],
    }
    if paste:
        entry["paste"] = team_paste(team)
    return entry


def _placing_key(snapshot: dict[str, Any], team: dict[str, Any]) -> tuple[int, int]:
    placing = team["placing"] if isinstance(team["placing"], int) else 10**6
    return placing, -snapshot["events"][team["event"]]["players"]


def teams_with(snapshot: dict[str, Any], pokemon: str) -> list[dict[str, Any]]:
    """Team lists containing ``pokemon``, best placing then biggest event first."""
    teams = [t for t in snapshot.get("lists") or [] if any(mon_matches(m, pokemon) for m in t["mons"])]
    return sorted(teams, key=lambda t: _placing_key(snapshot, t))


def standout_teams(snapshot: dict[str, Any], limit: int = 5) -> list[dict[str, Any]]:
    """Top placings across the sample (winners of the biggest events first)."""
    teams = sorted(snapshot.get("lists") or [], key=lambda t: _placing_key(snapshot, t))
    return [team_entry(snapshot, t) for t in teams[:limit]]


def banned_item_lists(snapshot: dict[str, Any], banned: set[str]) -> list[str]:
    """Players whose list holds a banned item (e.g. Throat Spray), as warnings."""
    from ..utils.normalize import normalize_item

    hits = []
    for team in snapshot.get("lists") or []:
        for mon in team["mons"]:
            if mon["item"] and normalize_item(mon["item"]) in banned:
                hits.append(f"{team['player']}: {mon['name']} @ {mon['item']}")
    return hits
