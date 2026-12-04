"""Limitless client: event filter, Megas, aggregation, cache, rate limit, stale data.

All HTTP goes through httpx.MockTransport; nothing reaches the network.
"""

import asyncio
import json
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from vgc_mcp_core.api import limitless as lt
from vgc_mcp_core.rules.regulation_loader import get_regulation_config

CODES = get_regulation_config().list_regulation_codes()
NOW = datetime(2026, 12, 4, 12, tzinfo=timezone.utc)
MD_START = "2026-12-02T02:00:00Z"


def _event(name, fmt="CUSTOM", players=40, days_ago=1.0, eid=None, now=NOW):
    date = (now - timedelta(days=days_ago)).isoformat().replace("+00:00", "Z")
    return {"id": eid or name[:12], "name": name, "format": fmt, "players": players, "date": date, "game": "VGC"}


def _mon(mid, name, item, ability="Intimidate", nature="Adamant", moves=("Fake Out", "Protect")):
    return {"id": mid, "name": name, "item": item, "ability": ability, "attacks": list(moves), "nature": nature, "tera": None}


class TestEventFilter:
    def test_md_by_name_including_custom_and_mislabelled_mc(self):
        events = [
            _event("Tenki's Cart Weekly #129 - Reg M-D"),
            _event("London Corviknights VGC Weekly Tour 24! (Reg M-D)", fmt="M-C"),
            _event("𝗡𝗲𝗺𝗲 𝗪𝗲𝗲𝗸𝗹𝘆 𝗠-𝐃 𝗧𝗼𝘂𝗿 #78"),  # styled Unicode
            _event("Sitrus-Series|Champions-MD|#85"),
            _event("Off Meta Fight Club #13 (No restrictions) M-D", fmt="M-C"),
            _event("Pre-Vegas Reg MC #2", fmt="M-C"),
            _event("Mons at Noon - #1"),
        ]
        names = [e["name"] for e in lt.select_events(events, "reg_md_champs", MD_START, CODES, now=NOW)]
        assert len(names) == 4
        assert not any("No restrictions" in n or "Pre-Vegas" in n or "Noon" in n for n in names)

    def test_mc_accepts_format_id_but_not_md_names(self):
        events = [
            _event("Pre-Vegas Reg MC #2", fmt="M-C"),
            _event("Plain weekly", fmt="M-C"),
            _event("London Weekly (Reg M-D)", fmt="M-C"),
        ]
        names = {e["name"] for e in lt.select_events(events, "reg_mc_champs", "2026-09-09T02:00:00Z", CODES, now=NOW)}
        assert names == {"Pre-Vegas Reg MC #2", "Plain weekly"}

    def test_dates_players_and_cap(self):
        events = [
            _event("Before start M-D", days_ago=3),  # 2026-12-01, before M-D started
            _event("Tiny M-D", players=7),
            _event("Old M-D", days_ago=10),
            _event("Future M-D", days_ago=-1),
        ] + [_event(f"Weekly M-D #{i}", players=10 + i, eid=str(i)) for i in range(12)]
        picked = lt.select_events(events, "reg_md_champs", MD_START, CODES, days=30, now=NOW)
        assert len(picked) == lt.MAX_EVENTS
        assert [e["players"] for e in picked] == sorted((e["players"] for e in picked), reverse=True)
        assert all(e["name"].startswith("Weekly") for e in picked)

    def test_name_pattern_is_derived_from_the_code(self):
        assert lt.name_pattern("reg_md_champs").search("REG MD")
        assert lt.name_pattern("reg_mc_champs").search("Reg M-C")
        assert not lt.name_pattern("reg_mc_champs").search("Reg M-D")
        assert lt.name_pattern("reg_f").search("Regulation F throwback")


