"""One selected set, grouped checks, no shared server state."""

import base64
import json
import random
import re
import zlib
from urllib.parse import urlsplit

import pytest
from httpx import ASGITransport, AsyncClient
from starlette.applications import Starlette
from starlette.routing import Route

from vgc_mcp.share import MAX_URL, encode_share, share_fields, share_page, share_snapshot


def build():
    attack = {
        "kind": "survive", "required_probability": 100, "actual_probability": 100,
        "passed": True, "conditions": {"terrain": "grassy"}, "prior_damage": 0,
        "min_remaining_hp": 7, "pair_id": "private label", "roll_pairs_survived": 256,
        "roll_pairs_total": 256,
    }
    return {
        "showdown_paste": "Incineroar @ Chople Berry\nAbility: Intimidate\nSPs: 18 HP / 23 Def / 1 SpD / 24 Spe\nJolly Nature",
        "stats": {"hp": 188, "attack": 135, "defense": 133, "special_attack": 90,
                  "special_defense": 111, "speed": 114},
        "benchmarks": [
            {**attack, "opponent": "sneasler", "opponent_showdown_paste": "Sneasler @ White Herb",
             "move": "close-combat", "damage": "102-121",
             "source": {"intimidate": {"label": "White Herb negates Intimidate"}}},
            {"kind": "outspeed", "opponent": "rillaboom", "required_percentile": 65,
             "speed": 114, "outspeed_percent": 67.62, "tie_percent": 4.42, "passed": True,
             "source": {"month": "2026-11", "rating": 1630, "format": "Reg MC", "url": "private url"}},
            {**attack, "opponent": "rillaboom", "opponent_showdown_paste": "Rillaboom @ Miracle Seed",
             "move": "wood-hammer", "damage": "51-60", "conditions": {"attack_stage": -1}},
            {"kind": "survive", "opponent": "salamence", "move": "draco-meteor",
             "opponent_showdown_paste": "Salamence @ Life Orb", "damage": "153-181",
             "actual_probability": 100, "required_probability": 100, "passed": True},
        ],
        "private_session": "private session",
        "compare_pastes": ["private other team"],
    }


def unpack(url):
    parsed = urlsplit(url)
    assert parsed.path == "/share" and not parsed.query and parsed.fragment.startswith("1.")
    return json.loads(zlib.decompress(base64.urlsafe_b64decode(parsed.fragment[2:] + "===")))


def test_share_only_selected_build_and_group_non_adjacent_pair():
    original = build()
    share = share_fields(original, "Reg MC")
    assert 0 < len(share["share_url"]) <= MAX_URL
    assert 0 < len(share["share_text"]) < 2000
    data = unpack(share["share_url"])
    assert "private" not in json.dumps(data) + share["share_text"]
    assert data["paste"] == original["showdown_paste"]
    assert data["stats"][0] == 188
    pair, speed, single = data["checks"]
    assert "together" in pair["title"] and "256/256" in pair["result"]
    assert "7 HP" in pair["result"] and "attack stage -1" in pair["details"]
    assert "White Herb" in pair["details"] and "Miracle Seed" in pair["details"]
    assert "White Herb negates Intimidate" in pair["details"] and "terrain grassy" in pair["details"]
    assert "67.62%" in speed["result"] and "4.42%" in speed["result"]
    assert "2026-11" in speed["details"]
    assert "Draco Meteor" in single["title"] and "Life Orb" in single["details"]
    assert share["share_text"].count("256/256") == 1
    assert "White Herb" in share["share_text"] and "target 65%" in share["share_text"]


def test_selective_share_strips_private_details_before_encoding_and_keeps_pair():
    original = build()
    original["benchmarks"][0]["conditions"].update(
        attacker_item="private item", is_critical=True, reflect_up=True, move_hits=3,
    )
    snapshot = share_snapshot(original)
    share = encode_share(snapshot, [1], hide_opponents=True)
    data = unpack(share["share_url"])
    assert data["opponents_hidden"] and data["subject_id"] == "incineroar"
    pair, = data["checks"]
    assert pair["opponent_ids"] == ["sneasler", "rillaboom"]
    assert "is critical True" in pair["details"] and "reflect up True" in pair["details"]
    assert "move hits 3" in pair["details"] and "Some battle settings are hidden" in pair["details"]
    for text in (json.dumps(data), share["share_text"]):
        assert all(part in text for part in ("Chople Berry", "Close Combat", "Wood Hammer", "attack stage -1"))
        assert all(part not in text for part in ("private", "White Herb", "Miracle Seed", "public_details",
                                                 "Salamence", "67.62%"))
    assert "White Herb" in encode_share(snapshot, [1])["share_text"]
    for invalid in ([], [0], [4]):
        with pytest.raises(ValueError):
            encode_share(snapshot, invalid)


def test_share_general_single_target_and_missed_goal():
    data = build()
    data["benchmarks"] = [
        {"kind": "outspeed", "speed": 114, "opponent": "mew", "opponent_speed": 114, "passed": False,
         "opponent_showdown_paste": "Mew"},
        {"kind": "ko", "opponent": "mew", "move": "tackle", "damage": "6-12",
         "actual_probability": 0, "required_probability": 100, "passed": False},
    ]
    share = share_fields(data)
    speed, ko = unpack(share["share_url"])["checks"]
    assert not speed["passed"] and "114 vs 114" in speed["result"]
    assert not ko["passed"] and "KO Mew" in ko["title"]
    assert share["share_text"].count("MISS") == 2


def test_oversized_detail_omits_url_and_keeps_short_discord_summary():
    for text in ("A" * 16385, random.Random(1).randbytes(3000).hex()):
        original = build()
        original["benchmarks"][0]["opponent_showdown_paste"] = text
        share = share_fields(original)
        assert not share["share_url"]
        assert "256/256" in share["share_text"]
        assert len(share["share_text"]) < 2000


async def test_share_viewer_is_static_and_does_not_reflect_input():
    app = Starlette(routes=[Route("/share", share_page, methods=["GET"])])
    async with AsyncClient(transport=ASGITransport(app=app), base_url="https://test") as client:
        response = await client.get("/share?paste=MY_SECRET_SET")
        assert response.status_code == 200
        assert "MY_SECRET_SET" not in response.text
        assert "set-cookie" not in response.headers
        assert "no-referrer" == response.headers["referrer-policy"]
        csp = response.headers["content-security-policy"]
        assert "default-src 'none'" in csp and "frame-ancestors 'none'" in csp
        assert "img-src https://play.pokemonshowdown.com/sprites/;" in csp
        assert "/*VGC_DEX*/" not in response.text and '"incineroar":"incineroar"' in response.text
        nonce = re.search(r'<script nonce="([^"]+)">', response.text)[1]
        assert f"'nonce-{nonce}'" in csp and "unsafe-inline" not in csp
        assert nonce not in (await client.get("/share")).text
        assert (await client.post("/share")).status_code == 405
