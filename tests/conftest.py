"""Pytest configuration and fixtures."""

from unittest.mock import MagicMock

import httpx
import pytest

from vgc_mcp_core.api import limitless, pikalytics
from vgc_mcp_core.api.cache import APICache
from vgc_mcp_core.models.pokemon import BaseStats
from vgc_mcp_core.rules.regulation_loader import RegulationConfig, get_regulation_config
from vgc_mcp_core.rules.regulation_router import _champions_code
from vgc_mcp_core.team.manager import TeamManager


@pytest.fixture(autouse=True)
def _isolate_regulation_config():
    """Clear any leaked session regulation around every test.

    Tools mutate shared session state (auto-detect side effects, explicit
    `set_session_regulation`). Without isolation that state leaks between
    tests and makes outcomes order-dependent — e.g. a Champions test pinning
    the session would make a later mainline build tool reject EV input.

    We clear the session override (resetting to the JSON default) rather than
    nulling the whole singleton, so cached clients/spreads built during the
    run survive — rebuilding the singleton perturbs async client lifecycles
    that some non-hermetic tests depend on.
    """
    get_regulation_config().clear_session_override()
    yield
    get_regulation_config().clear_session_override()


@pytest.fixture(autouse=True)
def _offline_limitless():
    """No test reaches the live Limitless API: the shared client answers 503.

    Tests that need tournament data install their own client with
    ``limitless.set_limitless_client``.
    """
    offline = limitless.LimitlessClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    limitless.set_limitless_client(offline)
    yield offline
    limitless.set_limitless_client(None)


@pytest.fixture(autouse=True)
def _offline_pikalytics():
    """No test reaches live Pikalytics: the shared client answers 503 (no spread).

    Tests that need ladder data install their own client with
    ``pikalytics.set_pikalytics_client``.
    """
    offline = pikalytics.PikalyticsClient(transport=httpx.MockTransport(lambda r: httpx.Response(503)))
    pikalytics.set_pikalytics_client(offline)
    yield offline
    pikalytics.set_pikalytics_client(None)


@pytest.fixture
def live_champions_code():
    """The Champions regulation live today, read from regulations.json dates.

    Tests about "whatever reg is current" compare against this, not a literal,
    so adding the next Champions regulation needs no test edits.
    """
    return _champions_code(RegulationConfig())


@pytest.fixture
def mock_cache():
    """Mock cache that returns None (cache miss)."""
    cache = MagicMock(spec=APICache)
    cache.get.return_value = None
    return cache


@pytest.fixture
def team_manager():
    """Fresh team manager for each test."""
    return TeamManager()


# Sample Pokemon data for testing
FLUTTER_MANE_STATS = BaseStats(
    hp=55,
    attack=55,
    defense=55,
    special_attack=135,
    special_defense=135,
    speed=135
)

DRAGAPULT_STATS = BaseStats(
    hp=88,
    attack=120,
    defense=75,
    special_attack=100,
    special_defense=75,
    speed=142
)

URSHIFU_STATS = BaseStats(
    hp=100,
    attack=130,
    defense=100,
    special_attack=63,
    special_defense=60,
    speed=97
)

INCINEROAR_STATS = BaseStats(
    hp=95,
    attack=115,
    defense=90,
    special_attack=80,
    special_defense=90,
    speed=60
)

IRON_HANDS_STATS = BaseStats(
    hp=154,
    attack=140,
    defense=108,
    special_attack=50,
    special_defense=68,
    speed=50
)

AMOONGUSS_STATS = BaseStats(
    hp=114,
    attack=85,
    defense=70,
    special_attack=85,
    special_defense=80,
    speed=30
)


@pytest.fixture
def flutter_mane_stats():
    return FLUTTER_MANE_STATS


@pytest.fixture
def dragapult_stats():
    return DRAGAPULT_STATS


@pytest.fixture
def urshifu_stats():
    return URSHIFU_STATS
