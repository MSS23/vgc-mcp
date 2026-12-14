"""Pikalytics /ai/pokedex client: parsing, validation, caching, failures. HTTP mocked."""

import asyncio

import httpx
import pytest

from vgc_mcp_core.api import pikalytics as pk

FMT = "gen9championsvgc2026regmd"
# Excerpt of https://www.pikalytics.com/ai/pokedex/gen9championsvgc2026regmd/basculegion (14 Dec 2026).
BASCULEGION_AI = """# Basculegion - gen9championsvgc2026regmd

| Field | Value |
|-------|-------|
| Format | gen9championsvgc2026regmd |
| Data Updated | 2026-12-11 |

## Overview

Top on ladder: Adamant nature (52.9%), 2 HP / 32 Atk / 32 Spe SP spread (33.1%), from in-game ranked data captured 2026-12-11.

## Moves
- Last Respects: 96.1%
"""


# The live page renders markdown bold on its labels (checked in production, 14 Dec 2026).
# The two bold lines are verbatim; the other rows match the plain excerpt above.
BASCULEGION_AI_BOLD = """# Basculegion - gen9championsvgc2026regmd

| Field | Value |
|-------|-------|
| **Format** | gen9championsvgc2026regmd |
| **Data Updated** | 2026-12-11 |

## Overview

**Top on ladder**: Adamant nature (52.9%), 2 HP / 32 Atk / 32 Spe SP spread (33.1%), from in-game ranked data captured 2026-12-11.

## Moves
- Last Respects: 96.1%
"""

# What the regexes shipped in 1.1.0 matched: plain labels only.
OLD_TOP_LINE = r"Top on ladder:\s*(?P<nature>[A-Za-z]+) nature"
OLD_UPDATED = r"\|\s*Data Updated\s*\|\s*(\d{4}-\d{2}-\d{2})\s*\|"


def _client(handler, clock=None):
    return pk.PikalyticsClient(transport=httpx.MockTransport(handler), clock=clock or (lambda: 0.0))


def test_parse_basculegion_page():
    top = pk.parse_ai_page(BASCULEGION_AI)
    assert top == {
        "nature": "Adamant", "nature_share": 52.9,
        "alloc": {"hp": 2, "attack": 32, "defense": 0, "special_attack": 0, "special_defense": 0, "speed": 32},
        "spread_share": 33.1, "format_system": "champions", "spread_string": "Adamant:2/32/0/0/0/32",
        "captured": "2026-12-11", "origin": "in-game ranked data", "data_updated": "2026-12-11",
    }


@pytest.mark.parametrize("line", [
    "Top on ladder: Adamant nature (52.9%), 33 HP / 32 Atk SP spread (10%)",   # 33 in one stat
    "Top on ladder: Adamant nature (52.9%), 32 HP / 32 Atk / 32 Spe SP spread (10%)",  # 96 total
    "No ladder line here",
    "Top on ladder: Adamant nature (52.9%), 4 HP / 8 HP / 32 Atk SP spread (10%)",  # duplicate stat
])
def test_parse_drops_illegal_or_missing(line):
    assert pk.parse_ai_page(line) is None


async def test_fetch_labels_urls_and_user_agent():
    seen = []

    def handler(request):
        seen.append(request)
        return httpx.Response(200, text=BASCULEGION_AI)

    top = await _client(handler).top_spread(FMT, "Basculegion")
    assert top["url"] == f"https://www.pikalytics.com/ai/pokedex/{FMT}/Basculegion"
    assert top["page_url"] == f"https://www.pikalytics.com/pokedex/{FMT}/Basculegion"
    assert seen[0].url.path == f"/ai/pokedex/{FMT}/Basculegion"
    assert seen[0].headers["user-agent"] == pk.USER_AGENT


@pytest.mark.parametrize("response", [
    lambda r: httpx.Response(404),
    lambda r: httpx.Response(500),
    lambda r: httpx.Response(200, text="<html>nothing</html>"),
])
async def test_misses_return_none(response):
    assert await _client(response).top_spread(FMT, "Floette-Eternal") is None


async def test_timeout_returns_none():
    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)

    assert await _client(handler).top_spread(FMT, "Basculegion") is None


async def test_cache_hit_6h_miss_1h_and_single_flight():
    now = [0.0]
    calls = []

    def handler(request):
        calls.append(request.url.path)
        return httpx.Response(200, text=BASCULEGION_AI) if "Basculegion" in request.url.path else httpx.Response(404)

    client = _client(handler, clock=lambda: now[0])
    results = await asyncio.gather(*(client.top_spread(FMT, "Basculegion") for _ in range(5)))
    assert all(r and r["nature"] == "Adamant" for r in results) and len(calls) == 1
    assert await client.top_spread(FMT, "Missing") is None and len(calls) == 2
    now[0] = 3500  # inside both TTLs
    await client.top_spread(FMT, "basculegion")
    await client.top_spread(FMT, "Missing")
    assert len(calls) == 2
    now[0] = 3700  # miss expired, hit still fresh
    await client.top_spread(FMT, "Missing")
    await client.top_spread(FMT, "Basculegion")
    assert len(calls) == 3
    now[0] = 6 * 3600 + 1
    await client.top_spread(FMT, "Basculegion")
    assert len(calls) == 4


