"""Card languages: localized Pokemon/move/item/ability/nature/type names and UI labels.

Names come from ``i18n_names.json`` (official names from PokeAPI's CSVs, built
by ``scripts/build_i18n_names.py``); card labels from ``i18n_strings.json``,
which is also inlined into every card so the language selector switches labels
without a round trip. Localized input names map to canonical English ids before
the damage engine sees them.
"""

from __future__ import annotations

import json
import math
import re
import unicodedata
from functools import lru_cache
from importlib.resources import files
from typing import Any, Optional

LANGS = ("en", "ja", "es", "ko", "fr", "de", "it", "zh-Hans", "zh-Hant")
KINDS = ("species", "move", "item", "ability", "nature", "type")
_ALIASES = {
    "jp": "ja", "ja-jp": "ja", "ja-hrkt": "ja", "kr": "ko", "ko-kr": "ko",
    "zh": "zh-Hans", "zh-cn": "zh-Hans", "zh-sg": "zh-Hans", "zh-hans": "zh-Hans",
    "zh-tw": "zh-Hant", "zh-hk": "zh-Hant", "zh-mo": "zh-Hant", "zh-hant": "zh-Hant",
}


def _read(name: str) -> Any:
    return json.loads(files("vgc_mcp.ui").joinpath(name).read_text(encoding="utf-8"))


@lru_cache(maxsize=1)
def names_data() -> dict[str, Any]:
    return _read("i18n_names.json")  # type: ignore[no-any-return]


@lru_cache(maxsize=1)
def strings() -> dict[str, dict[str, str]]:
    return _read("i18n_strings.json")  # type: ignore[no-any-return]


def strings_json() -> str:
    """Compact label table for inlining into the card HTML."""
    return json.dumps(strings(), ensure_ascii=False, separators=(",", ":"))


def resolve_lang(code: Optional[str]) -> Optional[str]:
    """'ja-JP' -> 'ja', 'zh-TW' -> 'zh-Hant'; None for unknown codes."""
    if not code:
        return None
    c = code.strip().replace("_", "-")
    if c in LANGS:
        return c
    low = c.lower()
    if low in _ALIASES:
        return _ALIASES[low]
    base = low.split("-")[0]
    return base if base in LANGS else None


def t(lang: str, key: str, **kw: Any) -> str:
    """UI label in ``lang`` (English fallback), with ``{name}`` placeholders filled."""
    table = strings()
    text = table.get(lang, {}).get(key) or table["en"].get(key, key)
    return text.format(**kw) if kw else text


def fold(name: str) -> str:
    """Case-, width- and punctuation-insensitive key: NFKC, casefold, no spaces/hyphens/dots."""
    s = unicodedata.normalize("NFKC", name).casefold()
    return re.sub(r"[\s\-_'’.·・:]", "", s)


@lru_cache(maxsize=1)
def _reverse() -> dict[str, dict[str, dict[str, str]]]:
    """kind -> language -> folded name -> canonical id. One index per language, so
    French "Charge" (Tackle) never collides with English "Charge"."""
    data = names_data()
    out: dict[str, dict[str, dict[str, str]]] = {k: {lang: {} for lang in LANGS} for k in KINDS}
    for kind in KINDS:
        for ident, names in data[kind].items():
            for lang, name in zip(LANGS, names):
                if name:
                    out[kind][lang].setdefault(fold(name), ident)
        for ident, name in data["ja_kana"].get(kind, {}).items():
            out[kind]["ja"].setdefault(fold(name), ident)
    return out


def _lookup(kind: str, key: str, lang: Optional[str] = None) -> Optional[tuple[str, str]]:
    """(id, language) for a folded name: the requested language first, then English,
    then the other languages in LANGS order."""
    idx = _reverse()[kind]
    order = ([lang] if lang in idx else []) + [code for code in LANGS if code != lang]
    for code in order:
        ident = idx[code].get(key)
        if ident:
            return ident, code
    return None


def to_canonical(kind: str, value: Optional[str], lang: Optional[str] = None) -> tuple[Optional[str], Optional[str]]:
    """Localized or English name -> (canonical id, matched language).

    ``lang`` (the caller's requested language) wins ties: with lang="fr",
    "Charge" is Tackle; without it, English "Charge". Unknown names come back
    unchanged with language None, so English ids, Showdown forms
    ('Urshifu-Rapid-Strike') and typos reach the existing normalizers and
    their errors exactly as before.
    """
    if not value or not value.strip():
        return value, None
    hit = _lookup(kind, fold(value), lang)
    if hit is None:
        return value, None
    return hit


def local_name(kind: str, ident: Optional[str], lang: str) -> Optional[str]:
    """Official name of ``ident`` in ``lang``; English, then ``ident`` as given, if missing.

    Species forms keep their suffix: 'urshifu-rapid-strike' -> 'ウーラオス (Rapid Strike)'.
    """
    if not ident:
        return ident
    table = names_data()[kind]
    key = fold(ident) if kind != "species" else ident.lower().replace(" ", "-")
    if kind != "species":
        slug = ident.lower().replace(" ", "-")
        hit = None if slug in table else _lookup(kind, key, "en")  # ids first, then English names
        entry = table.get(slug) or (table.get(hit[0]) if hit else None)
        if entry is None:
            return ident
        i = LANGS.index(lang) if lang in LANGS else 0
        return entry[i] or entry[0] or ident
    parts = key.split("-")
    for cut in range(len(parts), 0, -1):
        entry = table.get("-".join(parts[:cut]))
        if entry:
            i = LANGS.index(lang) if lang in LANGS else 0
            base = entry[i] or entry[0]
            suffix = " ".join(p.title() for p in parts[cut:])
            return f"{base} ({suffix})" if suffix else base
    return ident


def detect_lang(langs: list[Optional[str]]) -> str:
    """First non-English language among matched inputs; 'en' when none."""
    return next((lang for lang in langs if lang and lang != "en"), "en")


def ko_text(lang: str, ohko: float, two: float, min_damage: int, max_damage: int, hp: int) -> str:
    """Localized KO verdict from the roll odds (mirrors koText in the card)."""
    if max_damage <= 0:
        return t(lang, "immune")
    if ohko >= 100:
        return t(lang, "ko_ohko")
    if ohko > 0:
        return t(lang, "ko_ohko_p", p=f"{ohko:g}%")
    if two >= 100:
        return t(lang, "ko_2hko")
    if two > 0:
        return t(lang, "ko_2hko_p", p=f"{two:g}%")
    return t(lang, "ko_nhko", n=math.ceil(hp / min_damage)) if min_damage > 0 else t(lang, "immune")
