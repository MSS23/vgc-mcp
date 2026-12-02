"""Resolve user phrasing into a regulation code.

Users mention regulations in many ways:
- "regulation F", "Reg F", "RegF", "F", "regulation_f"
- "champions", "Pokemon Champions", "Reg MA", "MA", "M-A"

This module turns any of those into a canonical code (e.g. `reg_f`,
`reg_ma_champs`) using a single normalization pipeline plus alias map. It
returns `None` for unrecognized phrasing so callers can decide whether to
prompt or fall back.

The router is the single source of truth for "what regulation did the user
mean?" — both the MCP tool layer and any heuristic auto-selection should go
through `resolve_regulation()` rather than reimplementing string matching.
"""

import re
from typing import Optional

from .regulation_loader import RegulationConfig, get_regulation_config
from .restricted import is_banned, is_restricted

# Canonical aliases: every key is a normalized phrase (lowercase, hyphens and
# spaces collapsed to underscores) -> regulation code in regulations.json.
# Order matters only for documentation; lookup is exact-match.
# Sentinel alias target: resolved to `_champions_code(cfg)` at lookup time.
CHAMPIONS_DEFAULT = "<newest-champions>"

_ALIASES: dict[str, str] = {
    # Reg F (mainline, no restricteds)
    "f": "reg_f",
    "reg_f": "reg_f",
    "regulation_f": "reg_f",
    "reg2026f": "reg_f",
    "vgc_reg_f": "reg_f",
    "vgc_2026_f": "reg_f",

    # Reg G (mainline, 1 restricted)
    "g": "reg_g",
    "reg_g": "reg_g",
    "regulation_g": "reg_g",
    "vgc_reg_g": "reg_g",
    "vgc_2025_g": "reg_g",

    # Reg H (mainline, no restricteds)
    "h": "reg_h",
    "reg_h": "reg_h",
    "regulation_h": "reg_h",
    "vgc_reg_h": "reg_h",
    "vgc_2025_h": "reg_h",
    "no_restricted": "reg_h",

    # Reg I (mainline, future) — alias placeholder; falls through if not in JSON
    "i": "reg_i",
    "reg_i": "reg_i",
    "regulation_i": "reg_i",

    # Reg MA — Pokemon Champions (original roster; reachable via explicit MA wording)
    "ma": "reg_ma_champs",
    "m_a": "reg_ma_champs",
    "reg_ma": "reg_ma_champs",
    "reg_m_a": "reg_ma_champs",
    "regulation_ma": "reg_ma_champs",
    "regulation_m_a": "reg_ma_champs",
    "champions_ma": "reg_ma_champs",
    "champions_reg_ma": "reg_ma_champs",
    "champions_regulation_ma": "reg_ma_champs",
    "ncp_ma": "reg_ma_champs",

    # Reg MB — Pokemon Champions (superset of MA's roster; reachable via explicit MB wording)
    "mb": "reg_mb_champs",
    "m_b": "reg_mb_champs",
    "reg_mb": "reg_mb_champs",
    "reg_m_b": "reg_mb_champs",
    "regulation_mb": "reg_mb_champs",
    "regulation_m_b": "reg_mb_champs",
    "champions_mb": "reg_mb_champs",
    "champions_reg_mb": "reg_mb_champs",
    "champions_regulation_mb": "reg_mb_champs",
    "ncp_mb": "reg_mb_champs",

    # Reg MC — Pokemon Champions (superset of MB's roster)
    "mc": "reg_mc_champs",
    "m_c": "reg_mc_champs",
    "reg_mc": "reg_mc_champs",
    "reg_m_c": "reg_mc_champs",
    "regulation_mc": "reg_mc_champs",
    "regulation_m_c": "reg_mc_champs",
    "champions_mc": "reg_mc_champs",
    "champions_reg_mc": "reg_mc_champs",
    "champions_regulation_mc": "reg_mc_champs",
    "ncp_mc": "reg_mc_champs",

    # Reg MD — Pokemon Champions (superset of MC's roster, first Sub Legendaries)
    "md": "reg_md_champs",
    "m_d": "reg_md_champs",
    "reg_md": "reg_md_champs",
    "reg_m_d": "reg_md_champs",
    "regulation_md": "reg_md_champs",
    "regulation_m_d": "reg_md_champs",
    "champions_md": "reg_md_champs",
    "champions_reg_md": "reg_md_champs",
    "champions_regulation_md": "reg_md_champs",
    "ncp_md": "reg_md_champs",

    # Generic Champions phrasing -> the newest Champions regulation in
    # regulations.json (resolved at lookup time by `_champions_code`), so a reg
    # appended by scripts/sync_regulations.py becomes the default with no edit here.
    "champions": CHAMPIONS_DEFAULT,
    "pokemon_champions": CHAMPIONS_DEFAULT,
    "champs": CHAMPIONS_DEFAULT,
    "ncp": CHAMPIONS_DEFAULT,
    "gen10": CHAMPIONS_DEFAULT,
    "gen_10": CHAMPIONS_DEFAULT,
}


