"""Build src/vgc_mcp/ui/i18n_names.json: official localized names from PokeAPI's CSVs.

Run once at dev time (needs network); the server and tests only read the JSON.
Source: https://github.com/PokeAPI/pokeapi/tree/master/data/v2/csv

Kept lean: every species, every move, VGC-relevant held items (berries, held,
choice, type-boosting, plates, species items, Mega Stones, memories), every
ability, nature and type. Each entry is a list in LANGS order; "" means no
official name (callers fall back to English). Japanese uses PokeAPI language
11 ("ja"); kana-only names (language 1, "ja-Hrkt") that differ are kept as
input aliases.
"""

from __future__ import annotations

import csv
import io
import json
from pathlib import Path

import httpx

BASE = "https://raw.githubusercontent.com/PokeAPI/pokeapi/master/data/v2/csv/"
LANGS = ["en", "ja", "es", "ko", "fr", "de", "it", "zh-Hans", "zh-Hant"]
LANG_IDS = {"en": 9, "ja": 11, "es": 7, "ko": 3, "fr": 5, "de": 6, "it": 8, "zh-Hans": 12, "zh-Hant": 4}
KANA_ID = 1
# item_categories.csv identifiers worth offering as held items in VGC
HELD_CATEGORIES = {
    "medicine", "in-a-pinch", "picky-healing", "type-protection", "held-items", "choice",
    "bad-held-items", "plates", "species-specific", "type-enhancement", "mega-stones", "memories",
}
# Held items PokeAPI files under other categories (evolution, event, ...).
EXTRA_ITEMS = {"kings-rock", "kee-berry", "maranga-berry", "griseous-core", "adamant-crystal", "lustrous-globe"}
# kind -> (entity csv, names csv, id column in names csv)
KINDS = {
    "species": ("pokemon_species.csv", "pokemon_species_names.csv", "pokemon_species_id"),
    "move": ("moves.csv", "move_names.csv", "move_id"),
    "item": ("items.csv", "item_names.csv", "item_id"),
    "ability": ("abilities.csv", "ability_names.csv", "ability_id"),
    "nature": ("natures.csv", "nature_names.csv", "nature_id"),
    "type": ("types.csv", "type_names.csv", "type_id"),
}
OUT = Path(__file__).resolve().parents[1] / "src/vgc_mcp/ui/i18n_names.json"


def rows(client: httpx.Client, name: str) -> list[dict[str, str]]:
    r = client.get(BASE + name)
    r.raise_for_status()
    return list(csv.DictReader(io.StringIO(r.text)))


def main() -> None:
    out: dict = {"source": BASE, "langs": LANGS, "ja_kana": {}}
    with httpx.Client(timeout=60, follow_redirects=True) as client:
        held = {r["id"] for r in rows(client, "item_categories.csv") if r["identifier"] in HELD_CATEGORIES}
        for kind, (entities, names, id_col) in KINDS.items():
            ents = rows(client, entities)
            if kind == "item":
                ents = [e for e in ents if e["category_id"] in held or e["identifier"] in EXTRA_ITEMS]
            if kind in ("move", "ability", "type"):
                ents = [e for e in ents if int(e["id"]) < 10000]  # drop shadow/unknown entries
            ids = {e["id"]: e["identifier"] for e in ents}
            table: dict[str, list[str]] = {ident: [""] * len(LANGS) for ident in ids.values()}
            kana: dict[str, str] = {}
            by_lang = {v: LANGS.index(k) for k, v in LANG_IDS.items()}
            for r in rows(client, names):
                ident = ids.get(r[id_col])
                if ident is None:
                    continue
                lang = int(r["local_language_id"])
                if lang in by_lang:
                    table[ident][by_lang[lang]] = r["name"]
                elif lang == KANA_ID:
                    kana[ident] = r["name"]
            ja = LANGS.index("ja")
            out[kind] = {k: v for k, v in sorted(table.items()) if any(v)}
            out["ja_kana"][kind] = {k: n for k, n in sorted(kana.items()) if k in out[kind] and n != out[kind][k][ja]}
    OUT.write_text(json.dumps(out, ensure_ascii=False, separators=(",", ":")) + "\n", encoding="utf-8")
    counts = ", ".join(f"{len(out[k])} {k}" for k in KINDS)
    print(f"Wrote {OUT.name} ({OUT.stat().st_size // 1024} KB): {counts}")


if __name__ == "__main__":
    main()
