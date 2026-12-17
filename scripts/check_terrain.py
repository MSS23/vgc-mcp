"""Check four battle rules through the hosted core calculator.

Run with python scripts/check_terrain.py --base-url http://127.0.0.1:8000
or omit --base-url for production. All sets use Hardy and zero Champions SPs.
"""

import argparse

import verify_production as mcp

ABILITIES = {
    "incineroar": "blaze",
    "rillaboom": "overgrow",
    "salamence": "moxie",
    "indeedee": "synchronize",
    "raichu": "lightning-rod",
}

# Damage ranges are in HP. Expanding Force reaches 156 effective BP and 97
# base damage here. With two targets, 97 becomes 73 before randomness and STAB.
CASES = (
    # Attacker, move, defender, terrain, multiple targets, expected range
    ("incineroar", "fake-out", "rillaboom", "psychic", False, (0, 0)),
    ("incineroar", "fake-out", "salamence", "psychic", False, (21, 25)),
    ("indeedee", "expanding-force", "rillaboom", "psychic", False, (123, 145)),
    ("indeedee", "expanding-force", "rillaboom", "psychic", True, (93, 109)),
    ("indeedee", "expanding-force", "rillaboom", None, True, (63, 75)),
    ("salamence", "draco-meteor", "salamence", "misty", False, (192, 228)),
    ("salamence", "draco-meteor", "rillaboom", "misty", False, (54, 64)),
    ("raichu", "thunderbolt", "raichu", None, False, (0, 0)),
    ("raichu", "thunderbolt", "rillaboom", None, False, (31, 37)),
)


def run(base_url: str) -> None:
    url = base_url.rstrip("/") + "/mcp"
    session = mcp._open_session(url)
    failures = 0
    try:
        for i, (attacker, move, defender, terrain, spread, expected) in enumerate(CASES, start=3):
            args = {
                "attacker_name": attacker, "defender_name": defender, "move_name": move,
                "attacker_ability": ABILITIES[attacker], "defender_ability": ABILITIES[defender],
                "attacker_nature": "hardy", "defender_nature": "hardy",
                "attacker_sps": "0/0/0/0/0/0", "defender_sps": "0/0/0/0/0/0",
                "use_smogon_spreads": False, "terrain": terrain, "is_spread": spread,
            }
            response = mcp._call_tool(url, session, i, "calculate_damage_output", args)
            damage = mcp._tool_payload(response)["damage"]
            actual = damage["min"], damage["max"]
            case = f"{attacker} {move} vs {defender} ({terrain or 'clear'}, is_spread={spread})"
            if actual != expected:
                print(f"FAIL {case} got {actual}, expected {expected}")
                failures += 1
            else:
                print(f"PASS {case} {actual[0]}-{actual[1]} HP")
    finally:
        mcp._close_session(url, session)
    if failures:
        raise SystemExit(f"{failures} of {len(CASES)} damage checks failed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--base-url", default=mcp.DEFAULT_URL, help="Service origin without /mcp")
    run(parser.parse_args().base_url)