def _champions_code(cfg: RegulationConfig) -> Optional[str]:
    """The Champions regulation live today (by its dates), or None.

    Falls back to the newest Champions reg by start_date when none has started
    yet. Generic "champions" phrasing and Mega-based detection resolve here;
    older Champions regs stay reachable only via explicit "Reg MB" / "MA" wording.
    """
    active = cfg.active_regulation("champions")
    if active:
        return active
    champs = [c for c in cfg.list_regulation_codes() if cfg.get_format_system(c) == "champions"]
    if not champs:
        return None
    return max(champs, key=lambda c: (cfg.get_regulation(c).get("start_date") or "", c))


def _normalize(phrase: str) -> str:
    """Lowercase + collapse whitespace/hyphens to underscores."""
    s = phrase.strip().lower()
    s = re.sub(r"[\s\-]+", "_", s)
    s = re.sub(r"_+", "_", s).strip("_")
    return s


def resolve_regulation(
    phrase: str,
    config: Optional[RegulationConfig] = None,
) -> Optional[str]:
    """Map a user phrase like 'Reg I' or 'champions' to a regulation code.

    Steps (first match wins):
    1. Exact code lookup against `regulations.json` (e.g. "reg_f", "reg_ma_champs")
    2. Alias table lookup (covers "champions", "ma", "F", "regulation g", etc.)
    3. Pattern fallback: a single letter/`reg_<letter>` -> `reg_<letter>` if that
       code exists in the loaded config (handles future regs without an explicit alias)

    Returns None if no rule matches.
    """
    if not phrase:
        return None
    cfg = config or get_regulation_config()
    available = set(cfg.list_regulation_codes())

    norm = _normalize(phrase)
    if not norm:
        return None

    # 1. Exact code
    if norm in available:
        return norm

    # 2. Alias table
    aliased = _ALIASES.get(norm)
    if aliased == CHAMPIONS_DEFAULT:
        return _champions_code(cfg)
    if aliased and aliased in available:
        return aliased

    # 3. Pattern fallback: "reg f" / "regulation_f" / "f" -> reg_f and
    # "reg mc" / "regulation m-c" / "mc" -> reg_mc_champs, if that code exists.
    # This is what makes a regulation added only to regulations.json selectable.
    m = re.fullmatch(r"(?:reg(?:ulation)?_?)?m_?([a-z])", norm)
    if m:
        candidate = f"reg_m{m.group(1)}_champs"
        if candidate in available:
            return candidate
    m = re.fullmatch(r"(?:reg(?:ulation)?_?)?([a-z])", norm)
    if m:
        candidate = f"reg_{m.group(1)}"
        if candidate in available:
            return candidate

    return None


def _is_mega_form(name: str) -> bool:
    """A Pokemon name suggests a Mega form (e.g. `kangaskhan-mega`, `mega-charizard-x`)."""
    n = name.lower().strip().replace(" ", "-")
    return "-mega" in n or n.startswith("mega-") or n.endswith("-mega-x") or n.endswith("-mega-y")


# Restricted-format preference order: when multiple regulations match a given
# restricted-count, prefer the one most aligned with the real-world 2026 VGC
# progression (where F = 0 restricteds, G = 1, H = 0/no-items, I = 2, MA = NCP).
# These keys are consulted by `infer_format_from_pokemon` to pick a primary
# answer when the data alone leaves multiple regs as valid candidates.
_PREFERENCE_BY_RESTRICTED_COUNT: dict[int, list[str]] = {
    0: ["reg_f", "reg_h"],          # Reg F is the newest mainline 0-restrict format; H is older
    1: ["reg_g"],                   # Only mainline 1-restrict format
    2: ["reg_i"],                   # The 2-restrict format
}