class TestSpeciesAndMegas:
    @pytest.mark.parametrize(
        ("species", "item", "expected"),
        [
            ("garchomp", "Garchompite Z", ("Mega Garchomp Z", "garchomp-mega-z")),
            ("raichu", "Raichunite Y", ("Mega Raichu Y", "raichu-mega-y")),
            ("charizard", "Charizardite X", ("Mega Charizard X", "charizard-mega-x")),
            ("tatsugiri-stretchy", "Tatsugirinite", ("Mega Tatsugiri", "tatsugiri-stretchy-mega")),
            ("salamence", "Salamencite", ("Mega Salamence", "salamence-mega")),
            ("porygon2", "Eviolite", None),
            ("garchomp", "Tatsugirinite", None),  # someone else's stone
            ("incineroar", "Sitrus Berry", None),
        ],
    )
    def test_mega_detection(self, species, item, expected):
        assert lt.mega_info(species, item) == expected

    @pytest.mark.parametrize(
        ("mid", "name", "expected"),
        [
            ("arcanine-hisui", "Hisuian Arcanine", "arcanine-hisui"),
            ("arcanine", "Hisuian Arcanine", "arcanine-hisui"),
            ("tatsugiri", "Tatsugiri Stretchy Form", "tatsugiri-stretchy"),
            ("floette", "Eternal Flower Floette", "floette-eternal"),
            ("indeedee-f", "Indeedee ♀", "indeedee-female"),
            ("ninetales", "Alolan Ninetales", "ninetales-alola"),
            ("incineroar", "Incineroar", "incineroar"),
        ],
    )
    def test_canonical_species(self, mid, name, expected):
        assert lt.canonical_species(mid, name) == expected


def _snapshot():
    teams = [
        # winner, 3 Megas counted separately from their base species
        [_mon("garchomp", "Garchomp", "Garchompite Z"), _mon("incineroar", "Incineroar", "Sitrus Berry"),
         _mon("tatsugiri", "Tatsugiri Stretchy Form", "Tatsugirinite", nature="Modest", moves=("Draco Meteor",))],
        [_mon("garchomp", "Garchomp", "Choice Scarf"), _mon("incineroar", "Incineroar", "Safety Goggles")],
        [_mon("incineroar", "Incineroar", "Sitrus Berry"), _mon("arcanine-hisui", "Hisuian Arcanine", "Focus Sash")],
        [_mon("sneasler", "Sneasler", "White Herb")],
    ]
    lists = []
    for i, team in enumerate(teams):
        lists.append({"event": 0, "player": f"p{i}", "placing": [1, 2, 9, 10][i], "record": "6-1-0",
                      "top_cut": i < 2, "mons": [lt.compact_mon(m) for m in team]})
    events = [{"id": "e1", "name": "Weekly M-D", "date": "2026-12-03T18:00:00Z", "players": 40,
               "url": lt.EVENT_URL.format(id="e1")}]
    return {"regulation": "reg_md_champs", "days": 7, "events": events, "lists": lists}


class TestAggregation:
    def test_usage_rows(self):
        rows = {r["species"]: r for r in lt.usage_rows(_snapshot())}
        assert rows["Incineroar"]["usage_pct"] == 75.0
        assert rows["Incineroar"]["top_cut_pct"] == 100.0
        assert rows["Garchomp"]["usage_pct"] == 25.0  # the Mega Z list counts separately
        assert rows["Mega Garchomp Z"]["usage_pct"] == 25.0
        assert rows["Mega Tatsugiri"]["id"] == "tatsugiri-stretchy-mega"

    def test_species_summary_percentages_of_appearances(self):
        s = lt.species_summary(_snapshot(), "incineroar")
        assert s["sample"] == {"appearances": 3, "lists": 4, "top_cut_appearances": 2}
        assert s["items"] == {"Sitrus Berry": 66.7, "Safety Goggles": 33.3}
        assert s["teammates"]["Garchomp"] == 33.3
        assert s["spreads"] == [] and "no Stat Points" in s["spreads_note"]
        assert any("anecdotal" in w for w in s["warnings"])

    def test_mega_query_matches_any_form_holding_its_stone(self):
        snap = _snapshot()
        assert len(lt.teams_with(snap, "Mega Tatsugiri")) == 1
        assert len(lt.teams_with(snap, "tatsugiri")) == 1
        assert len(lt.teams_with(snap, "Mega Garchomp Z")) == 1
        assert len(lt.teams_with(snap, "Mega Garchomp")) == 0  # plain stone, not Z
        assert len(lt.teams_with(snap, "garchomp")) == 2
        assert len(lt.teams_with(snap, "Hisuian Arcanine")) == 1

    def test_paste_has_level_50_and_no_spread_or_tera(self):
        paste = lt.team_paste(_snapshot()["lists"][0])
        assert "Garchomp @ Garchompite Z" in paste
        assert "Tatsugiri-Stretchy @ Tatsugirinite" in paste
        assert paste.count("Level: 50") == 3
        assert "EVs" not in paste and "SPs" not in paste and "Tera" not in paste

    def test_meta_counts(self):
        counts = lt.meta_counts(_snapshot())
        assert counts["items"][0] == {"name": "Sitrus Berry", "usage": 25.0, "count": 2}


