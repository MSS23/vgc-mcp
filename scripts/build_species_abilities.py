"""Build src/vgc_mcp_core/data/species_abilities.json: every Pokemon's abilities.

Run once at dev time (needs network); the server and tests only read the JSON,
so the damage card's Ability dropdown never waits on PokeAPI or Smogon.
Source: https://github.com/PokeAPI/pokeapi/tree/master/data/v2/csv

Keys are PokeAPI pokemon identifiers (forms and Megas included, e.g.
"urshifu-rapid-strike", "garchomp-mega"); values are ability identifiers in
slot order (1, 2, hidden), the same ids PokeAPI's /pokemon endpoint returns.
Bare species names whose default form has a suffix ("mimikyu" ->
"mimikyu-disguised") are added as aliases of that default form.
"""

from __future__ import annotations

import csv
import io
import json
from collections import defaultdict
from pathlib import Path

import httpx

BASE = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
OUT = Path(__file__).resolve().parents[1] / "src/vgc_mcp_core/data/species_abilities.json"

# Forms PokeAPI lists with an empty abilities list (so the CSV merge drops them).
# Source: Serebii megaabilities.shtml and the Champions 1.3.0 datamine.
MANUAL_OVERRIDES: dict[str, list[str]] = {
    "heatran-mega": ["water-compaction"],
    "tatsugiri-curly-mega": ["special-order"],
    "tatsugiri-droopy-mega": ["special-order"],
    "tatsugiri-stretchy-mega": ["special-order"],
}


def rows(client: httpx.Client, name: str) -> list[dict[str, str]]:
    r = client.get(BASE + name)
    r.raise_for_status()
    return list(csv.DictReader(io.StringIO(r.text)))


def main() -> None:
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        pokemon = rows(client, "pokemon.csv")
        mons = {r["id"]: r["identifier"] for r in pokemon}
        species = {r["id"]: r["identifier"] for r in rows(client, "pokemon_species.csv")}
        abilities = {r["id"]: r["identifier"] for r in rows(client, "abilities.csv")}
        slots: dict[str, list[tuple[int, str]]] = defaultdict(list)
        for r in rows(client, "pokemon_abilities.csv"):
            if r["pokemon_id"] in mons and r["ability_id"] in abilities:
                slots[mons[r["pokemon_id"]]].append((int(r["slot"]), abilities[r["ability_id"]]))
    data = {
        mon: list(dict.fromkeys(a for _, a in sorted(pairs)))
        for mon, pairs in sorted(slots.items())
    }
    # Bare species names ("mimikyu", "aegislash") resolve to their default form.
    for r in pokemon:
        base = species.get(r["species_id"])
        if r["is_default"] == "1" and base and base not in data and r["identifier"] in data:
            data[base] = data[r["identifier"]]
    data.update(MANUAL_OVERRIDES)
    data = dict(sorted(data.items()))
    out = {"source": BASE, "pokemon": data}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    print(f"wrote {OUT} ({len(data)} pokemon)")


if __name__ == "__main__":
    main()