def infer_format_from_pokemon(
    pokemon_names: list[str],
    config: Optional[RegulationConfig] = None,
    *,
    items: Optional[list[Optional[str]]] = None,
    sp_spread: bool = False,
) -> dict:
    """Guess which regulation a team belongs to from the Pokemon mentioned.

    "The Champions reg" below is the one live today by its dates (`_champions_code`).

    Heuristics, in order:
    1. Any Mega form, any held Mega Stone (`items`), or a Stat Point spread
       (`sp_spread`: an `SPs:` line, or an `EVs:` line on the 0-32 / 66 scale)
       -> the Champions reg. Megas and SPs exist only in Champions.
    2. Any name in the Champions allowlist BUT illegal in mainline (e.g. an
       NCP-only mon) -> the Champions reg.
    3. Count Pokemon that are restricted in mainline regs:
       - 0 restricteds -> the regulation live today when every name is legal
         there (Champions since April 2026), else `reg_f`, then `reg_h`
       - 1 restricted  -> `reg_g`
       - 2+ restricteds -> `reg_i`
    4. If a mentioned Pokemon is banned in every regulation -> return None
       primary with a `notes` field flagging the illegal mention.

    Returns:
        {
            "regulation": "reg_g" | None,
            "confidence": "high" | "medium" | "low",
            "reasons": [str, ...],
            "alternatives": [reg_code, ...],
            "restricted_seen": [pokemon_name, ...],
            "illegal_seen": [pokemon_name, ...],
        }
    """
    cfg = config or get_regulation_config()
    available = cfg.list_regulation_codes()

    norm_names = [n.lower().strip().replace(" ", "-") for n in pokemon_names if n]
    reasons: list[str] = []
    illegal_seen: list[str] = []

    champ_code = _champions_code(cfg)

    # 1. Mega forms, Mega Stones or Stat Point spreads => Champions
    from ..calc.mega_evolution import is_mega_stone

    megas = [n for n in norm_names if _is_mega_form(n)]
    stones = [i for i in (items or []) if is_mega_stone(i)]
    if megas:
        reasons.append(
            f"Mega form(s) detected ({', '.join(megas)}) — Megas are Champions-only."
        )
    if stones:
        reasons.append(
            f"Mega Stone(s) held ({', '.join(str(s) for s in stones)}) — Megas are Champions-only."
        )
    if sp_spread:
        reasons.append(
            "Stat Point spread (0-32 per stat, 66 total) — Stat Points are Champions-only."
        )
    if reasons and champ_code:
        return {
            "regulation": champ_code,
            "confidence": "high",
            "reasons": reasons,
            "alternatives": [],
            "restricted_seen": [],
            "illegal_seen": [],
        }

    # 2. Pokemon legal in Champions but absent from mainline => Champions.
    # We approximate "absent from mainline" by checking the union of all
    # mainline regs' banned + restricted lists; if the mon isn't legal in any
    # mainline format and IS in Champions, it must be Champions.
    if champ_code:
        champ_legal = cfg.get_legal_pokemon(champ_code)
        mainline_codes = [c for c in available if cfg.get_format_system(c) == "mainline"]
        # A Pokemon is "mainline-legal" if it's NOT banned and NOT in any reg's
        # banned list. Banned lists are uniform across regs, so it's enough to
        # check one. If any mentioned mon is banned mainline but legal in champs,
        # that's a strong Champions signal.
        for n in norm_names:
            if n in champ_legal:
                # Banned in mainline?
                banned_mainline = any(cfg.is_pokemon_banned(n, c) for c in mainline_codes)
                if banned_mainline:
                    reasons.append(
                        f"{n!r} is in the Champions allowlist but banned in mainline — Champions only."
                    )
                    return {
                        "regulation": champ_code,
                        "confidence": "high",
                        "reasons": reasons,
                        "alternatives": [],
                        "restricted_seen": [],
                        "illegal_seen": [],
                    }

    # 3. Count restricteds against any mainline reg's restricted list (they're
    # the same across regs, so use the first available).
    mainline_codes = [c for c in available if cfg.get_format_system(c) == "mainline"]
    if not mainline_codes:
        return {
            "regulation": None,
            "confidence": "low",
            "reasons": ["No mainline regulations defined in regulations.json."],
            "alternatives": [],
            "restricted_seen": [],
            "illegal_seen": [],
        }

    # Use the base-form-aware helpers so short form names ("calyrex-shadow")
    # match the full restricted-list keys ("calyrex-shadow-rider"). Plain set
    # membership would miss them and mis-route the team.
    reg_code = mainline_codes[0]
    restricteds_seen = [n for n in norm_names if is_restricted(n, reg_code)]
    illegal_seen = [n for n in norm_names if is_banned(n, reg_code)]

    if illegal_seen:
        reasons.append(
            f"Mentioned Pokemon is banned in all mainline regs: {', '.join(illegal_seen)}. "
            f"This may be a Champions team or a typo."
        )

    n_restricted = len(restricteds_seen)
    bucket = min(n_restricted, 2)  # 2+ all map to the 2-restrict bucket
    preferred = _PREFERENCE_BY_RESTRICTED_COUNT.get(bucket, [])
    primary: Optional[str] = None
    alternatives: list[str] = []
    for code in preferred:
        if code in available:
            if primary is None:
                primary = code
            else:
                alternatives.append(code)

    # If none of the preferred codes exist, fall back to ANY mainline reg with
    # the matching restricted_limit.
    if primary is None:
        for code in mainline_codes:
            if cfg.get_restricted_limit(code) == bucket:
                primary = code
                break

    if restricteds_seen:
        reasons.append(
            f"{len(restricteds_seen)} restricted Pokemon mentioned ({', '.join(restricteds_seen)}) — "
            f"matches a {bucket}-restricted format."
        )
    else:
        reasons.append(
            "No restricted Pokemon mentioned — matches a 0-restricted format."
        )

    # A 0-restricted team whose every Pokemon is legal in Champions could be
    # either format. Use is_pokemon_legal (base-form / mega-suffix aware) so
    # legal form names ("rotom-wash", "manectric-mega") count. When the
    # regulation live today is Champions (SV left official play in June 2026),
    # Champions becomes the answer and the mainline regs the alternatives;
    # otherwise Champions is only offered as an alternative.
    if (
        bucket == 0
        and not illegal_seen
        and champ_code
        and primary != champ_code
        and norm_names
        and all(cfg.is_pokemon_legal(n, champ_code) for n in norm_names)
    ):
        if cfg.get_format_system(cfg.active_regulation()) == "champions":
            alternatives = [c for c in [primary, *alternatives] if c and c != champ_code]
            primary = champ_code
            reasons.append(
                f"Every Pokemon is legal in {champ_code}, the regulation live today."
            )
        elif champ_code not in alternatives:
            alternatives.append(champ_code)
            reasons.append(
                "All mentioned Pokemon are also legal in Pokemon Champions — "
                "consider it if this is a recent team."
            )

    confidence = "high" if restricteds_seen else "medium"
    if illegal_seen:
        confidence = "low"

    return {
        "regulation": primary,
        "confidence": confidence,
        "reasons": reasons,
        "alternatives": alternatives,
        "restricted_seen": restricteds_seen,
        "illegal_seen": illegal_seen,
    }