# ---------- client: cache, single flight, rate limit, stale ----------


class _Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def _standings(players=8):
    rows = []
    for i in range(players):
        rows.append({"name": f"p{i}", "placing": i + 1, "record": {"wins": 5, "losses": 1, "ties": 0},
                     "decklist": [_mon("incineroar", "Incineroar", "Sitrus Berry")]})
    return rows


class _Api:
    """Fake Limitless: counts requests, can fail or rate-limit on demand."""

    def __init__(self, events):
        self.events = events
        self.calls: list[str] = []
        self.fail = False
        self.standings_status = 200
        self.limit_after = None  # 429 once this many standings calls were served
        self.served = 0

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.calls.append(request.url.path)
        if self.fail:
            return httpx.Response(503)
        if request.url.path.endswith("/tournaments"):
            assert request.url.params["game"] == "VGC" and request.url.params["limit"] == "100"
            return httpx.Response(200, json=self.events, headers={"ratelimit": '"50-in-5min"; r=49; t=300'})
        if self.standings_status != 200:
            return httpx.Response(self.standings_status)
        if self.limit_after is not None and self.served >= self.limit_after:
            return httpx.Response(429, headers={"ratelimit": '"50-in-5min"; r=0; t=120'})
        self.served += 1
        return httpx.Response(200, content=json.dumps(_standings()))


def _live_events(n=3):
    now = datetime.now(timezone.utc)
    return [_event(f"Weekly M-D #{i}", players=20 + i, eid=f"ev{i}", days_ago=0.1, now=now) for i in range(n)]


def _client(api, clock):
    return lt.LimitlessClient(transport=httpx.MockTransport(api), clock=clock, ttl=1800)


async def test_single_flight_and_ttl_cache():
    api, clock = _Api(_live_events(3)), _Clock()
    client = _client(api, clock)
    results = await asyncio.gather(*(client.get_snapshot("reg_md_champs") for _ in range(5)))
    assert api.calls.count("/api/tournaments") == 1
    assert len(api.calls) == 4  # 1 list + 3 standings: one refresh for five callers
    assert all(len(r["lists"]) == 24 and r["stale"] is False for r in results)

    clock.t += 600
    cached = await client.get_snapshot("reg_md_champs")
    assert len(api.calls) == 4 and cached["cache_age_seconds"] == 600

    clock.t += 1300  # past the 1800 s TTL
    await client.get_snapshot("reg_md_champs")
    assert api.calls.count("/api/tournaments") == 2


async def test_stale_on_error_serves_last_good_snapshot():
    api, clock = _Api(_live_events(2)), _Clock()
    client = _client(api, clock)
    good = await client.get_snapshot("reg_md_champs")
    clock.t += 4000
    api.fail = True
    stale = await client.get_snapshot("reg_md_champs")
    assert stale["stale"] is True
    assert stale["lists"] == good["lists"]


