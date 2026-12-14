"""Wait for and smoke-test the exact VGC MCP revision deployed on Render."""

from __future__ import annotations

import argparse
import json
import sys
import time
import urllib.error
import urllib.request
from typing import Any

DEFAULT_URL = "https://vgc-mcp.onrender.com"
MCP_HEADERS = {
    "Accept": "application/json, text/event-stream",
    "Content-Type": "application/json",
}


def _request(
    url: str,
    *,
    method: str = "GET",
    payload: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout: float = 90,
) -> tuple[int, Any, str]:
    data = json.dumps(payload).encode() if payload is not None else None
    request = urllib.request.Request(
        url,
        data=data,
        headers=headers or {},
        method=method,
    )
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, response.headers, response.read().decode("utf-8")


def _sse_json(body: str) -> dict[str, Any]:
    for line in body.splitlines():
        if line.startswith("data:"):
            return json.loads(line.removeprefix("data:").strip())
    raise ValueError("MCP response did not contain an SSE data event")


def _post_mcp(
    mcp_url: str,
    payload: dict[str, Any],
    *,
    session_id: str | None = None,
) -> tuple[dict[str, Any] | None, Any]:
    headers = dict(MCP_HEADERS)
    if session_id:
        headers["Mcp-Session-Id"] = session_id
    status, response_headers, body = _request(
        mcp_url,
        method="POST",
        payload=payload,
        headers=headers,
    )
    if status == 202 and not body:
        return None, response_headers
    if status != 200:
        raise RuntimeError(f"MCP request returned HTTP {status}: {body[:500]}")
    return _sse_json(body), response_headers


def wait_for_revision(base_url: str, expected_sha: str | None, timeout: int) -> dict[str, Any]:
    deadline = time.monotonic() + timeout
    last_error = "no response"
    while time.monotonic() < deadline:
        try:
            status, _, body = _request(f"{base_url}/health")
            health = json.loads(body)
            revision = health.get("revision")
            if status == 200 and health.get("status") == "healthy":
                if not expected_sha or revision == expected_sha:
                    return health
                last_error = f"healthy but running {revision!r}, expected {expected_sha!r}"
            else:
                last_error = f"HTTP {status}: {body[:300]}"
        except (OSError, ValueError, urllib.error.URLError) as exc:
            last_error = str(exc)
        print(f"Waiting for Render deployment: {last_error}", flush=True)
        time.sleep(15)
    raise TimeoutError(f"Production did not reach the expected revision: {last_error}")


def _tool_payload(envelope: dict[str, Any] | None) -> dict[str, Any]:
    """Require a successful tool payload, including the server's error contract."""
    result = (envelope or {}).get("result", {})
    if not result or result.get("isError"):
        raise RuntimeError(f"Functional MCP call failed: {envelope}")
    payload = result.get("structuredContent")
    if payload is None:
        texts = [c.get("text", "") for c in result.get("content", []) if c.get("type") == "text"]
        payload = json.loads("".join(texts))
    if not isinstance(payload, dict) or payload.get("success") is False or payload.get("error"):
        raise RuntimeError(f"Functional tool returned an error: {payload}")
    return payload


def _pikalytics_ok(ds: dict) -> bool:
    return (
        "pikalytics.com/ai/pokedex/" in str(ds.get("url", ""))
        and bool(ds.get("captured") or ds.get("data_updated"))
        and ds.get("regulation_mismatch") is False
    )


def check_spread_sources(sets: dict) -> None:
    """Spreads must be non-empty and each labelled: Pikalytics ladder or Smogon chaos."""
    if not sets.get("top_spreads"):
        raise RuntimeError(f"Common sets returned no spreads: {sets}")
    spreads_ds = sets.get("spreads_data_source")
    limitless = (sets.get("data_source") or {}).get("type") == "limitless"
    if spreads_ds is None:
        if limitless:
            raise RuntimeError(f"Limitless spreads have no spreads_data_source: {sets}")
        sources = [sets.get("_meta", {})]
    else:
        sources = sets.get("spreads_data_sources") or [spreads_ds]
        if not sets.get("spreads_source_line"):
            raise RuntimeError(f"Spreads have no spreads_source_line: {sets}")
    for ds in sources:
        if ds.get("type") == "pikalytics_ladder":
            if not _pikalytics_ok(ds):
                raise RuntimeError(f"Pikalytics spreads not labelled (url, capture date, same reg): {ds}")
            continue
        url = ds.get("url" if spreads_ds is not None else "source_url", "")
        if "/chaos/" not in url:
            raise RuntimeError(f"Common sets did not return sourced chaos spreads: {sets}")
        if not all(ds.get(key) is not None for key in ("month", "format", "rating")):
            raise RuntimeError(f"Chaos metadata incomplete: {ds}")
        if limitless and ds.get("regulation_mismatch") is not True:
            raise RuntimeError(f"Limitless spreads not labelled with their chaos regulation: {sets}")
    for spread in sets["top_spreads"]:
        if spreads_ds is not None and spread.get("source") not in ("pikalytics_ladder", "smogon_chaos"):
            raise RuntimeError(f"Spread has no source label: {spread}")