async def test_shared_client_is_offline_in_tests():
    # tests/conftest.py installs a 503 client; production code has no test detection.
    assert await pk.get_pikalytics_client().top_spread(FMT, "Basculegion") is None


async def test_urls_follow_the_configured_base_url():
    client = pk.PikalyticsClient("https://mirror.example/", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, text=BASCULEGION_AI)))
    top = await client.top_spread(FMT, "Basculegion")
    assert top["url"] == f"https://mirror.example/ai/pokedex/{FMT}/Basculegion"
    assert top["page_url"] == f"https://mirror.example/pokedex/{FMT}/Basculegion"


async def test_locks_are_dropped_after_fetches():
    async def handler(request):
        await asyncio.sleep(0)
        return httpx.Response(200, text=BASCULEGION_AI)

    client = _client(handler)
    await client.top_spread(FMT, "Basculegion")
    await asyncio.gather(*(client.top_spread(FMT, name) for name in ["A", "A", "B", "C"] * 3))
    assert client._locks == {} and client._lock_users == {}
    assert client.requests_made == 4  # Basculegion, A, B, C: one each


def test_parse_live_bold_page():
    import re

    # The 1.1.0 regexes miss the live page, so this test would have failed then.
    assert re.search(OLD_TOP_LINE, BASCULEGION_AI_BOLD) is None
    assert re.search(OLD_UPDATED, BASCULEGION_AI_BOLD) is None
    assert pk.parse_ai_page(BASCULEGION_AI_BOLD) == pk.parse_ai_page(BASCULEGION_AI)
    top = pk.parse_ai_page(BASCULEGION_AI_BOLD)
    assert top["spread_string"] == "Adamant:2/32/0/0/0/32"
    assert top["captured"] == "2026-12-11" and top["data_updated"] == "2026-12-11"


@pytest.mark.parametrize("label", [
    "Top on ladder:", "**Top on ladder**:", "**Top on ladder:**", "*Top on ladder*:", "_Top on ladder_:", "__Top on ladder__:",
])
@pytest.mark.parametrize("updated", [
    "| Data Updated | 2026-12-11 |", "| **Data Updated** | 2026-12-11 |", "| _Data Updated_ | 2026-12-11 |",
    "Data Updated: 2026-12-11", "**Data Updated**: 2026-12-11", "**Data Updated:** 2026-12-11",
])
def test_parse_tolerates_markdown_emphasis(label, updated):
    page = f"{updated}\n\n{label} Adamant nature (52.9%), 2 HP / 32 Atk / 32 Spe SP spread (33.1%)"
    top = pk.parse_ai_page(page)
    assert top["alloc"]["attack"] == 32 and top["data_updated"] == "2026-12-11"


LINE = "Adamant nature (52.9%), 2 HP / 32 Atk / 32 Spe SP spread (33.1%)"


@pytest.mark.parametrize("label", [
    "*_Top on ladder**:", "**Top on ladder*:", "*Top on ladder**:", "_Top on ladder*:",
    "__Top on ladder_:", "***Top on ladder***:", "**Top on ladder:*", "*_Top on ladder_*:",
])
def test_parse_rejects_mismatched_wrappers(label):
    assert pk.parse_ai_page(f"{label} {LINE}") is None


@pytest.mark.parametrize("updated", [
    "| *_Data Updated** | 2026-12-11 |", "| **Data Updated* | 2026-12-11 |", "**Data Updated_: 2026-12-11",
    "_Data Updated__: 2026-12-11", "**Data Updated:* 2026-12-11",
])
def test_data_updated_rejects_mismatched_wrappers(updated):
    top = pk.parse_ai_page(f"{updated}\n\nTop on ladder: {LINE}")
    assert top is not None and top["data_updated"] is None


@pytest.mark.parametrize("spread", ["33 HP / 32 Atk", "32 HP / 32 Atk / 32 Spe", "4 HP / 8 HP / 32 Atk"])
def test_bold_page_keeps_validation(spread):
    assert pk.parse_ai_page(f"**Top on ladder**: Adamant nature (52.9%), {spread} SP spread (10%)") is None


async def test_live_bold_page_through_the_client():
    client = _client(lambda r: httpx.Response(200, text=BASCULEGION_AI_BOLD))
    top = await client.top_spread(FMT, "Basculegion")
    assert top is not None and top["nature"] == "Adamant" and top["data_updated"] == "2026-12-11"