async def test_error_without_cache_raises():
    api = _Api([])
    api.fail = True
    with pytest.raises(lt.LimitlessError):
        await _client(api, _Clock()).get_snapshot("reg_md_champs")


async def test_429_stops_fetching_and_keeps_what_it_has():
    api, clock = _Api(_live_events(4)), _Clock()
    api.limit_after = 1
    client = _client(api, clock)
    snap = await client.get_snapshot("reg_md_champs")
    assert len(snap["events"]) == 1
    assert any("rate limit" in w for w in snap["warnings"])
    assert len(api.calls) == 3  # list, one standings, the 429; nothing after it

    # Blocked until the reset: a new key cannot even fetch the list.
    with pytest.raises(lt.LimitlessError):
        await client.get_snapshot("reg_md_champs", days=14)
    assert len(api.calls) == 3


def test_sliding_window_limiter():
    clock = _Clock()
    limiter = lt._RateLimiter(lt.RATE_LIMIT_REQUESTS, lt.RATE_LIMIT_WINDOW_S, clock)
    assert all(limiter.try_acquire() for _ in range(40))
    assert limiter.try_acquire() is False
    clock.t += 300
    assert limiter.try_acquire() is True


def test_zero_remaining_header_blocks():
    clock = _Clock()
    limiter = lt._RateLimiter(40, 300, clock)
    limiter.note_response(httpx.Response(200, headers={"ratelimit": '"50-in-5min"; r=0; t=90'}))
    assert limiter.try_acquire() is False
    clock.t += 91
    assert limiter.try_acquire() is True


@pytest.mark.parametrize(("raw", "expected"), [(None, 2700), ("60", 1800), ("99999", 3600), ("2000", 2000), ("x", 2700)])
def test_ttl_env_is_clamped(monkeypatch, raw, expected):
    if raw is None:
        monkeypatch.delenv("VGC_LIMITLESS_TTL_SECONDS", raising=False)
    else:
        monkeypatch.setenv("VGC_LIMITLESS_TTL_SECONDS", raw)
    assert lt.ttl_seconds() == expected


async def test_events_without_decklists_are_dropped():
    events = _live_events(2)

    def handler(request):
        if request.url.path.endswith("/tournaments"):
            return httpx.Response(200, json=events)
        if "ev0" in request.url.path:
            return httpx.Response(200, json=[{"name": "a", "placing": 1, "record": {}, "decklist": None}])
        return httpx.Response(200, json=_standings(3))

    snap = await lt.LimitlessClient(transport=httpx.MockTransport(handler), ttl=1800).get_snapshot("reg_md_champs")
    assert [e["id"] for e in snap["events"]] == ["ev1"]
    assert len(snap["lists"]) == 3


async def test_failed_standings_keep_the_previous_snapshot():
    api, clock = _Api(_live_events(3)), _Clock()
    client = _client(api, clock)
    good = await client.get_snapshot("reg_md_champs")
    clock.t += 4000
    api.standings_status = 500  # list call works, every standings call fails
    stale = await client.get_snapshot("reg_md_champs")
    assert stale["stale"] is True
    assert stale["lists"] == good["lists"] and len(stale["lists"]) == 24


async def test_failed_standings_without_cache_raise():
    api = _Api(_live_events(2))
    api.standings_status = 500
    with pytest.raises(lt.LimitlessError):
        await _client(api, _Clock()).get_snapshot("reg_md_champs")


async def test_cache_is_a_bounded_lru():
    api, clock = _Api(_live_events(1)), _Clock()
    client = _client(api, clock)
    for days in (1, 2, 3, 4):
        await client.get_snapshot("reg_md_champs", days)
    await client.get_snapshot("reg_md_champs", 1)  # touch: 1 becomes newest
    await client.get_snapshot("reg_md_champs", 5)  # evicts 2, the least recent
    assert len(client._cache) == lt.MAX_CACHE_ENTRIES
    assert set(client._cache) == {("reg_md_champs", d) for d in (1, 3, 4, 5)}
    assert ("reg_md_champs", 2) not in client._locks