def verify_functional_tools(mcp_url: str, session_id: str) -> None:
    """Exercise real chaos retrieval and a deterministic calculation after deployment."""
    common, _ = _post_mcp(mcp_url, {
        "jsonrpc": "2.0", "id": 4, "method": "tools/call",
        "params": {"name": "get_common_sets", "arguments": {"pokemon_name": "incineroar"}},
    }, session_id=session_id)
    sets = _tool_payload(common)
    # Limitless-backed answers take spreads from Pikalytics' same-reg ladder or an older reg's chaos file.
    check_spread_sources(sets)
    paste = "Mew\nSerious Nature\n- Tackle"
    calculation, _ = _post_mcp(mcp_url, {
        "jsonrpc": "2.0", "id": 5, "method": "tools/call",
        "params": {"name": "calculate_move_outcomes", "arguments": {
            "attacker_paste": paste, "defender_paste": paste, "move_name": "tackle",
            "regulation": "reg_i", "include_accuracy": False, "random_hits": False,
        }},
    }, session_id=session_id)
    damage = _tool_payload(calculation)
    distribution = damage.get("details", {}).get("outcome_distribution", [])
    values = [entry["damage"] for entry in distribution]
    # @smogon/calc 0.11.0: level 50, neutral 0 EV/31 IV Mew, 40 BP Tackle.
    if not values or min(values) != 16 or max(values) != 19 or damage.get("ohko_percent") != 0:
        raise RuntimeError(f"Production damage regression: {damage}")
    if abs(sum(entry["probability"] for entry in distribution) - 1) > 1e-9:
        raise RuntimeError("Production outcome distribution does not sum to one")


def verify_champions_tools(mcp_url: str, session_id: str) -> None:
    """Check native SP interpretation, Tailwind and the full budget in production."""
    def call(request_id: int, name: str, arguments: dict[str, Any]) -> dict[str, Any]:
        envelope, _ = _post_mcp(mcp_url, {
            "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
            "params": {"name": name, "arguments": arguments},
        }, session_id=session_id)
        return _tool_payload(envelope)

    call(6, "set_session_regulation", {"regulation": "Reg MA"})
    stats = call(7, "get_pokemon_stats", {
        "pokemon_name": "farigiraf", "nature": "bold", "hp_evs": 32,
        "def_evs": 24, "spe_evs": 10,
    })
    if stats.get("format_system") != "champions" or stats.get("final_stats", {}).get("speed") != 90:
        raise RuntimeError(f"Production Champions SP regression: {stats}")
    if stats.get("sps", {}).get("total") != 66:
        raise RuntimeError(f"Production Champions budget regression: {stats}")

    benchmark = call(8, "design_spread_with_benchmarks", {
        "pokemon_name": "farigiraf", "nature": "bold", "outspeed_pokemon": "salamence-mega",
        "outspeed_pokemon_nature": "timid", "outspeed_pokemon_evs": 32,
        "my_pokemon_has_tailwind": True,
    })
    speed = benchmark.get("benchmarks", {}).get("speed", {})
    spread = benchmark.get("spread", {})
    if (not benchmark.get("verified") or speed.get("sps_needed") != 15
            or speed.get("my_effective_speed") != 190 or speed.get("target_speed") != 189
            or spread.get("total") != 66
            or any(not 0 <= spread.get(stat, -1) <= 32 for stat in
                   ("hp_sps", "atk_sps", "def_sps", "spa_sps", "spd_sps", "spe_sps"))):
        raise RuntimeError(f"Production Champions Tailwind regression: {benchmark}")


def _open_session(mcp_url: str) -> str:
    """Initialize an MCP session at ``mcp_url`` and return its session id."""
    initialize, response_headers = _post_mcp(
        mcp_url,
        {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "initialize",
            "params": {
                "protocolVersion": "2025-03-26",
                "capabilities": {},
                "clientInfo": {"name": "production-smoke", "version": "1.0"},
            },
        },
    )
    if not initialize or initialize.get("result", {}).get("serverInfo", {}).get("name") != "VGC Team Builder":
        raise RuntimeError(f"Unexpected initialize response: {initialize}")

    session_id = response_headers.get("Mcp-Session-Id")
    if not session_id:
        raise RuntimeError("Initialize response omitted Mcp-Session-Id")

    _post_mcp(
        mcp_url,
        {"jsonrpc": "2.0", "method": "notifications/initialized", "params": {}},
        session_id=session_id,
    )
    return session_id


def _list_tools(mcp_url: str, session_id: str) -> list[dict[str, Any]]:
    tools_envelope, _ = _post_mcp(
        mcp_url,
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        session_id=session_id,
    )
    return tools_envelope.get("result", {}).get("tools", []) if tools_envelope else []


def _close_session(mcp_url: str, session_id: str) -> None:
    try:
        _request(
            mcp_url,
            method="DELETE",
            headers={"Accept": "application/json, text/event-stream", "Mcp-Session-Id": session_id},
        )
    except urllib.error.HTTPError:
        pass