def auto_detect_regulation(
    pokemon_names: list[str],
    config: Optional[RegulationConfig] = None,
    *,
    items: Optional[list[Optional[str]]] = None,
    sp_spread: bool = False,
) -> dict:
    """Auto-detect the regulation from mentioned Pokemon and apply it.

    This is the zero-config entry point — call it from any tool that takes
    Pokemon names as input. Behavior:

    - If the user already explicitly set the session regulation
      (`set_session_regulation` invoked directly or via wording), this is a
      no-op that returns `{"action": "skipped", ...}` so the existing choice
      is respected.
    - Otherwise runs `infer_format_from_pokemon` and, if confidence is
      high or medium, sets the session regulation as a side effect (with
      `by_user=False` so a later explicit set still wins).
    - Records the result on the config so tool responses can surface
      `regulation_auto_detected` and tell the user what happened.

    Returns a dict with: `action` ("set" | "skipped" | "low_confidence"),
    plus the inference fields (`regulation`, `confidence`, `reasons`,
    `alternatives`, etc.). Tools should pass the returned dict through to
    their response so the user sees what the server inferred.
    """
    cfg = config or get_regulation_config()

    if cfg.session_set_explicitly:
        return {
            "action": "skipped",
            "reason": "session regulation was set explicitly — keeping it",
            "regulation": cfg.current_regulation,
        }

    result = infer_format_from_pokemon(pokemon_names, cfg, items=items, sp_spread=sp_spread)
    primary = result.get("regulation")
    confidence = result.get("confidence", "low")

    if primary and confidence in ("high", "medium"):
        cfg.set_session_regulation(primary, by_user=False)
        result["action"] = "set"
        cfg.record_auto_detection(result)
        return result

    result["action"] = "low_confidence"
    cfg.record_auto_detection(result)
    return result


def describe_regulation(code: str, config: Optional[RegulationConfig] = None) -> dict:
    """Return a small dict describing the regulation's format system + key caps.

    Useful for tool responses that confirm what the user just selected.
    """
    cfg = config or get_regulation_config()
    reg = cfg.get_regulation(code)
    fmt = cfg.get_format_system(code)
    payload: dict = {
        "code": code,
        "name": reg.get("name", code),
        "format_system": fmt,
        "smogon_formats": cfg.get_smogon_formats(code),
        "default_smogon_rating": cfg.get_default_smogon_rating(code),
        "legality_mode": cfg.get_legality_mode(code),
    }
    if fmt == "champions":
        payload["sp_limits"] = cfg.get_sp_limits(code)
        payload["stat_units"] = "Stat Points (SPs)"
        payload["max_per_stat"] = 32
        payload["max_total"] = 66
    else:
        payload["stat_units"] = "EVs"
        payload["max_per_stat"] = 252
        payload["max_total"] = 508
    return payload
