"""Tests for the post-deployment production verifier."""

import json
from email.message import Message

import pytest

from scripts import verify_production


@pytest.mark.parametrize("bad", ["chaos", "damage", "mass", "error", None])
def test_functional_checks_catch_real_failures(monkeypatch, bad):
    sets = {"top_spreads": [{"nature": "Adamant"}], "_meta": {
        "source_url": "https://www.smogon.com/stats/2026-08/chaos/example-1630.json",
        "month": "2026-08", "format": "example", "rating": 1630}}
    damage = {"ohko_percent": 0, "details": {"outcome_distribution": [
        {"damage": 16, "probability": .5}, {"damage": 19, "probability": .5}]}}
    if bad == "chaos":
        sets["top_spreads"] = []
    elif bad == "damage":
        damage["ohko_percent"] = 100
    elif bad == "mass":
        damage["details"]["outcome_distribution"][0]["probability"] = .2
    elif bad == "error":
        damage = {"success": False, "error": "api_error"}
    calls = []
    def post(url, request, session_id=None):
        calls.append(request["params"]["name"])
        payload = sets if len(calls) == 1 else damage
        return {"result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}, Message()
    monkeypatch.setattr(verify_production, "_post_mcp", post)
    if bad:
        with pytest.raises(RuntimeError):
            verify_production.verify_functional_tools("https://example.invalid/mcp", "session")
    else:
        verify_production.verify_functional_tools("https://example.invalid/mcp", "session")
        assert calls == ["get_common_sets", "calculate_move_outcomes"]


def test_sse_json_extracts_json_rpc_envelope():
    body = 'event: message\ndata: {"jsonrpc":"2.0","id":1,"result":{}}\n\n'

    assert verify_production._sse_json(body)["id"] == 1


@pytest.mark.parametrize("bad", [None, "speed", "budget", "tailwind", "cap"])
def test_champions_checks_catch_sp_regressions(monkeypatch, bad):
    stats = {"format_system": "champions", "final_stats": {"speed": 90}, "sps": {"total": 66}}
    benchmark = {
        "verified": True,
        "benchmarks": {"speed": {"sps_needed": 15, "my_effective_speed": 190, "target_speed": 189}},
        "spread": {"hp_sps": 32, "atk_sps": 0, "def_sps": 9, "spa_sps": 0, "spd_sps": 10, "spe_sps": 15, "total": 66},
    }
    if bad == "speed":
        stats["final_stats"]["speed"] = 81
    elif bad == "budget":
        stats["sps"]["total"] = 64
    elif bad == "tailwind":
        benchmark["benchmarks"]["speed"]["my_effective_speed"] = 95
    elif bad == "cap":
        benchmark["spread"]["hp_sps"] = 33
    payloads = {"set_session_regulation": {"success": True}, "get_pokemon_stats": stats,
                "design_spread_with_benchmarks": benchmark}
    def post(url, request, session_id=None):
        payload = payloads[request["params"]["name"]]
        return {"result": {"structuredContent": payload}}, Message()
    monkeypatch.setattr(verify_production, "_post_mcp", post)
    if bad:
        with pytest.raises(RuntimeError):
            verify_production.verify_champions_tools("https://example.invalid/mcp", "session")
    else:
        verify_production.verify_champions_tools("https://example.invalid/mcp", "session")


def test_sse_json_rejects_response_without_data_event():
    with pytest.raises(ValueError, match="SSE data event"):
        verify_production._sse_json("event: ping\n\n")


def test_wait_for_revision_requires_exact_deployed_sha(monkeypatch):
    responses = iter(
        [
            (200, Message(), '{"status":"healthy","revision":"old"}'),
            (200, Message(), '{"status":"healthy","revision":"expected"}'),
        ]
    )
    monotonic_values = iter([0, 1, 2])

    monkeypatch.setattr(verify_production, "_request", lambda _url: next(responses))
    monkeypatch.setattr(verify_production.time, "monotonic", lambda: next(monotonic_values))
    monkeypatch.setattr(verify_production.time, "sleep", lambda _seconds: None)

    health = verify_production.wait_for_revision(
        "https://example.invalid", "expected", timeout=10
    )

    assert health["revision"] == "expected"


@pytest.mark.parametrize("bad", [None, "empty", "unlabelled", "no_line", "no_url"])
def test_functional_checks_accept_labelled_limitless_spreads(monkeypatch, bad):
    sets = {
        "top_spreads": [{"nature": "Careful", "sps": {"hp": 32}, "source": "smogon_chaos"}],
        "data_source": {"type": "limitless"},
        "_meta": {"source": "limitless"},
        "spreads_data_source": {
            "type": "smogon_chaos", "regulation": "reg_mc_champs", "regulation_mismatch": True,
            "url": "https://www.smogon.com/stats/2026-11/chaos/gen9championsvgc2026regmc-1630.json",
            "month": "2026-11", "format": "gen9championsvgc2026regmc", "rating": 1630},
        "spreads_source_line": "Spreads: Smogon chaos stats, Reg M-C, Nov 2026, 1630+ cutoff.",
    }
    if bad == "empty":
        sets["top_spreads"] = []
    elif bad == "unlabelled":
        sets["spreads_data_source"]["regulation_mismatch"] = False
    elif bad == "no_line":
        del sets["spreads_source_line"]
    elif bad == "no_url":
        del sets["spreads_data_source"]
    damage = {"ohko_percent": 0, "details": {"outcome_distribution": [
        {"damage": 16, "probability": .5}, {"damage": 19, "probability": .5}]}}
    calls = []
    def post(url, request, session_id=None):
        calls.append(request["params"]["name"])
        payload = sets if len(calls) == 1 else damage
        return {"result": {"content": [{"type": "text", "text": json.dumps(payload)}]}}, Message()
    monkeypatch.setattr(verify_production, "_post_mcp", post)
    if bad:
        with pytest.raises(RuntimeError):
            verify_production.verify_functional_tools("https://example.invalid/mcp", "session")
    else:
        verify_production.verify_functional_tools("https://example.invalid/mcp", "session")


PIKA_DS = {
    "type": "pikalytics_ladder", "regulation": "reg_md_champs", "format": "gen9championsvgc2026regmd",
    "captured": "2026-12-11", "data_updated": "2026-12-11", "regulation_mismatch": False,
    "url": "https://www.pikalytics.com/ai/pokedex/gen9championsvgc2026regmd/Basculegion",
    "page_url": "https://www.pikalytics.com/pokedex/gen9championsvgc2026regmd/Basculegion",
    "attribution": "According to Pikalytics",
}
CHAOS_DS = {
    "type": "smogon_chaos", "regulation": "reg_mc_champs", "regulation_mismatch": True,
    "url": "https://www.smogon.com/stats/2026-11/chaos/gen9championsvgc2026regmc-1630.json",
    "month": "2026-11", "format": "gen9championsvgc2026regmc", "rating": 1630,
}


@pytest.mark.parametrize("bad", [None, "pika_only", "no_url", "no_date", "mismatch", "unsourced_spread", "empty"])
def test_spread_sources_accept_pikalytics_ladder(bad):
    sets = {
        "top_spreads": [
            {"nature": "Adamant", "sps": {"hp": 2, "attack": 32, "speed": 32}, "source": "pikalytics_ladder"},
            {"nature": "Jolly", "sps": {"attack": 32, "speed": 32}, "source": "smogon_chaos"},
        ],
        "data_source": {"type": "limitless"},
        "spreads_data_source": dict(PIKA_DS),
        "spreads_data_sources": [dict(PIKA_DS), dict(CHAOS_DS)],
        "spreads_source_line": "Spreads: According to Pikalytics, Reg M-D ...",
    }
    pika = sets["spreads_data_sources"][0]
    if bad == "pika_only":
        sets["top_spreads"] = sets["top_spreads"][:1]
        sets["spreads_data_sources"] = [pika]
    elif bad == "no_url":
        pika["url"] = "https://www.pikalytics.com/pokedex/x/y"
    elif bad == "no_date":
        pika["captured"] = pika["data_updated"] = None
    elif bad == "mismatch":
        pika["regulation_mismatch"] = True
    elif bad == "unsourced_spread":
        del sets["top_spreads"][0]["source"]
    elif bad == "empty":
        sets["top_spreads"] = []
    if bad in (None, "pika_only"):
        verify_production.check_spread_sources(sets)
    else:
        with pytest.raises(RuntimeError):
            verify_production.check_spread_sources(sets)