def _call_tool(
    mcp_url: str, session_id: str, request_id: int, name: str, arguments: dict[str, Any]
) -> dict[str, Any] | None:
    envelope, _ = _post_mcp(mcp_url, {
        "jsonrpc": "2.0", "id": request_id, "method": "tools/call",
        "params": {"name": name, "arguments": arguments},
    }, session_id=session_id)
    return envelope


def verify_pokeapi_tools(mcp_url: str, session_id: str) -> None:
    """Live PokeAPI paths: mocked tests stayed green while these broke in production."""
    damage = _tool_payload(_call_tool(mcp_url, session_id, 20, "quick_damage_check", {
        "attacker": "flutter-mane", "defender": "incineroar", "move": "moonblast",
    }))
    if not damage.get("damage_range") or not damage.get("ko_chance"):
        raise RuntimeError(f"quick_damage_check returned no damage: {damage}")

    # Base 95 HP, 0 EVs, 31 IVs -> 170 HP; sandstorm chips 1/16 = 10.
    chip = _tool_payload(_call_tool(mcp_url, session_id, 21, "calculate_weather_damage", {
        "pokemon_name": "incineroar", "weather": "sandstorm",
    }))
    if chip.get("max_hp") != 170 or chip.get("damage_per_turn") != 10:
        raise RuntimeError(f"Production weather chip regression: {chip}")

    _tool_payload(_call_tool(mcp_url, session_id, 22, "get_usage_stats", {
        "pokemon_name": "incineroar",
    }))

    typo = _call_tool(mcp_url, session_id, 23, "calculate_weather_damage", {
        "pokemon_name": "incineroa", "weather": "sandstorm",
    })
    result = (typo or {}).get("result", {})
    payload = result.get("structuredContent") or json.loads(
        "".join(c.get("text", "") for c in result.get("content", []) if c.get("type") == "text")
        or "{}"
    )
    if payload.get("error") != "pokemon_not_found" or "incineroar" not in str(payload):
        raise RuntimeError(f"Typo did not return pokemon_not_found with a suggestion: {payload}")


def verify_full_profile(base_url: str, health: dict[str, Any]) -> None:
    """/mcp/full must list every registered tool and serve the PokeAPI paths."""
    if "tools_total" not in health:  # revision predates tool profiles
        return
    full_url = f"{base_url}/mcp/full"
    session_id = _open_session(full_url)
    try:
        tools = _list_tools(full_url, session_id)
        verify_pokeapi_tools(full_url, session_id)
    finally:
        _close_session(full_url, session_id)
    if len(tools) != health["tools_total"] or len(tools) < 200:
        raise RuntimeError(
            f"Full tool surface mismatch: /mcp/full listed {len(tools)}, "
            f"health reported {health['tools_total']}"
        )


def verify_mcp(base_url: str, health: dict[str, Any]) -> None:
    mcp_url = f"{base_url}/mcp"
    session_id = _open_session(mcp_url)
    tools = _list_tools(mcp_url, session_id)
    minimum = 25 if health.get("profile") == "core" else 200
    if len(tools) != health.get("tools") or len(tools) < minimum:
        raise RuntimeError(
            f"Tool surface mismatch: MCP listed {len(tools)}, health reported {health.get('tools')}"
        )

    damage_tool = next((tool for tool in tools if tool.get("name") == "calculate_damage_output"), None)
    properties = (damage_tool or {}).get("inputSchema", {}).get("properties", {})
    if "attacker_spe_evs" not in properties:
        raise RuntimeError("Production damage schema is missing attacker_spe_evs")
    booster = properties.get("attacker_booster_energy", {})
    booster_types = {branch.get("type") for branch in booster.get("anyOf", [])}
    if booster.get("default", object()) is not None or booster_types != {"boolean", "null"}:
        raise RuntimeError(f"Unexpected Booster Energy schema: {booster}")

    welcome, _ = _post_mcp(
        mcp_url,
        {
            "jsonrpc": "2.0",
            "id": 3,
            "method": "tools/call",
            "params": {"name": "welcome_new_user", "arguments": {}},
        },
        session_id=session_id,
    )
    if not welcome or welcome.get("result", {}).get("isError"):
        raise RuntimeError(f"Live tool call failed: {welcome}")

    try:
        verify_functional_tools(mcp_url, session_id)
        verify_champions_tools(mcp_url, session_id)
    finally:
        _close_session(mcp_url, session_id)
    verify_full_profile(base_url, health)


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--base-url", default=DEFAULT_URL)
    parser.add_argument("--expected-sha")
    parser.add_argument("--timeout", type=int, default=900)
    args = parser.parse_args()

    base_url = args.base_url.rstrip("/")
    try:
        health = wait_for_revision(base_url, args.expected_sha, args.timeout)
        verify_mcp(base_url, health)
    except Exception as exc:
        print(f"Production verification failed: {exc}", file=sys.stderr)
        return 1

    print(
        f"Production verified: revision={health.get('revision')} "
        f"profile={health.get('profile', 'full')} tools={health.get('tools')} "
        f"tools_total={health.get('tools_total', health.get('tools'))} url={base_url}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
