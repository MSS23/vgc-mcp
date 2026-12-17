"""MCP Apps render tools: interactive cards for damage, teams and speed.

These are presentation tools. The data tools (calculate_damage_output,
validate_team_legality, compare_speed, ...) stay UI-free; a render tool reuses
the same engines, then returns the full result twice: as ``structuredContent``
for the card and as a Markdown text block with every value the card shows, so
clients without MCP Apps lose nothing.
"""

from __future__ import annotations

import asyncio
import difflib
import itertools
import json
import logging
import re
from functools import lru_cache
from importlib.resources import files
from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from vgc_mcp.share import encode_share, share_snapshot
from vgc_mcp.ui import register_ui_resources, tool_meta
from vgc_mcp.ui.i18n import (
    LANGS,
    detect_lang,
    ko_text,
    local_name,
    names_data,
    resolve_lang,
    t,
    to_canonical,
)
from vgc_mcp.ui.sprites import sprite_url, sprite_urls
from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.calc.conversion import (
    EV_MAX_PER_STAT,
    EV_MAX_TOTAL,
    SP_MAX_PER_STAT,
    SP_MAX_TOTAL,
)
from vgc_mcp_core.calc.mega_evolution import MEGA_STONE_SPECIES, is_mega_stone
from vgc_mcp_core.calc.roll_math import (
    SURVIVAL_THRESHOLDS,
    rolls_ko,
    rolls_survived,
    speed_to_beat,
    two_hit_ko_chance,
)
from vgc_mcp_core.calc.speed_control import apply_speed_modifier, apply_stage_modifier
from vgc_mcp_core.calc.stats import calculate_speed
from vgc_mcp_core.calc.stats_champions import calculate_speed_sp
from vgc_mcp_core.data.abilities import species_abilities
from vgc_mcp_core.formats.showdown import (
    ParsedPokemon,
    ShowdownParseError,
    export_pokemon_to_showdown,
    format_showdown_species,
    has_sp_spread,
    parse_showdown_pokemon,
    parsed_to_pokemon_build,
    pokemon_build_to_showdown,
)
from vgc_mcp_core.models.move import GEN9_SPECIAL_MOVES
from vgc_mcp_core.models.pokemon import Nature, PokemonBuild, get_nature_modifier
from vgc_mcp_core.models.preparation import BenchmarkSpec
from vgc_mcp_core.models.team import Team, TeamSlot
from vgc_mcp_core.rules.format_detect import detect_champions_format, inferred_regulation
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.rules.regulation_router import infer_format_from_pokemon, resolve_regulation
from vgc_mcp_core.rules.vgc_rules import get_regulation, validate_team_rules
from vgc_mcp_core.team.manager import TeamManager
from vgc_mcp_core.tools import damage_handlers
from vgc_mcp_core.tools.ability_helpers import intimidate_effect
from vgc_mcp_core.tools.spread_lab import spread_lab
from vgc_mcp_core.utils.errors import ErrorCodes, api_error, error_response
from vgc_mcp_core.utils.normalize import (
    normalize_ability,
    normalize_item,
    normalize_move,
    normalize_pokemon_name,
)

logger = logging.getLogger(__name__)

_STATS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")
_EV_PARAM = {
    "hp": "hp_evs",
    "attack": "atk_evs",
    "defense": "def_evs",
    "special_attack": "spa_evs",
    "special_defense": "spd_evs",
    "speed": "spe_evs",
}

_RENDER_NOTE = (
    "Interactive card in MCP Apps clients (Claude, ChatGPT, others); other clients get the same "
    "values as text. Call it AFTER the underlying data/calc work. Do not repeat the card's contents; "
    "reply with a short takeaway."
)

_RENDER_ANNOTATIONS = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)


def _pretty(value: Optional[str]) -> Optional[str]:
    """'choice-scarf' -> 'Choice Scarf'; already spaced names are left alone."""
    if not value:
        return None
    return value.replace("-", " ").title() if " " not in value else value


def _result(text: str, structured: dict[str, Any]) -> CallToolResult:
    return CallToolResult(content=[TextContent(type="text", text=text)], structuredContent=structured)


def _error(err: dict[str, Any]) -> CallToolResult:
    message = err.get("message") or err.get("error") or "Render failed"
    return CallToolResult(
        content=[TextContent(type="text", text=f"Error: {message}\n\n{json.dumps(err, default=str)}")],
        structuredContent=err,
        isError=True,
    )


def _is_error(result: dict[str, Any]) -> bool:
    return result.get("success") is False or ("error" in result and "damage" not in result)


_SPREAD_RE = re.compile(r"^(?:([a-z]+)\s+)?(\d+(?:\s*/\s*\d+){5})(?:\s*(sps?|evs?))?$", re.I)


def _says_sp(value: Optional[str]) -> bool:
    """True when a spread string carries an explicit SP/SPs unit."""
    m = _SPREAD_RE.match((value or "").strip())
    return bool(m and m.group(3) and m.group(3).lower().startswith("sp"))


def parse_spread(value: Optional[str], *, champions: bool = False) -> dict[str, Any] | None:
    """'[Nature] HP/Atk/Def/SpA/SpD/Spe [SP|EV]' -> {"values", "unit", "nature"}.

    An SP/EV suffix wins. Without one, a Champions calc reads values that are
    all <= 32 as Stat Points and anything larger as EVs (which
    calculate_damage_output converts to SP); mainline always reads EVs.
    Raises ValueError naming the broken cap.
    """
    if value is None or not value.strip():
        return None
    m = _SPREAD_RE.match(value.strip())
    if not m:
        raise ValueError(
            f"spread {value!r} must be six numbers 'HP/Atk/Def/SpA/SpD/Spe', "
            "optionally with a nature before and SP or EV after"
        )
    nature_word, numbers, suffix = m.groups()
    nums = [int(p) for p in numbers.split("/")]
    nature = None
    if nature_word:
        try:
            nature = Nature(nature_word.lower()).value
        except ValueError:
            raise ValueError(f"unknown nature {nature_word!r} in spread {value!r}") from None
    if suffix:
        unit = suffix[:2].upper()
    else:
        unit = "SP" if champions and max(nums) <= SP_MAX_PER_STAT else "EV"
    per, total = (SP_MAX_PER_STAT, SP_MAX_TOTAL) if unit == "SP" else (EV_MAX_PER_STAT, EV_MAX_TOTAL)
    name = "Stat Points" if unit == "SP" else "EVs"
    if max(nums) > per:
        raise ValueError(f"spread {value!r}: {name} must be 0-{per} per stat")
    if sum(nums) > total:
        raise ValueError(f"spread {value!r}: {name} total {sum(nums)} is above {total}")
    if unit == "SP" and not champions:
        raise ValueError(
            f"spread {value!r} is Stat Points, but this calc uses a mainline regulation "
            "with EVs (0-252 per stat, 508 total). Pass EVs, or set a Champions regulation."
        )
    return {"values": dict(zip(_STATS, nums)), "unit": unit, "nature": nature}


# --------------------------------------------------------------------------- editor options

_STAT_ABBR = {"attack": "Atk", "defense": "Def", "special_attack": "SpA",
              "special_defense": "SpD", "speed": "Spe"}


def _nature_options() -> list[dict[str, Any]]:
    out = []
    for n in Nature:
        mods = {s: get_nature_modifier(n, s) for s in _STAT_ABBR}
        plus = next((_STAT_ABBR[s] for s, v in mods.items() if v > 1), None)
        minus = next((_STAT_ABBR[s] for s, v in mods.items() if v < 1), None)
        out.append({"name": n.value.title(), "plus": plus, "minus": minus})
    return out


NATURE_OPTIONS = _nature_options()

# Curated VGC items the editor always offers; usage items and Mega Stones are added per species.
VGC_ITEMS = [
    "Choice Scarf", "Choice Band", "Choice Specs", "Life Orb", "Focus Sash", "Sitrus Berry",
    "Assault Vest", "Leftovers", "Safety Goggles", "Covert Cloak", "Clear Amulet",
    "Booster Energy", "Expert Belt", "Rocky Helmet", "Weakness Policy", "Mirror Herb",
    "Light Clay", "Mystic Water", "Charcoal", "Miracle Seed", "Magnet", "Never-Melt Ice",
    "Black Belt", "Poison Barb", "Soft Sand", "Sharp Beak", "Twisted Spoon", "Silver Powder",
    "Hard Stone", "Spell Tag", "Dragon Fang", "Black Glasses", "Metal Coat", "Silk Scarf",
    "Fairy Feather",
]
_NO_ITEM = {"none", "no-item", "nothing"}
OPTIONS_DEADLINE_S = 3.0  # editor suggestions; well inside the card's 30 s tools/call timeout


def _dedupe(names: list[Optional[str]], cap: int) -> list[str]:
    seen: set[str] = set()
    out = []
    for n in names:
        key = (n or "").lower().replace(" ", "-")
        if n and key not in seen:
            seen.add(key)
            out.append(n)
    return out[:cap]


def mega_stones_for(species: str, reg_code: str) -> list[str]:
    """Legal Mega Stones in ``reg_code`` whose base species is ``species``."""
    base = normalize_pokemon_name(species).split("-mega")[0]
    stones = get_regulation_config().get_legal_mega_stones(reg_code) or set()
    return sorted(
        _pretty(s) or s for s in stones
        if MEGA_STONE_SPECIES.get(s[:-2] if s[-2:] in ("-x", "-y", "-z") else s) == base
    )


# --------------------------------------------------------------------------- engine input


def _item_arg(value: Optional[str]) -> Optional[str]:
    item = normalize_item(value) if value else None
    return None if item in _NO_ITEM else item


def engine_kwargs(args: dict[str, Any], champions: bool) -> dict[str, Any]:
    """render_damage_calc params -> calculate_damage_output kwargs (no toggles/stages).

    Spreads go through parse_spread (raises ValueError): Stat Points as the
    engine's own ``*_sps`` string, EVs as ``*_evs`` (converted to SP by the
    engine in Champions, exactly as calculate_damage_output does).
    """
    atk = parse_spread(args.get("attacker_spread"), champions=champions)
    dfn = parse_spread(args.get("defender_spread"), champions=champions)
    kwargs: dict[str, Any] = {
        "attacker_name": args["attacker_name"],
        "defender_name": args["defender_name"],
        "move_name": args["move_name"],
        "attacker_nature": args.get("attacker_nature") or (atk or {}).get("nature"),
        "defender_nature": args.get("defender_nature") or (dfn or {}).get("nature"),
        "attacker_item": _item_arg(args.get("attacker_item")),
        "defender_item": _item_arg(args.get("defender_item")),
        "attacker_ability": normalize_ability(a) if (a := args.get("attacker_ability")) else None,
        "defender_ability": normalize_ability(d) if (d := args.get("defender_ability")) else None,
        "attacker_tera_type": args.get("attacker_tera_type"),
        "defender_tera_type": args.get("defender_tera_type"),
        "weather": args.get("weather"),
        "terrain": args.get("terrain"),
        "is_spread": args.get("is_spread"),
        "use_smogon_spreads": args.get("use_smogon_spreads", True),
        "num_defender_spreads": 1,
    }
    for side, spread in (("attacker", atk), ("defender", dfn)):
        if not spread:
            continue
        if spread["unit"] == "SP":  # the engine's own Stat Point parameter
            kwargs[f"{side}_sps"] = "/".join(str(spread["values"][st]) for st in _STATS)
        else:
            for stat, value in spread["values"].items():
                kwargs[f"{side}_{_EV_PARAM[stat]}"] = value
    return kwargs


def hits_defense(move_name: str, physical: bool) -> bool:
    """True when the move is resolved against Defense: physical moves, plus the
    special moves calc/damage.py sends at Defense (Psyshock, Psystrike, Secret Sword)."""
    return physical or bool(GEN9_SPECIAL_MOVES.get(normalize_move(move_name), {}).get("targets_physical_defense"))


def investment_grid(champions: bool) -> list[int]:
    """Every investment that can change a stat: 0-32 SP, or EVs 0, 4, 12, ... 252."""
    return list(range(SP_MAX_PER_STAT + 1)) if champions else [0] + list(range(4, EV_MAX_PER_STAT + 1, 8))


# --------------------------------------------------------------------------- damage


def ko_odds(rolls: list[int], hp: int) -> tuple[float, float]:
    """OHKO and 2HKO chance (%) from equally likely rolls."""
    if not rolls or hp <= 0:
        return 0.0, 0.0
    n = len(rolls)
    ohko = 100 * sum(r >= hp for r in rolls) / n
    two = 100 * sum(a + b >= hp for a in rolls for b in rolls) / (n * n)
    return round(ohko, 2), round(two, 2)


def _variant_key(crit: bool, hh: bool, screen: bool) -> str:
    return f"crit{int(crit)}_hh{int(hh)}_screen{int(screen)}"


def _variant_label(crit: bool, hh: bool, screen: bool, screen_label: str) -> str:
    parts = [p for p, on in (("Crit", crit), ("HH", hh), (screen_label, screen)) if on]
    return " + ".join(parts) if parts else "None"


# One percentage rule for the whole card. The engine (and Showdown) truncate
# damage % to one decimal; v1 re-rounded half-up, so the engine headline said
# 76.7% while the badge said 76.8%. Everything now goes through pct_of +
# fmt_pct, mirrored by pctOf / fmtPct in damage-calc.html.


def pct_of(damage: int, hp: int) -> float:
    """Damage as % of HP, truncated to 0.1 exactly like calc/damage.py."""
    return int((damage / hp) * 1000) / 10 if hp > 0 else 0.0


def fmt_pct(x: float) -> str:
    return f"{x:.1f}%"


_pct = fmt_pct


def roll_pct(roll: int, hp: int) -> str:
    """Roll as % of HP, same rule as the card's pctOf."""
    return fmt_pct(pct_of(roll, hp))


def hp_left(percent: float) -> float:
    """HP left (%) after taking ``percent``; 0 on overkill."""
    return max(0.0, round(100 - percent, 1))


def variant_headline(ko_label: str, move: str, defender: str, min_pct: float, max_pct: float) -> str:
    """Headline built from the same numbers the KO badge and HP bar show."""
    if max_pct <= 0:
        return f"Immune: {move} does {fmt_pct(0)} to {defender}"
    return f"{ko_label}: {move} does {fmt_pct(min_pct)}-{fmt_pct(max_pct)} to {defender}"


def effectiveness(multiplier: Any) -> dict[str, Any]:
    """Type effectiveness multiplier -> {multiplier, label, text}."""
    try:
        m = float(multiplier)
    except (TypeError, ValueError):
        m = 1.0
    label = (
        "immune" if m == 0 else "not very effective" if m < 1 else "neutral" if m == 1 else "super effective"
    )
    text = "Immune (0x)" if m == 0 else f"{label[0].upper()}{label[1:]} ({m:g}x)"
    return {"multiplier": m, "label": label, "text": text}


def default_takeaway(
    move: str, defender: str, is_spread: bool, eff: dict[str, Any], variant: dict[str, Any]
) -> str:
    """Server takeaway when the model gives none: real effectiveness and KO result."""
    if eff["label"] == "immune":
        return f"{defender} is immune to {move}."
    spread = "Spread " if is_spread else ""
    return (
        f"{spread}{move} is {eff['label']} ({eff['multiplier']:g}x) against {defender}: "
        f"{variant['ko_label']} ({fmt_pct(variant['min_percent'])}-{fmt_pct(variant['max_percent'])})."
    )


_PASTE_KEYS = ("hp", "atk", "def", "spa", "spd", "spe")


def set_paste(
    species: str, item: Optional[str], ability: Optional[str], tera: Optional[str],
    nature: Optional[str], spread: Optional[str], unit: str, moves: list[str],
) -> str:
    """One Showdown export block with the repo's exporter: an ``SPs:`` line in
    Champions, ``EVs:`` in mainline, plus an explicit ``Level: 50`` line.
    Round-trips through formats.showdown.parse_showdown_pokemon."""
    alloc = None
    if spread:
        values = [int(x) for x in spread.split()[0].split("/")]
        alloc = dict(zip(_PASTE_KEYS, values))
    text = export_pokemon_to_showdown(
        species=species, item=item if item and item != "None" else None, ability=ability,
        tera_type=tera, nature=(nature or "Serious").title(), moves=moves,
        evs=alloc if unit == "EV" else None, sps=alloc if unit == "SP" else None,
    )
    lines = text.split("\n")
    at = 2 if ability else 1
    return "\n".join(lines[:at] + ["Level: 50"] + lines[at:])


def matchup_line(data: dict[str, Any], v: dict[str, Any]) -> str:
    """Showdown-calc style one-liner for one toggle set."""
    def side(m: dict[str, Any]) -> str:
        unit = " SP" if m.get("spread_unit") == "SP" else ""
        base = f"{m.get('nature') or ''} {(m.get('spread') or '').split()[0] if m.get('spread') else ''}{unit} {m.get('display_en') or m['display']}".strip()
        if m.get("item"):
            base += f" @ {m['item']}"
        if m.get("ability"):
            base += f" ({m['ability']})"
        if m.get("tera_type"):
            base += f" Tera {m['tera_type']}"
        return " ".join(base.split())
    prefix = _stage_prefix(data) if "inputs" in data else ""
    extras = [x for x, on in (("crit", v["crit"]), ("Helping Hand", v["helping_hand"]),
                              (data.get("screen_label") or "Screen", v["screen"])) if on]
    field = [f"{k}: {val}" for k, val in data["field"].items() if val]
    tail = f" [{', '.join(extras + field)}]" if extras or field else ""
    mv = data["move"].get("display_en") or data["move"]["display"]
    return (f"{prefix}{side(data['attacker'])} {mv} vs. {side(data['defender'])}{tail}: "
            f"{v['min_damage']}-{v['max_damage']} ({fmt_pct(v['min_percent'])} - {fmt_pct(v['max_percent'])}) "
            f"-- {v['ko_label']}")


def intimidate_view(active: dict[str, Any], attacker_stage: Optional[int], on: bool,
                    attacker_name: Optional[str] = None, after_mega: bool = False) -> Optional[dict[str, Any]]:
    """Card/text view of the defender's Intimidate: what it does to this attacker,
    whether it is applied, or why not (toggled off / manual stage wins)."""
    eff = active.get("intimidate") or intimidate_effect(
        defender_ability=active.get("defender_ability"), attacker_ability=active.get("attacker_ability"),
        attacker_item=active.get("attacker_item"), attacker_name=attacker_name, after_mega=after_mega,
    )
    if eff is None:
        return None
    applied = on and bool(active.get("intimidate"))
    status = "applied" if applied else "manual_stage" if attacker_stage is not None else "off"
    return {**eff, "applied": applied, "status": status,
            "text": eff["label"] if applied else
            f"{eff['label']} not applied: " + ("manual stage set" if status == "manual_stage" else "toggled off")}


def _stage_prefix(data: dict[str, Any]) -> str:
    """Showdown-calc stage prefix ('-1 ') for the attacker's effective stage."""
    physical = data["move"]["category"] != "Special"
    stage = int(data["inputs"].get("attacker_stage") or 0)
    iv = data.get("intimidate") or {}
    if iv.get("applied"):
        stage += iv["atk"] if physical else iv["spa"]
    return f"{stage:+d} " if stage else ""


def _set_parts(line: str) -> tuple[str, str]:
    """'Jolly 4/252/0/0/0/252 Garchomp @ ...' -> ('Jolly', '4/252/0/0/0/252')."""
    tokens = (line or "").split()
    if len(tokens) < 2:
        return "", ""
    spread = tokens[1] + (" SP" if len(tokens) > 2 and tokens[2] == "SP" else "")
    return tokens[0], spread


_EFF_KEYS = {"immune": "eff_immune", "not very effective": "eff_resist", "neutral": "eff_neutral",
             "super effective": "eff_super"}


def meta_verdict_text(row: dict[str, Any], lang: str) -> str:
    key = row["verdict"]
    if lang == "en":
        return str(row["verdict_label"])
    if key == "roll":
        return t(lang, "roll_x", x=row["rolls_ko"])
    return t(lang, {"ohko": "ohko", "2hko": "two_hko", "lives": "lives"}[key])


def damage_markdown(data: dict[str, Any]) -> str:
    atk, dfn, mv = data["attacker"], data["defender"], data["move"]
    lang = data.get("lang", "en")
    local = lang != "en"

    def L(key: str, default: str) -> str:  # noqa: N802 - label lookup; English text unchanged
        return t(lang, key) if local else default

    def both(loc: Optional[str], en: Optional[str]) -> str:
        """Localized name with the canonical English one alongside."""
        if not local or not loc or loc == en:
            return en or ""
        return f"{loc} ({en})"

    def mon(m: dict[str, Any]) -> str:
        # Item and ability once, nature + spread once (v1 printed them twice).
        lb = m.get("labels") or {}
        item, ability = both(lb.get("item"), m["item"]), both(lb.get("ability"), m["ability"])
        held = " · ".join(x for x in (f"@ {item}" if m["item"] else "", ability or "") if x)
        name = both(m["display"], m.get("display_en", m["display"]))
        nature = both(lb.get("nature"), m["nature"])
        parts = [f"{name} [{'/'.join(m['types'])}]", held, f"{nature} {m['spread']}".strip()]
        tera = f"; {L('tera', 'Tera')} {both(lb.get('tera_type'), m['tera_type'])}" if m["tera_type"] else ""
        return " — ".join(p for p in parts if p) + tera

    eff = data["effectiveness"]
    eff_text = t(lang, _EFF_KEYS[eff["label"]], m=f"{eff['multiplier']:g}") if local else eff["text"]
    lines = [
        data["headline"],
        "",
        f"**{L('attacker', 'Attacker')}:** {mon(atk)}",
        f"**{L('defender', 'Defender')}:** {mon(dfn)} ({dfn['hp']} {L('hp', 'HP')})",
        f"**{L('move', 'Move')}:** {both(mv['display'], mv.get('display_en', mv['display']))} "
        f"({mv['type']}, {mv['category']}, {mv['base_power']} BP)",
        f"**{L('effectiveness', 'Effectiveness')}:** {eff_text}",
    ]
    if data.get("regulation"):
        if local:
            units = t(lang, "stat_points" if data["spread_unit"] == "SP" else "evs") + f" ({data['spread_unit']})"
            lines.append(f"**{t(lang, 'regulation')}:** {data['regulation']['name']}; {units}")
        else:
            units = "Stat Points (SP)" if data["spread_unit"] == "SP" else "EVs"
            lines.append(f"**Regulation:** {data['regulation']['name']}; spreads are {units}")
    field = [f"{L(k, k.title())}: {L(v, v)}" for k, v in data["field"].items() if v]
    if field:
        lines.append(f"**{L('field', 'Field')}:** " + ", ".join(field))
    active = next(v for v in data["variants"] if v["key"] == data["active_variant"])
    label = "label_local" if local else "label"
    if data["takeaway"]:
        # A model takeaway is about the opening calc; server ones exist per variant.
        about = f" (for {active[label]})" if data["takeaway_source"] == "model" else ""
        lines.append(f"**{L('takeaway', 'Takeaway')}{about}:** {data['takeaway']}")
    if data.get("intimidate"):
        lines.append(f"**Intimidate:** {data['intimidate']['text']}")
    for side in ("attacker", "defender"):
        if data[side].get("ability_legal") is False:
            lines.append(f"**Note:** {data[side]['ability']} is not one of {data[side].get('display_en', data[side]['display'])}'s "
                         "abilities; the calc uses it as a hypothetical.")
    if data.get("survival"):
        sv = data["survival"]
        lines.append(f"**{L('survive_title', 'Survive this hit')}:** {sv['label']}. {sv['note']}")
        extra = []
        if sv.get("threshold") and sv["threshold"] != "100":
            extra.append(f"Threshold: {sv['threshold_label']}")
        if sv.get("survives"):
            extra.append(f"{sv['rolls_survived']}/16 rolls survived, 2HKO {_pct(sv['two_hko_chance'])}")
            if sv.get("frees_label"):
                extra.append(sv["frees_label"])
            extra.append(f"{sv['spare']} {sv['unit']} unspent")
        if sv.get("speed"):
            met = "" if sv.get("speed_met", True) else " (not reachable; bulk solved without it)"
            extra.append(f"Speed target: {sv['speed']['label']}{met}. {sv['speed']['assumption']}")
        if sv.get("assumption"):
            extra.append(sv["assumption"])
        if extra:
            lines.append("- " + "; ".join(extra))
    if data.get("ko_solver"):
        ko = data["ko_solver"]
        lines.append(f"**{L('ko_title', 'KO this target')} ({ko['goal_label']}):** {ko['label']}"
                     + (f". {ko['assumption']}" if ko.get("assumption") else ""))
    if data.get("meta_check"):
        mc = data["meta_check"]
        title = L("meta_title", "Your defender vs the meta")
        if not mc.get("available"):
            lines.append(f"**{title}:** {mc.get('message')}")
        else:
            src = mc.get("source") or {}
            lines.append(f"**{title}** ({src.get('format')}, {src.get('month')}, {src.get('rating')}): {mc['note']}")
            for i, row in enumerate(mc["rows"], 1):
                lines.append(
                    f"{i}. {both(row['display'], row['display_en'])} — {both(row['move_local'], row['move'])} "
                    f"(@ {row['item'] or 'no item'}, {row['ability'] or '?'}, {row['set']}): "
                    f"{_pct(row['min_percent'])}-{_pct(row['max_percent'])} → {meta_verdict_text(row, lang)}"
                )
            if mc.get("timed_out"):
                lines.append("(Some attackers were skipped: the meta check has a 5 s limit.)")
    if data.get("matchup_text"):
        lines.append(f"**Matchup:** {data['matchup_text']}")
    if data.get("pokepaste"):
        lines += ["**Pokepaste (Copy button):**", "```", data["pokepaste"]["both"], "```"]
    if data.get("pickers"):
        lines.append("Editor options (moves, items, abilities, Speed targets) are in structuredContent.")
    lines += [
        "",
        f"{t(lang, 'toggles')}: {active[label]}" if local else f"Shown first: {active['label']}",
        "",
        f"| {L('toggles', 'Toggles')} | {L('damage', 'Damage')} | {L('pct_hp', '% HP')} | {L('ko', 'KO')} |",
        "|---|---|---|---|",
    ]
    ko_key = "ko_local" if local else "ko_label"
    for v in data["variants"]:
        lines.append(
            f"| {v[label]} | {v['min_damage']}-{v['max_damage']} | "
            f"{_pct(v['min_percent'])}-{_pct(v['max_percent'])} | {v[ko_key]} |"
        )
    lines += ["", "**Per toggle set:** 16 rolls, OHKO% / 2HKO%, HP left, damage, applied modifiers"]
    for v in data["variants"]:
        rolls = ", ".join(f"{r} ({roll_pct(r, dfn['hp'])})" for r in v["rolls"])
        mods = ", ".join(v["modifiers"]) or "none"
        head = f"{v['headline_local']} / {v['headline']}" if local and v.get("headline_local") else v["headline"]
        lines.append(
            f"- {v[label]}: {head}. Rolls {rolls} "
            f"({_pct(v['ohko_chance'])} / {_pct(v['two_hko_chance'])}); "
            f"{v['hp_left_label']}; {v['damage_label']}; "
            f"applied modifiers: {mods}"
            + (f"; takeaway: {v['takeaway']}" if v.get("takeaway") else "")
        )
    return "\n".join(lines)


# --------------------------------------------------------------------------- speed


class SpeedEntry(BaseModel):
    """One Pokemon on the speed ladder."""

    name: Annotated[str, Field(min_length=1, description="Pokemon name")]
    nature: Annotated[str, Field(description="Nature, e.g. 'timid'")] = "serious"
    speed_investment: Annotated[int, Field(
        ge=0, le=252,
        description="Speed EVs (0-252); Speed Stat Points (0-32) in Champions sessions",
    )] = 0
    speed: Annotated[Optional[int], Field(
        ge=1, description="Known Speed stat; overrides nature and investment",
    )] = None
    item: Annotated[Optional[str], Field(description="Held item; Choice Scarf is applied")] = None
    ability: Annotated[Optional[str], Field(description="Ability, shown on the card")] = None
    stage: Annotated[int, Field(ge=-6, le=6, description="Speed stat stage (-6 to +6)")] = 0
    speed_boost: Annotated[bool, Field(
        description="Protosynthesis / Quark Drive boosting Speed (Booster Energy, sun or Electric Terrain)",
    )] = False
    paralyzed: Annotated[bool, Field(description="Paralyzed (Speed halved)")] = False
    side: Annotated[Literal["ally", "opponent"], Field(
        description="'ally' entries get doubled in the Tailwind view; 'opponent' entries do not",
    )] = "ally"


def _relation(e: dict[str, Any], you: Optional[dict[str, Any]], key: str, trick_room: bool) -> Optional[str]:
    if you is None or e is you:
        return None
    mine, theirs = you[key], e[key]
    if mine == theirs:
        return "Speed tie with you"
    first = theirs < mine if trick_room else theirs > mine
    return "Moves before you" if first else "Moves after you"


def build_speed_views(rows: list[dict[str, Any]]) -> dict[str, Any]:
    """Ordered Normal / Tailwind / Trick Room ladders from computed rows."""
    you = next((r for r in rows if r["is_yours"]), None)
    specs = {
        "normal": ("normal_speed", False, "Fastest first."),
        "tailwind": ("tailwind_speed", False, "Tailwind doubles ally Speed for 4 turns. Fastest first."),
        "trick_room": ("normal_speed", True, "Trick Room: slowest moves first for 5 turns."),
    }
    views: dict[str, Any] = {}
    for view, (key, tr, note) in specs.items():
        ordered = sorted(rows, key=lambda r: (r[key] if tr else -r[key], r["display"]))
        order = []
        for r in ordered:
            tags = list(r["tags"])
            if view == "tailwind" and r["side"] == "ally":
                tags.append("Tailwind")
            if view == "trick_room":
                tags.append("Trick Room")
            order.append({
                "display": r["display"],
                "display_local": r.get("display_local"),
                "name": r["name"],
                "sprite_url": r.get("sprite_url"),
                "sprite_urls": r.get("sprite_urls", []),
                "types": r.get("types", []),
                "base_speed": r["base_speed"],
                "stat_speed": r["stat_speed"],
                "effective_speed": r[key],
                "tags": tags,
                "side": r["side"],
                "is_yours": r["is_yours"],
                "tie": sum(o[key] == r[key] for o in rows) > 1,
                "vs_you": _relation(r, you, key, tr),
            })
        views[view] = {"label": {"normal": "Normal", "tailwind": "Tailwind", "trick_room": "Trick Room"}[view],
                       "note": note, "order": order}
    return views


def speed_markdown(data: dict[str, Any]) -> str:
    lines: list[str] = []
    if data["reasoning"]:
        lines += [data["reasoning"], ""]
    for view in data["views"].values():
        lines.append(f"**{view['label']}** ({view['note']})")
        for i, e in enumerate(view["order"], 1):
            extra = [*e["tags"]]
            if e["tie"]:
                extra.append("speed tie")
            if e["vs_you"]:
                extra.append(e["vs_you"].lower())
            you = " (you)" if e["is_yours"] else ""
            tail = f" [{', '.join(extra)}]" if extra else ""
            types = f" [{'/'.join(e['types'])}]" if e.get("types") else ""
            lines.append(
                f"{i}. {e['display']}{you}{types}: {e['effective_speed']} "
                f"(base {e['base_speed']}, stat {e['stat_speed']}){tail}"
            )
        lines.append("")
    return "\n".join(lines).rstrip()


# --------------------------------------------------------------------------- team


def _slot_view(index: int, build: PokemonBuild, lang: str = "en") -> dict[str, Any]:
    champions = build.format_system == "champions" and build.sps is not None
    alloc = build.sps if champions else build.evs
    item = _pretty(build.item)
    return {
        "slot": index + 1,
        "species": build.name,
        "display": format_showdown_species(build.name),
        "sprite_url": sprite_url(build.name), "sprite_urls": sprite_urls(build.name),
        "types": list(build.types),
        "item": item,
        "ability": _pretty(build.ability),
        "tera_type": _pretty(build.tera_type),
        "mega_stone": item if build.item and is_mega_stone(build.item) else None,
        "nature": build.nature.value.title(),
        "spread": "/".join(str(getattr(alloc, s)) for s in _STATS),
        "spread_unit": "SP" if champions else "EV",
        "moves": [_pretty(m) or m for m in build.moves],
        **({"local": {
            "display": local_name("species", build.name, lang), "item": local_name("item", item, lang),
            "ability": local_name("ability", build.ability, lang),
            "mega_stone": local_name("item", item, lang) if build.item and is_mega_stone(build.item) else None,
            "nature": local_name("nature", build.nature.value, lang),
            "moves": [local_name("move", m, lang) or m for m in build.moves],
        }} if lang != "en" else {}),
    }


def parse_team_uncapped(paste: str) -> list[ParsedPokemon]:
    """Every parseable set in ``paste``. parse_showdown_team stops at 6, which
    would hide an oversized team from the legality check."""
    team = []
    for block in re.split(r"\n\s*\n", paste.strip()):
        if block.strip():
            try:
                team.append(parse_showdown_pokemon(block.strip()))
            except ShowdownParseError:
                continue
    return team


def team_markdown(data: dict[str, Any]) -> str:
    leg = data["legality"]
    lines = [f"**{data['regulation']['name']}**: {'Legal' if leg['valid'] else 'Not legal'}"]
    lines += [f"- {v}" for v in leg["violations"]]
    lines += [f"- (warning) {w}" for w in leg["warnings"]]
    if data["notes"]:
        lines += ["", data["notes"]]
    for s in data["slots"]:
        lines += ["", f"**{s['slot']}. {s['display']}**" + (f" @ {s['item']}" if s["item"] else "")]
        lines.append(f"Type: {'/'.join(s['types'])}")
        if s["ability"]:
            lines.append(f"Ability: {s['ability']}")
        if s["mega_stone"]:
            lines.append(f"Mega Stone: {s['mega_stone']}")
        elif s["tera_type"]:
            lines.append(f"Tera: {s['tera_type']}")
        lines.append(f"{s['nature']} {s['spread']} {s['spread_unit']}")
        lines += [f"- {m}" for m in s["moves"]]
    if data.get("pokepaste"):
        lines += ["", "**Pokepaste (Copy button):**", "```", data["pokepaste"], "```"]
    return "\n".join(lines)


# --------------------------------------------------------------------------- solvers

SOLVER_CALL_LIMIT = 120  # engine calls per bulk solve; the staircase walk needs <= ~3 x 33
KO_CALL_LIMIT = 12  # binary search over 33 investments: 1 + 6
THRESHOLD_LABELS = {"100": "100%", "93.75": "15/16", "87.5": "14/16", "81.25": "13/16", "avoid_2hko": "Avoid 2HKO"}
KO_GOALS = {"ohko_100": "OHKO 100%", "ohko_93.75": "OHKO 15/16", "2hko_100": "2HKO 100%"}
TWO_HIT_ASSUMPTION = (
    "Two hits of this move with the same toggles; between them Sitrus Berry heals 1/4 max HP once "
    "at or below 1/2, Leftovers heals 1/16 at end of turn; no other chip or healing."
)


def _spread_list(spread: Optional[str]) -> list[int]:
    return [int(x) for x in (spread or "0/0/0/0/0/0").split()[0].split("/")]


def _rolls(r: dict[str, Any]) -> tuple[list[int], int]:
    return [int(x) for x in r["all_rolls"]], int(r["defender_hp"])


def survival_ok(threshold: str, rolls: list[int], hp: int, item: Optional[str]) -> bool:
    """Survives ``threshold``: k of 16 rolls, or never 2HKO'd (with Sitrus/Leftovers)."""
    if threshold == "avoid_2hko":
        return two_hit_ko_chance(rolls, hp, item) == 0
    return rolls_survived(rolls, hp) >= SURVIVAL_THRESHOLDS[threshold]


def ko_ok(goal: str, rolls: list[int], hp: int, item: Optional[str]) -> bool:
    if goal == "ohko_100":
        return rolls_ko(rolls, hp) == len(rolls)
    if goal == "ohko_93.75":
        return rolls_ko(rolls, hp) >= 15
    return two_hit_ko_chance(rolls, hp, item) >= 100


def _held_ability(data: dict[str, Any]) -> Optional[str]:
    ability = data["defender"].get("ability")
    return normalize_ability(ability) if ability else None


def _held(data: dict[str, Any], side: str) -> Optional[str]:
    item = data[side].get("item")
    return normalize_item(item) if item else None


class _Calls:
    """Cached, counted engine calls for one solve; refuses past ``limit``."""

    def __init__(self, limit: int) -> None:
        self.limit, self.count = limit, 0
        self.cache: dict[Any, dict[str, Any]] = {}

    async def get(self, key: Any, call: Any) -> dict[str, Any]:
        if key not in self.cache:
            if self.count >= self.limit:
                raise ValueError(f"solver stopped after {self.limit} engine calls")
            self.count += 1
            r = await call()
            if _is_error(r):
                raise ValueError(r.get("message") or "damage engine error")
            self.cache[key] = r
        return self.cache[key]


async def solve(
    data: dict[str, Any], champions: bool, physical: bool, run: Any, hits_def: bool,
    threshold: str = "100", speed: Optional[dict[str, Any]] = None,
) -> dict[str, Any]:
    """Minimum HP + the stat the move hits (Def, or SpD for most special moves;
    ``hits_def`` comes from hits_defense) for the defender to survive
    ``threshold`` (k of 16 rolls, or "avoid_2hko") on the card's active
    variant, keeping its nature, item, ability, Tera, stages, field and other
    stats. ``speed`` (from resolve_speed_target) reserves Speed first. Budget =
    cap minus the other stats.

    Same engine call as the card, on the card's resolved ``inputs``. Staircase
    walk: HP rises step by step while the least sufficient defense only falls
    (both monotone), so the frontier costs at most ~3 x 33 engine calls instead
    of a binary search per HP step. The smallest total wins, ties to more HP.
    """
    inputs, caps = data["inputs"], data["spread_caps"]
    unit, active = caps["unit"], next(v for v in data["variants"] if v["key"] == data["active_variant"])
    def_idx = 2 if hits_def else 4
    stat = "Def" if hits_def else "SpD"
    original = _spread_list(inputs["defender_spread"])
    current = list(original)
    if speed and speed.get("possible"):
        current[5] = int(speed["investment"])
    budget = caps["total"] - sum(v for i, v in enumerate(current) if i not in (0, def_idx))
    grid = investment_grid(champions)
    nature = (inputs.get("defender_nature") or "Serious").title()
    item = _held(data, "defender")
    calls = _Calls(SOLVER_CALL_LIMIT)

    async def hit(hp: int, dv: int, base: Optional[list[int]] = None) -> dict[str, Any]:
        spread = list(base or current)  # always a legal spread: Speed only changes with the base
        spread[0], spread[def_idx] = hp, dv
        kwargs = engine_kwargs({**inputs, "defender_spread": "/".join(map(str, spread)) + f" {unit}"}, champions)
        return await calls.get(
            (hp, dv, spread[5]), lambda: run(kwargs, active["crit"], active["helping_hand"], active["screen"], physical)
        )

    async def ok(hp: int, dv: int, base: Optional[list[int]] = None) -> bool:
        return survival_ok(threshold, *_rolls(await hit(hp, dv, base)), item)

    best: Optional[tuple[int, int]] = None
    di = len(grid) - 1
    for hp in grid:
        if hp > budget:
            break
        di = min(di, max((i for i, d in enumerate(grid) if hp + d <= budget), default=-1))
        if di < 0:
            break
        if not await ok(hp, grid[di]):
            continue
        while di > 0 and await ok(hp, grid[di - 1]):
            di -= 1
        cand = (hp, grid[di])
        if best is None or sum(cand) < sum(best) or (sum(cand) == sum(best) and cand[0] > best[0]):
            best = cand
    # The current spread as the user has it (original Speed), so it is legal even when Speed was reserved.
    already = await ok(original[0], original[def_idx], original)
    toggles = active["label"] if active["label"] != "None" else "no toggles"
    thr = THRESHOLD_LABELS[threshold]
    unit_word = "SPs" if unit == "SP" else "EVs"
    speed_note = f" Speed reserved first: {speed['label']}." if speed and speed.get("possible") else ""
    base: dict[str, Any] = {
        "unit": unit, "stat": stat, "nature": nature, "budget": budget,
        "variant": active["key"], "variant_label": toggles, "threshold": threshold, "threshold_label": thr,
        "note": f"For the shown calc ({toggles}); other toggles are not included. "
                f"Keeps the defender's other stats, so {budget} {unit} are available for HP + {stat}.{speed_note}",
        "speed": speed, "already_survives": already,
    }
    if threshold == "avoid_2hko":
        base["assumption"] = TWO_HIT_ASSUMPTION
    iv = data.get("intimidate")
    if iv and iv.get("applied"):
        base["note"] += f" Includes the defender's {iv['label']}."
    if best is None:
        base.update(engine_calls=calls.count, survives=False, hp=None, defense=None, spread=None)
        base["label"] = (f"Can't survive this hit ({thr}) with any HP / {stat} spread within {budget} {unit} "
                         f"({nature}); change the nature, item or Tera, or free up other stats.")
        if threshold == "100":  # v3 wording
            base["label"] = (f"Can't survive this hit with any HP / {stat} spread within {budget} {unit} "
                             f"({nature}); change the nature, item or Tera, or free up other stats.")
        if speed and speed.get("possible"):
            free = await solve(data, champions, physical, run, hits_def, threshold, None)
            base["cant_both"] = True
            base["without_speed"] = {k: free.get(k) for k in ("survives", "spread", "spread_input", "label", "budget")}
            base["label"] = (f"Can't do both: {speed['label']} leaves {budget} {unit} for HP + {stat}, too few "
                             f"for {thr}. Without the Speed target: {free['label']}")
            base["engine_calls"] = calls.count + free["engine_calls"]
        return base
    hp, dv = best
    r = await hit(hp, dv)
    rolls, defender_hp = _rolls(r)
    spread = list(current)
    spread[0], spread[def_idx] = hp, dv
    lo_pct, hi_pct = pct_of(int(r["damage"]["min"]), defender_hp), pct_of(int(r["damage"]["max"]), defender_hp)
    survived, two = rolls_survived(rolls, defender_hp), two_hit_ko_chance(rolls, defender_hp, item)
    outcome = {"100": "survives 100%", "avoid_2hko": "avoids the 2HKO"}.get(threshold, f"survives {survived}/16 rolls")
    freed = original[0] + original[def_idx] - (hp + dv)
    base.update(
        engine_calls=calls.count, survives=True, hp=hp, defense=dv,
        spread="/".join(map(str, spread)), spread_input="/".join(map(str, spread)) + f" {unit}",
        defender_hp=defender_hp, min_percent=lo_pct, max_percent=hi_pct,
        rolls_survived=survived, two_hko_chance=two, freed=freed, spare=budget - hp - dv,
        label=f"{hp} HP / {dv} {stat} {unit_word} ({nature}) -> {outcome} ({fmt_pct(lo_pct)}-{fmt_pct(hi_pct)})",
    )
    if already and freed > 0:
        base["frees_label"] = f"Frees {freed} {unit_word} for Speed/Offense"
    return base


async def solve_attack(data: dict[str, Any], champions: bool, physical: bool, run: Any, goal: str) -> dict[str, Any]:
    """Least Atk (physical) / SpA (special) investment for the attacker to reach
    ``goal`` (OHKO all rolls, OHKO >= 15/16, or 2HKO all roll pairs with the
    defender's Sitrus/Leftovers) into the defender's current spread, on the
    active variant. Damage rises with investment, so a binary search over the
    grid needs at most 1 + 6 engine calls."""
    inputs, caps = data["inputs"], data["spread_caps"]
    unit, active = caps["unit"], next(v for v in data["variants"] if v["key"] == data["active_variant"])
    atk_idx = 1 if physical else 3
    stat = "Atk" if physical else "SpA"
    current = _spread_list(inputs["attacker_spread"])
    cap = min(caps["per_stat"], caps["total"] - sum(v for i, v in enumerate(current) if i != atk_idx))
    grid = [g for g in investment_grid(champions) if g <= cap]
    nature = (inputs.get("attacker_nature") or "Serious").title()
    item = _held(data, "defender")
    calls = _Calls(KO_CALL_LIMIT)
    unit_word = "SPs" if unit == "SP" else "EVs"
    label = KO_GOALS[goal]

    async def hit(v: int) -> dict[str, Any]:
        spread = list(current)
        spread[atk_idx] = v
        kwargs = engine_kwargs({**inputs, "attacker_spread": "/".join(map(str, spread)) + f" {unit}"}, champions)
        return await calls.get(
            v, lambda: run(kwargs, active["crit"], active["helping_hand"], active["screen"], physical)
        )

    def summary(v: int, r: dict[str, Any]) -> dict[str, Any]:
        rolls, hp = _rolls(r)
        spread = list(current)
        spread[atk_idx] = v
        return {
            "investment": v, "spread": "/".join(map(str, spread)),
            "spread_input": "/".join(map(str, spread)) + f" {unit}",
            "min_percent": pct_of(int(r["damage"]["min"]), hp), "max_percent": pct_of(int(r["damage"]["max"]), hp),
            "rolls_ko": rolls_ko(rolls, hp), "two_hko_chance": two_hit_ko_chance(rolls, hp, item),
        }

    base: dict[str, Any] = {"goal": goal, "goal_label": label, "stat": stat, "unit": unit, "nature": nature,
                            "budget": cap, "variant": active["key"], "variant_label": active["label"]}
    if goal == "2hko_100":
        base["assumption"] = TWO_HIT_ASSUMPTION
    iv = data.get("intimidate")
    if iv and iv.get("applied"):
        base["intimidate"] = iv["label"]
    if not grid:
        return {**base, "possible": False, "engine_calls": 0, "label": f"No {stat} {unit_word} left to invest"}
    top = await hit(grid[-1])
    if not ko_ok(goal, *_rolls(top), item):
        best = summary(grid[-1], top)
        return {**base, **best, "possible": False, "engine_calls": calls.count, "closest": best,
                "label": f"Can't {label} even at {grid[-1]} {stat} {unit_word} ({nature}); closest: "
                         f"{fmt_pct(best['min_percent'])}-{fmt_pct(best['max_percent'])}, "
                         f"{best['rolls_ko']}/16 rolls OHKO, 2HKO {fmt_pct(best['two_hko_chance'])}"}
    lo, hi = 0, len(grid) - 1
    while lo < hi:
        mid = (lo + hi) // 2
        if ko_ok(goal, *_rolls(await hit(grid[mid])), item):
            hi = mid
        else:
            lo = mid + 1
    res = summary(grid[lo], await hit(grid[lo]))
    freed = current[atk_idx] - grid[lo]
    text = (f"{grid[lo]} {stat} {unit_word} ({nature}) -> {label} "
            f"({fmt_pct(res['min_percent'])}-{fmt_pct(res['max_percent'])})")
    if freed > 0:
        text += f"; frees {freed} {unit_word}"
    return {**base, **res, "possible": True, "freed": freed, "engine_calls": calls.count, "label": text}


# --------------------------------------------------------------------------- speed target

_SPEED_INV_RE = re.compile(r"^\s*(\d+)\s*(sps?|evs?)\s*$", re.I)
_SPEED_STAT_RE = re.compile(r"^\s*(\d+)\s*$")
SPEED_ASSUMPTION = "No Scarf, Tailwind or stat stages on either side; a speed tie does not count as outspeeding."
SPEED_PERCENTILES = (50, 75, 90, 100)
META_DEADLINE_S = 5.0  # whole meta check (and a meta Speed lookup), usage fetch included


async def resolve_speed_target(
    target: str, *, pokeapi: PokeAPIClient, smogon: Optional[SmogonStatsClient],
    defender_name: str, nature: Optional[str], champions: bool,
) -> dict[str, Any]:
    """'incineroar:90' (outspeed 90% of its usage spreads), 'incineroar' (its
    top-usage spread), '150' (outspeed a Speed stat) or '20 SP' / '252 EV'
    (reserve that Speed investment) -> the least Speed investment, with the
    defender's current nature. Raises ValueError for bad targets or no data."""
    try:
        nat = Nature((nature or "serious").lower())
    except ValueError:
        nat = Nature.SERIOUS
    base = (await pokeapi.get_base_stats(defender_name)).speed
    calc = calculate_speed_sp if champions else calculate_speed
    grid = investment_grid(champions)
    unit = "SP" if champions else "EV"

    def stat_at(inv: int) -> int:
        return int(calc(base, 31, inv, 50, nat))

    m = _SPEED_INV_RE.match(target)
    if m:
        inv, given = int(m.group(1)), m.group(2)[:2].upper()
        per = SP_MAX_PER_STAT if champions else EV_MAX_PER_STAT
        if given != unit or inv > per:
            raise ValueError(f"speed_target {target!r}: this calc uses {unit}s, 0-{per}")
        return {"target": target, "mode": "investment", "beat": None, "possible": True, "investment": inv,
                "stat_value": stat_at(inv), "label": f"{inv} Spe {unit} ({stat_at(inv)} Speed)",
                "assumption": SPEED_ASSUMPTION}
    m = _SPEED_STAT_RE.match(target)
    if m:
        beat, what = int(m.group(1)), f"outspeed {m.group(1)} Speed"
    else:
        mon_raw, _, pct_raw = target.partition(":")
        mon = to_canonical("species", mon_raw.strip())[0] or mon_raw.strip()
        if smogon is None:
            raise ValueError("meta Speed data unavailable (no Smogon usage)")
        mon_base = (await pokeapi.get_base_stats(mon)).speed
        dist = await asyncio.wait_for(smogon.get_speed_distribution(mon, mon_base), META_DEADLINE_S)
        if not dist or not dist.get("distribution"):
            raise ValueError(f"no usage spreads for {format_showdown_species(mon)} in this format")
        display = format_showdown_species(mon)
        if pct_raw.strip():
            pct = float(pct_raw)
            if not 0 < pct <= 100:
                raise ValueError(f"speed_target {target!r}: percentile must be 1-100")
            beat = speed_to_beat(dist["distribution"], pct) or 0
            what = f"outspeed {pct:g}% of {display} ({beat} Speed)"
        else:
            beat = int(max(dist["distribution"], key=lambda d: d["usage"])["speed"])
            what = f"outspeed top-usage {display} ({beat} Speed)"
    inv_needed = next((g for g in grid if stat_at(g) > beat), None)
    if inv_needed is None:
        return {"target": target, "mode": "outspeed", "beat": beat, "possible": False, "investment": grid[-1],
                "stat_value": stat_at(grid[-1]),
                "label": f"can't {what} with {nat.value.title()}: max {stat_at(grid[-1])} Speed",
                "assumption": SPEED_ASSUMPTION}
    return {"target": target, "mode": "outspeed", "beat": beat, "possible": True, "investment": inv_needed,
            "stat_value": stat_at(inv_needed),
            "label": f"{what}: {inv_needed} Spe {unit} -> {stat_at(inv_needed)} Speed",
            "assumption": SPEED_ASSUMPTION}


# --------------------------------------------------------------------------- meta check

META_ATTACKERS = 8
META_MOVES = 6  # top usage moves tried per attacker
META_NOTE = ("Each attacker uses its top usage spread, item and ability and the most damaging of its "
             f"top {META_MOVES} usage moves (spread moves at 0.75x); no stat stages or Tera.")


def meta_verdict(rolls: list[int], hp: int, item: Optional[str]) -> tuple[str, str]:
    ko = rolls_ko(rolls, hp)
    if ko == len(rolls):
        return "ohko", "OHKO"
    if ko:
        return "roll", f"Roll {ko}/16"
    if two_hit_ko_chance(rolls, hp, item) >= 100:
        return "2hko", "2HKO"
    return "lives", "Lives"


def top_usage_names(stats: dict[str, Any], limit: int, exclude: str = "") -> list[str]:
    skip = normalize_pokemon_name(exclude) if exclude else ""
    ranked = sorted((stats.get("data") or {}).items(), key=lambda kv: -float(kv[1].get("usage", 0) or 0))
    return [n for n, _ in ranked if normalize_pokemon_name(n) != skip][:limit]


async def run_meta_check(
    data: dict[str, Any], *, pokeapi: PokeAPIClient, smogon: Optional[SmogonStatsClient],
    champions: bool, lang: str,
) -> dict[str, Any]:
    """The defender's current spread vs the top META_ATTACKERS usage attackers,
    all inside META_DEADLINE_S; attackers still running at the deadline are
    dropped. No usage data -> {"available": False}."""
    unavailable: dict[str, Any] = {"available": False, "rows": [], "message": t(lang, "meta_unavailable")}
    if smogon is None:
        return unavailable
    loop = asyncio.get_running_loop()
    deadline = loop.time() + META_DEADLINE_S
    try:
        stats = await asyncio.wait_for(smogon.get_usage_stats(), META_DEADLINE_S)
    except Exception as exc:  # noqa: BLE001 - offline / no data: the card says so
        logger.debug("meta check: no usage stats: %r", exc)
        return unavailable
    inputs = data["inputs"]
    names = top_usage_names(stats, META_ATTACKERS, inputs["defender_name"])
    item = _held(data, "defender")
    unit = "SP" if champions else "EV"
    counter = {"calls": 0}
    # Same switch-in state as the card: the defender's Intimidate hits each attacker unless toggled off.
    intimidate_on = (data["inputs"].get("apply_intimidate") is not False)
    defender_keys = ("defender_name", "defender_nature", "defender_spread", "defender_item",
                     "defender_ability", "defender_tera_type", "weather", "terrain")

    async def row(rank: int, name: str) -> Optional[dict[str, Any]]:
        u = await smogon.get_pokemon_usage(name)
        if not u:
            return None
        spread = next((s for s in u.get("spreads") or [] if s.get("sps" if champions else "evs")), None)
        if spread is None:
            return None
        alloc = spread["sps" if champions else "evs"]
        set_str = "/".join(str(alloc[s]) for s in _STATS)
        atk_item = next((i for i in (u.get("items") or {}) if i.lower() not in ("nothing", "")), None)
        atk_ability = next(iter(u.get("abilities") or {}), None)
        best: Optional[tuple[dict[str, Any], str]] = None
        for mv in list(u.get("moves") or {})[:META_MOVES]:
            try:
                kwargs = engine_kwargs({
                    **{k: inputs.get(k) for k in defender_keys},
                    "attacker_name": name, "move_name": mv, "attacker_nature": spread.get("nature"),
                    "attacker_spread": f"{set_str} {unit}", "attacker_item": atk_item or "None",
                    "attacker_ability": atk_ability, "use_smogon_spreads": False,
                    # Two foes are present. The engine resolves move eligibility and terrain.
                    "is_spread": True,
                }, champions)
                counter["calls"] += 1
                r = await damage_handlers.calculate_damage_output(
                    pokeapi, smogon, **kwargs, apply_defender_intimidate=intimidate_on)
            except Exception as exc:  # noqa: BLE001 - skip moves the engine can't run
                logger.debug("meta check: %s %s skipped: %r", name, mv, exc)
                continue
            if _is_error(r) or int(r["damage"]["max"]) <= 0:
                continue
            if best is None or int(r["damage"]["max"]) > int(best[0]["damage"]["max"]):
                best = (r, mv)
        if best is None:
            return None
        r, mv = best
        rolls, hp = _rolls(r)
        verdict, verdict_label = meta_verdict(rolls, hp, item)
        lo, hi = int(r["damage"]["min"]), int(r["damage"]["max"])
        return {
            "rank": rank, "attacker": name, "display": local_name("species", name, lang) or name,
            "display_en": format_showdown_species(name),
            "sprite_url": sprite_url(name), "sprite_urls": sprite_urls(name),
            "move": mv, "move_local": local_name("move", mv, lang) or mv,
            "item": atk_item, "ability": atk_ability,
            "set": f"{spread.get('nature', '')} {set_str} {unit}".strip(),
            "usage_percent": round(float(u.get("usage_percent") or 0), 2),
            "min_damage": lo, "max_damage": hi, "min_percent": pct_of(lo, hp), "max_percent": pct_of(hi, hp),
            "rolls_ko": rolls_ko(rolls, hp), "two_hko_chance": two_hit_ko_chance(rolls, hp, item),
            "verdict": verdict, "verdict_label": verdict_label,
            "intimidate": (r.get("intimidate") or {}).get("label"),
        }

    tasks = [asyncio.ensure_future(row(i + 1, n)) for i, n in enumerate(names)]
    timed_out = False
    if tasks:
        _, pending = await asyncio.wait(tasks, timeout=max(0.0, deadline - loop.time()))
        timed_out = bool(pending)
        for task in pending:
            task.cancel()
    rows = [task.result() for task in tasks
            if task.done() and not task.cancelled() and task.exception() is None and task.result()]
    if not rows:
        return {**unavailable, "timed_out": timed_out}
    meta = stats.get("_meta") or {}
    note = META_NOTE + (" The defender's Intimidate is applied to each attacker (Defiant, Competitive, "
                        "Guard Dog and blockers respected)." if intimidate_on and _held_ability(data) == "intimidate" else "")
    return {"available": True, "rows": rows, "timed_out": timed_out, "engine_calls": counter["calls"],
            "source": {k: meta.get(k) for k in ("format", "month", "rating")}, "note": note}


# --------------------------------------------------------------------------- v4 helpers

FOLLOW_UP_NOTE = (
    "In-card edits sync via ui/update-model-context: don't re-render for them; answer questions about "
    "the shown card in text. Call again for a new matchup, threat, meta check or optimised spread. "
)
DAMAGE_DESCRIPTION = (
    "Damage calc card (calculate_damage_output engine): 16 rolls, Crit/HH/Screen toggles, editor with "
    "pickers. Spreads: Stat Points in Champions, EVs in mainline. Modes: solve_survival (survival_threshold, "
    "speed_target), solve_ko, meta_check. lang: 9 languages; localized names accepted. "
)
SPEED_BENCHMARK_MONS = 12


@lru_cache(maxsize=1)
def _known_names() -> dict[str, set[str]]:
    raw = json.loads(files("vgc_mcp_core.data").joinpath("canonical_names.json").read_text(encoding="utf-8"))
    return {k: set(raw[k]) for k in ("move", "ability", "item")}


def unknown_names(values: dict[str, list[Optional[str]]]) -> Optional[tuple[str, list[str]]]:
    """(message, suggestions) for the first move/item/ability no Pokemon game has; None if all known.

    The card's pickers only offer valid names; this guards direct tool calls.
    """
    norm = {"move": normalize_move, "ability": normalize_ability, "item": normalize_item}
    for kind, names in values.items():
        known = _known_names()[kind]
        for name in names:
            if not name or (kind == "item" and _item_arg(name) is None):
                continue
            key = norm[kind](name)
            if key not in known:
                close = difflib.get_close_matches(key, sorted(known), n=3, cutoff=0.6)
                return f"Unknown {kind}: {name!r}", [_pretty(c) or c for c in close]
    return None


def local_abilities(name: str) -> list[str]:
    """English names of the species' abilities from the offline table; [] if unknown."""
    return [local_name("ability", a, "en") or _pretty(a) or a for a in species_abilities(name)]


def _opt(value: str, label: Optional[str]) -> dict[str, str]:
    return {"value": value, "label": label or value}


@lru_cache(maxsize=64)
def all_item_options(reg_code: str, champions: bool, lang: str) -> tuple[tuple[str, str], ...]:
    """Every held item worth offering in ``reg_code``: no Mega Stones in mainline,
    only the regulation's legal ones in Champions. (value, label) pairs by label."""
    legal = get_regulation_config().get_legal_mega_stones(reg_code) or set()
    i = LANGS.index(lang)
    out = []
    for ident, names in names_data()["item"].items():
        if is_mega_stone(ident) and not (champions and ident in legal):
            continue
        out.append((names[0], names[i] or names[0]))
    return tuple(sorted(out, key=lambda p: p[1]))


def build_pickers(
    data: dict[str, Any], opts: dict[str, Any], reg_code: str, champions: bool, lang: str
) -> dict[str, Any]:
    """Grouped options for the card's comboboxes. Values are canonical English
    names (what the tool accepts); labels are in ``lang``."""

    def label(kind: str, value: str) -> str:
        return local_name(kind, value, lang) or value

    def eng(kind: str, ident: str) -> str:
        return local_name(kind, ident, "en") or _pretty(ident) or ident

    current_move = data["move"]["display_en"]
    common_moves = _dedupe([current_move, *opts["atk_usage"]["moves"]], 16)
    seen = {m.lower() for m in common_moves}
    all_moves = sorted(
        {eng("move", m) for m in opts["learnset"]} - {m for m in common_moves},
        key=lambda m: label("move", m),
    )
    pickers: dict[str, Any] = {
        "move": [
            {"key": "common", "options": [_opt(m, label("move", m)) for m in common_moves]},
            {"key": "all_moves", "options": [_opt(m, label("move", m)) for m in all_moves if m.lower() not in seen]},
        ],
        "items_all": [_opt(v, lbl) for v, lbl in all_item_options(reg_code, champions, lang)],
    }
    for side, name, usage_key, abil_key in (("attacker", data["attacker"]["name"], "atk_usage", "atk_abilities"),
                                            ("defender", data["defender"]["name"], "def_usage", "def_abilities")):
        common = _dedupe([
            data[side]["item"],
            *(mega_stones_for(name, reg_code) if champions else []),
            *opts[usage_key]["items"],
        ], 16)
        pickers[f"{side}_item"] = [{"key": "common", "options": [_opt("None", t(lang, "none"))]
                                    + [_opt(i, label("item", i)) for i in common]}]
        # Most-used first (Intimidate before Blaze), then slot order; spelling from the species list.
        listed = list(opts[abil_key])
        used = [x for u in opts[usage_key]["abilities"] for x in listed if normalize_ability(x) == normalize_ability(u)]
        species = _dedupe([*used, *listed], 8)
        current = data[side]["ability"]
        known = {normalize_ability(x) for x in species}
        # Species abilities only; a supplied off-species ability stays selectable (the engine
        # calcs hypotheticals) but in its own clearly labelled group, never as "legal".
        off_species = bool(current and species and normalize_ability(current) not in known)
        legal = species if species else _dedupe([current], 1)
        groups = [{"key": "legal_abilities", "options": [_opt(x, label("ability", x)) for x in legal]}]
        if off_species:
            groups.append({"key": "not_legal_ability", "options": [_opt(current, label("ability", current))]})
        data[side]["ability_legal"] = not off_species
        pickers[f"{side}_ability"] = groups
        pickers[f"{side}_ability_known"] = bool(species)
    return pickers


def register_render_tools(
    mcp: FastMCP,
    pokeapi: PokeAPIClient,
    smogon: SmogonStatsClient,
    team_manager: TeamManager,
) -> None:
    """Register the MCP Apps render tools and their ui:// resources."""
    register_ui_resources(mcp)

    @mcp.tool(title="Spread Lab", description=(
        "Interactive optimizer, build comparison and matchup matrix for exact Showdown sets. "
        "Optimize the first paste and compare up to five more against identical survival, KO or Speed "
        "benchmarks. Pair two survive rows with a shared pair_id for same-turn damage. "
        "For a weighted Speed target set required_percentile on an outspeed row with opponent_name. "
        "Set optimize=false for comparison only. KO moves are hypothetical on builds "
        "without that move. Odds assume the move lands. " + _RENDER_NOTE
    ), meta=tool_meta("spread-lab"), annotations=_RENDER_ANNOTATIONS)
    async def render_spread_lab(
        pokemon_paste: str,
        benchmarks: Annotated[list[BenchmarkSpec], Field(min_length=1, max_length=6)],
        compare_pastes: Annotated[list[str] | None, Field(max_length=5)] = None,
        optimize: bool = True, regulation: str | None = None,
        natures: Annotated[list[Nature] | None, Field(min_length=1, max_length=25)] = None,
        share_build: Annotated[int | None, Field(ge=1, description="Only on request, include a browser link and Discord text for this one-based build in the chat. Anyone with the link can read the sets.")] = None,
        share_checks: Annotated[list[int] | None, Field(min_length=1, max_length=6, description="One-based checks to share, with each pair counted once in first-appearance order. Defaults to all.")] = None,
        hide_opponent_sets: Annotated[bool, Field(description="Exclude opponent pastes from the shared URL and Discord text. Species, checked moves and damage stay visible.")] = True,
    ) -> CallToolResult:
        """Interactive optimizer, before/after comparison and matchup matrix for exact Showdown sets.

        Optimize the first set and compare up to five others against identical survival,
        KO or Speed benchmarks. Use optimize=false for comparison only. KO moves are
        hypothetical for builds without the move. Damage odds assume the attack hits.
        """
        try:
            data = await spread_lab(pokeapi, smogon, pokemon_paste, benchmarks, compare_pastes or [],
                                    optimize, regulation, natures)
            if share_build is not None and not 1 <= share_build <= len(data["builds"]):
                raise ValueError(f"Choose a share_build between 1 and {len(data['builds'])}")
            if share_checks is not None and share_build is None:
                raise ValueError("Specify share_build when selecting checks to share")
            text = [data["headline"], data["note"], "Damage odds assume the attack hits."]
            shares = []
            for goal, row in zip(data["goals"], data["builds"][0]["benchmarks"]):
                goal["sprite_urls"] = sprite_urls(row["opponent"])
            for build in data["builds"]:
                text.extend([build["purpose"], build["showdown_paste"], json.dumps(build["stats"])])
                if build.get("why"):
                    text.append(f"Why: {build['why']} Gives up: {'; '.join(build['sacrifices']) or 'no stat drops, no goals lost'}.")
                for row in build["benchmarks"]:
                    text.append(json.dumps(row, ensure_ascii=False, default=str))
                build["sprite_urls"] = sprite_urls(build["name"])
                snapshot = share_snapshot(build, regulation=data["follow_up"]["regulation"])
                shares.append({"snapshot": snapshot, **encode_share(snapshot, hide_opponents=True)})
            if share_build is not None:
                selected = encode_share(shares[share_build - 1]["snapshot"], share_checks,
                                        hide_opponents=hide_opponent_sets)
                data["share"] = selected
                text.extend(["Anyone with this link can read the selected build and checks. "
                             + ("Opponent sets hidden." if hide_opponent_sets else "Opponent sets included."),
                             selected["share_url"] or "Result too large for a link. Copy the set instead.",
                             selected["share_text"]])
            return CallToolResult(content=[TextContent(type="text", text="\n\n".join(text))],
                                  structuredContent=data, _meta={"vgc/shares": shares})
        except (TypeError, ValueError) as exc:
            return _error(error_response(ErrorCodes.INVALID_PARAMETER, str(exc)))
        except Exception as exc:
            return _error(error_response(ErrorCodes.API_ERROR, str(exc)))

    async def usage(name: str) -> dict[str, list[str]]:
        """Top usage moves/items/abilities for the editor; empty when there is no data."""
        try:
            u = await smogon.get_pokemon_usage(name) if smogon else None
        except Exception as exc:  # noqa: BLE001 - options are an affordance, never fail the card
            logger.debug("damage card: no usage for %s: %s", name, exc)
            u = None
        u = u or {}
        return {k: list(u.get(k) or {})[:12] for k in ("moves", "items", "abilities")}

    async def abilities(name: str) -> list[str]:
        """The species' abilities from the baked offline table; PokeAPI only for unknown names."""
        local = local_abilities(name)
        if local:
            return local
        try:
            return [_pretty(a) or a for a in await pokeapi.get_pokemon_abilities(name)]
        except Exception as exc:  # noqa: BLE001
            logger.debug("damage card: no abilities for %s: %s", name, exc)
            return []

    async def learnset(name: str) -> list[str]:
        """PokeAPI move ids the species can learn; [] when unavailable."""
        try:
            raw = await pokeapi.get_pokemon(name)
        except Exception as exc:  # noqa: BLE001
            logger.debug("damage card: no learnset for %s: %s", name, exc)
            return []
        moves = raw.get("moves") if isinstance(raw, dict) else None
        if not isinstance(moves, list):
            return []
        return [m["move"]["name"] for m in moves if isinstance(m, dict) and isinstance(m.get("move"), dict)]

    async def meta_names() -> list[str]:
        if not smogon:
            return []
        try:
            return top_usage_names(await smogon.get_usage_stats(), SPEED_BENCHMARK_MONS)
        except Exception as exc:  # noqa: BLE001
            logger.debug("damage card: no meta names: %r", exc)
            return []

    async def editor_options(atk: str, dfn: str) -> dict[str, Any]:
        """Usage, abilities, learnset and meta names at once, each within OPTIONS_DEADLINE_S.
        Suggestions are an affordance: a slow source (say Smogon on a cold start) leaves
        only its own options empty, never the others, and never times the card out."""
        empty: dict[str, list[str]] = {"moves": [], "items": [], "abilities": []}

        async def bounded(coro: Any, fallback: Any) -> Any:
            try:
                return await asyncio.wait_for(coro, OPTIONS_DEADLINE_S)
            except Exception as exc:  # noqa: BLE001 - incl. TimeoutError
                logger.debug("damage card: editor option skipped: %r", exc)
                return fallback

        got = await asyncio.gather(
            bounded(usage(atk), empty), bounded(usage(dfn), empty),
            bounded(abilities(atk), local_abilities(atk)),
            bounded(abilities(dfn), local_abilities(dfn)),
            bounded(learnset(atk), []), bounded(meta_names(), []),
        )
        keys = ("atk_usage", "def_usage", "atk_abilities", "def_abilities", "learnset", "meta")
        return dict(zip(keys, got))

    @mcp.tool(
        title="Render Damage Calc Card",
        annotations=_RENDER_ANNOTATIONS,
        meta=tool_meta("damage-calc"),
        description=DAMAGE_DESCRIPTION + FOLLOW_UP_NOTE + _RENDER_NOTE,
    )
    async def render_damage_calc(
        attacker_name: Annotated[str, Field(description="Attacking Pokemon (English or localized name)", min_length=1)],
        defender_name: Annotated[str, Field(description="Defending Pokemon (English or localized name)", min_length=1)],
        move_name: Annotated[str, Field(description="Move used", min_length=1)],
        takeaway: Annotated[str, Field(
            description="Your short tactical takeaway, shown on the card", max_length=1000,
        )] = "",
        attacker_nature: Annotated[Optional[str], Field(description="Attacker nature; Smogon's most common if omitted")] = None,
        attacker_spread: Annotated[Optional[str], Field(description="Attacker 'HP/Atk/Def/SpA/SpD/Spe': Stat Points (0-32, 66 total) in Champions, EVs in mainline; optional 'SP'/'EV' suffix and leading nature")] = None,
        defender_nature: Annotated[Optional[str], Field(description="Defender nature; Smogon's most common if omitted")] = None,
        defender_spread: Annotated[Optional[str], Field(description="Defender 'HP/Atk/Def/SpA/SpD/Spe': Stat Points (0-32, 66 total) in Champions, EVs in mainline; optional 'SP'/'EV' suffix and leading nature")] = None,
        attacker_item: Annotated[Optional[str], Field(description="Attacker item")] = None,
        defender_item: Annotated[Optional[str], Field(description="Defender item")] = None,
        attacker_ability: Annotated[Optional[str], Field(description="Attacker ability")] = None,
        defender_ability: Annotated[Optional[str], Field(description="Defender ability")] = None,
        attacker_tera_type: Annotated[Optional[str], Field(description="Attacker Tera type if Terastallized")] = None,
        defender_tera_type: Annotated[Optional[str], Field(description="Defender Tera type if Terastallized")] = None,
        weather: Annotated[Optional[str], Field(description="'sun', 'rain', 'sand' or 'snow'")] = None,
        terrain: Annotated[Optional[str], Field(description="'electric', 'grassy', 'psychic' or 'misty'")] = None,
        is_spread: Annotated[Optional[bool], Field(description="True for a spread move hitting both targets, False for one target left. Omit for single-target damage except grounded Expanding Force on Psychic Terrain, which defaults to both foes.")] = None,
        critical_hit: Annotated[bool, Field(description="Card opens with Crit on")] = False,
        helping_hand: Annotated[bool, Field(description="Card opens with Helping Hand on")] = False,
        screen: Annotated[bool, Field(description="Card opens with Reflect (physical) or Light Screen (special) on")] = False,
        attacker_stage: Annotated[Optional[int], Field(ge=-6, le=6, description="Attacker's stage on the attacking stat; omit for auto (the defender's Intimidate applies), any value incl. 0 is final")] = None,
        defender_stage: Annotated[int, Field(ge=-6, le=6, description="Defender's stage on the defending stat")] = 0,
        use_smogon_spreads: Annotated[bool, Field(description="Fill unset natures/spreads/items from Smogon usage")] = True,
        solve_survival: Annotated[bool, Field(description="Also find the defender's minimum HP + Def/SpD investment to survive the shown hit (the card's Survive button)")] = False,
        survival_threshold: Annotated[Literal["100", "93.75", "87.5", "81.25", "avoid_2hko"], Field(description="With solve_survival: rolls to survive ('100' = 16/16, '93.75' = 15/16, '87.5' = 14/16, '81.25' = 13/16) or 'avoid_2hko' (two hits never KO; Sitrus Berry / Leftovers counted)")] = "100",
        speed_target: Annotated[Optional[str], Field(description="With solve_survival: reserve the defender's Speed first. 'incineroar:90' = outspeed 90% of its usage spreads, 'incineroar' = its top-usage spread, '150' = outspeed that Speed stat, '20 SP' / '252 EV' = that Speed investment", max_length=60)] = None,
        solve_ko: Annotated[Optional[Literal["ohko_100", "ohko_93.75", "2hko_100"]], Field(description="Also find the attacker's minimum Atk/SpA investment to OHKO (all rolls / 15 of 16) or 2HKO (all roll pairs, defender's Sitrus/Leftovers counted) the current defender")] = None,
        meta_check: Annotated[bool, Field(description="Also benchmark the defender's current spread against the top 8 attackers in Smogon usage for the regulation")] = False,
        lang: Annotated[Optional[str], Field(description="Card language: en, ja, es, ko, fr, de, it, zh-Hans or zh-Hant. Default: detected from localized names, else en")] = None,
        apply_intimidate: Annotated[Optional[bool], Field(description="Defender's Intimidate on the attacker (-1 Atk; Defiant +1, Competitive +2 SpA, Guard Dog +1, Clear Amulet / Inner Focus etc. block). Default on; ignored when attacker_stage is set")] = None,
        intimidate_after_mega: Annotated[bool, Field(description="Mega attacker only: the Intimidate user switched in after the Mega Evolution. Default False: the pre-Mega ability met it (Metagross's Clear Body blocks)")] = False,
        canonical_inputs: Annotated[bool, Field(description="Names are already canonical English (as in a card's `inputs`); skip localized-name matching")] = False,
    ) -> CallToolResult:
        if lang is not None and resolve_lang(lang) is None:
            return _error(error_response(
                ErrorCodes.INVALID_PARAMETER, f"Unsupported lang {lang!r}", suggestions=list(LANGS[:3]),
            ))
        # An explicit attacker stage always wins, so Intimidate is never applied twice.
        intimidate_on = apply_intimidate is not False and attacker_stage is None
        # Localized names -> canonical English ids before anything else sees them.
        found: list[Optional[str]] = []

        def canon(kind: str, value: Optional[str]) -> Optional[str]:
            if canonical_inputs:  # card recalcs replay English ids; "Barrage" must stay Barrage in French
                return value
            ident, detected = to_canonical(kind, value, resolve_lang(lang))
            found.append(detected)
            return ident if detected and detected != "en" else value

        attacker_name, defender_name = canon("species", attacker_name) or attacker_name, canon("species", defender_name) or defender_name
        move_name = canon("move", move_name) or move_name
        attacker_item, defender_item = canon("item", attacker_item), canon("item", defender_item)
        attacker_ability, defender_ability = canon("ability", attacker_ability), canon("ability", defender_ability)
        attacker_nature, defender_nature = canon("nature", attacker_nature), canon("nature", defender_nature)
        attacker_tera_type, defender_tera_type = canon("type", attacker_tera_type), canon("type", defender_tera_type)
        lang_code = resolve_lang(lang) or detect_lang(found)
        bad = unknown_names({"move": [move_name], "item": [attacker_item, defender_item],
                             "ability": [attacker_ability, defender_ability]})
        if bad:
            return _error(error_response(ErrorCodes.INVALID_PARAMETER, bad[0], suggestions=bad[1]))

        # Same read-only format resolution calculate_damage_output runs, so the
        # spread unit here always matches the engine's (the v2 bug: SP strings
        # went in as *_evs and the engine converted 28 SP HP to 4 SP).
        cfg = get_regulation_config()
        champions = detect_champions_format(
            attacker_name, defender_name,
            sp_spread=_says_sp(attacker_spread) or _says_sp(defender_spread),
        )
        reg_code = cfg.session_regulation or inferred_regulation() or cfg.current_regulation
        if (cfg.get_format_system(reg_code) == "champions") != champions:
            reg_code = cfg.current_regulation
        params = {
            "attacker_name": attacker_name, "defender_name": defender_name, "move_name": move_name,
            "attacker_nature": attacker_nature, "attacker_spread": attacker_spread,
            "defender_nature": defender_nature, "defender_spread": defender_spread,
            "attacker_item": attacker_item, "defender_item": defender_item,
            "attacker_ability": attacker_ability, "defender_ability": defender_ability,
            "attacker_tera_type": attacker_tera_type, "defender_tera_type": defender_tera_type,
            "weather": weather, "terrain": terrain, "is_spread": is_spread,
            "use_smogon_spreads": use_smogon_spreads,
        }
        try:
            base_kwargs = engine_kwargs(params, champions)
        except ValueError as e:
            return _error(error_response(ErrorCodes.INVALID_PARAMETER, str(e)))

        # Which defensive stat the move hits, set once the move is known. Screens and the
        # attacker's stage follow the category; the defender's stage follows the stat hit.
        hit: dict[str, bool] = {"def": True}

        async def run(kwargs: dict[str, Any], crit: bool, hh: bool, screen_on: bool, physical: bool) -> dict[str, Any]:
            return await damage_handlers.calculate_damage_output(
                pokeapi,
                smogon,
                **kwargs,
                critical_hit=crit,
                helping_hand=hh,
                reflect=screen_on and physical,
                light_screen=screen_on and not physical,
                attacker_attack_stage=attacker_stage if physical else None,
                attacker_special_attack_stage=None if physical else attacker_stage,
                apply_defender_intimidate=apply_intimidate is not False,
                intimidate_after_mega=intimidate_after_mega,
                defender_defense_stage=defender_stage if hit["def"] else 0,
                defender_special_defense_stage=0 if hit["def"] else defender_stage,
            )

        async def calc(crit: bool, hh: bool, screen_on: bool, physical: bool) -> dict[str, Any]:
            return await run(base_kwargs, crit, hh, screen_on, physical)

        local = lang_code != "en"

        def loc(kind: str, value: Optional[str]) -> Optional[str]:
            return local_name(kind, value, lang_code) if local and value else value

        try:
            # Category decides the screen and which stat the stages apply to.
            move = await pokeapi.get_move(move_name, user_name=attacker_name)
            physical = getattr(getattr(move, "category", None), "value", "physical") == "physical"
            screen_label = "Reflect" if physical else "Light Screen"
            hit["def"] = hits_defense(move_name, physical)

            responses: dict[str, dict[str, Any]] = {}
            for crit, hh, scr in itertools.product((False, True), repeat=3):
                r = await calc(crit, hh, scr, physical)
                if _is_error(r):
                    return _error(r)
                responses[_variant_key(crit, hh, scr)] = r

            move_display = _pretty(move_name) or move_name
            def_display = format_showdown_species(defender_name)
            move_local, def_local = loc("move", move_display) or move_display, loc("species", defender_name) or def_display
            screen_key = "reflect" if physical else "light_screen"
            variants = []
            for crit, hh, scr in itertools.product((False, True), repeat=3):
                key = _variant_key(crit, hh, scr)
                r = responses[key]
                hp = int(r["defender_hp"])
                rolls = [int(x) for x in r["all_rolls"]]
                ohko, two = ko_odds(rolls, hp)
                lo, hi = int(r["damage"]["min"]), int(r["damage"]["max"])
                min_pct, max_pct = pct_of(lo, hp), pct_of(hi, hp)
                left_min, left_max = hp_left(max_pct), hp_left(min_pct)
                ko_local = ko_text(lang_code, ohko, two, lo, hi, hp) if local else r["ko_chance"]
                if r.get("blocked_reason"):
                    ko_local = t(lang_code, "psychic_block")
                parts = [t(lang_code, k) for k, on in (("crit", crit), ("helping_hand", hh), (screen_key, scr)) if on]
                variants.append({
                    "key": key,
                    "label": _variant_label(crit, hh, scr, screen_label),
                    "label_local": " + ".join(parts) if parts else t(lang_code, "none"),
                    "crit": crit,
                    "helping_hand": hh,
                    "screen": scr,
                    "rolls": rolls,
                    "min_damage": lo,
                    "max_damage": hi,
                    "min_percent": min_pct,
                    "max_percent": max_pct,
                    "range_label": f"{fmt_pct(min_pct)}-{fmt_pct(max_pct)}",
                    "ohko_chance": ohko,
                    "two_hko_chance": two,
                    "ko_label": r["ko_chance"],
                    "blocked_reason": r.get("blocked_reason"),
                    "ko_local": ko_local,
                    "headline": r.get("blocked_reason") or variant_headline(
                        r["ko_chance"], move_display, def_display, min_pct, max_pct),
                    "headline_local": t(lang_code, "headline", ko=ko_local, move=move_local, defender=def_local,
                                        min=fmt_pct(min_pct), max=fmt_pct(max_pct)) if local else None,
                    "hp_left_min_percent": left_min,
                    "hp_left_max_percent": left_max,
                    "hp_left_label": f"HP left: {fmt_pct(left_min)}-{fmt_pct(left_max)}",
                    "damage_label": f"Damage: {fmt_pct(min_pct)}-{fmt_pct(max_pct)}"
                    + (" (overkill)" if min_pct >= 100 else ""),
                    "modifiers": list(r.get("modifiers") or []),
                })

            active_key = _variant_key(critical_hit, helping_hand, screen)
            active = responses[active_key]
            spread = bool(active.get("is_spread", is_spread))
            atk_types = await pokeapi.get_pokemon_types(attacker_name)
            def_types = await pokeapi.get_pokemon_types(defender_name)
            spreads_used = active.get("spreads_used") or {}
            atk_nature, atk_set = _set_parts(spreads_used.get("attacker", ""))
            def_nature, def_set = _set_parts(spreads_used.get("defender", ""))
            active_variant = next(v for v in variants if v["key"] == active_key)
            eff = effectiveness(active.get("type_effectiveness", 1.0))
            if not takeaway:
                for v in variants:  # server takeaway follows the toggles
                    v["takeaway"] = v["blocked_reason"] or (
                        default_takeaway(move_display, def_display, spread, eff, v) if not local else v["headline_local"]
                    )

            def mon_view(side: str, name: str, types: list[str], nature: str, spread: str) -> dict[str, Any]:
                item, ability = _pretty(active.get(f"{side}_item")), _pretty(active.get(f"{side}_ability"))
                tera = _pretty(active.get(f"{side}_tera"))
                return {
                    "name": name,
                    "display": loc("species", name) or format_showdown_species(name),
                    "display_en": format_showdown_species(name),
                    "sprite_url": sprite_url(name), "sprite_urls": sprite_urls(name),
                    "types": list(types),
                    "nature": nature,
                    "spread": spread,
                    "item": item,
                    "ability": ability,
                    "tera_type": tera,
                    "labels": {"item": loc("item", item), "ability": loc("ability", ability),
                               "nature": loc("nature", nature), "tera_type": loc("type", tera),
                               "types": [loc("type", x) for x in types]},
                }

            data: dict[str, Any] = {
                "card": "damage_calc",
                "lang": lang_code,
                "headline": active_variant["headline_local"] or active_variant["headline"],
                "attacker": mon_view("attacker", attacker_name, atk_types, atk_nature, atk_set),
                "defender": {**mon_view("defender", defender_name, def_types, def_nature, def_set),
                             "hp": int(active["defender_hp"])},
                "move": {
                    "name": move_name,
                    "display": move_local,
                    "display_en": move_display,
                    "type": str(active.get("move_type") or "").title(),
                    "type_local": loc("type", str(active.get("move_type") or "").title()),
                    "category": str(active.get("move_category") or "").title(),
                    "base_power": active.get("base_power"),
                    "is_spread": spread,
                    "defending_stat": "Def" if hit["def"] else "SpD",
                },
                "effectiveness": eff,
                "field": {"weather": weather, "terrain": terrain},
                "screen_label": screen_label,
                "toggles": {"crit": critical_hit, "helping_hand": helping_hand, "screen": screen},
                "active_variant": active_key,
                "variants": variants,
                "takeaway": takeaway or active_variant["takeaway"],
                "takeaway_source": "model" if takeaway else "server",
                "showdown_paste": {
                    "attacker": active.get("attacker_showdown_paste"),
                    "defender": active.get("defender_showdown_paste"),
                },
                "data_source": active.get("data_source"),
            }
            data["intimidate"] = intimidate_view(active, attacker_stage, intimidate_on, attacker_name, intimidate_after_mega)
            if not local:  # v1-v3 shape: English display names, the engine headline
                data["headline"] = active_variant["headline"]
            unit = "SP" if champions else "EV"
            caps = (SP_MAX_PER_STAT, SP_MAX_TOTAL) if champions else (EV_MAX_PER_STAT, EV_MAX_TOTAL)
            data["attacker"]["spread_unit"] = data["defender"]["spread_unit"] = unit
            data["spread_unit"] = unit
            data["regulation"] = {
                "code": reg_code,
                "name": cfg.get_regulation(reg_code).get("name", reg_code),
                "format_system": "champions" if champions else "mainline",
            }
            opts = await editor_options(attacker_name, defender_name)
            atk_usage, def_usage = opts["atk_usage"], opts["def_usage"]
            # The engine's resolved set, so tools/call with these inputs reproduces this card.
            data["inputs"] = {
                "attacker_name": attacker_name,
                "defender_name": defender_name,
                "move_name": move_display,
                "attacker_nature": atk_nature or None,
                "attacker_spread": f"{atk_set.split()[0]} {unit}" if atk_set else None,
                "attacker_item": data["attacker"]["item"],
                "attacker_ability": data["attacker"]["ability"],
                "attacker_tera_type": data["attacker"]["tera_type"],
                "defender_nature": def_nature or None,
                "defender_spread": f"{def_set.split()[0]} {unit}" if def_set else None,
                "defender_item": data["defender"]["item"],
                "defender_ability": data["defender"]["ability"],
                "defender_tera_type": data["defender"]["tera_type"],
                "weather": weather,
                "terrain": terrain,
                "is_spread": is_spread,
                "attacker_stage": attacker_stage,  # None = auto (Intimidate may apply); a number = manual
                "apply_intimidate": apply_intimidate,
                "intimidate_after_mega": intimidate_after_mega,
                "canonical_inputs": True,
                "defender_stage": defender_stage,
                "critical_hit": critical_hit,
                "helping_hand": helping_hand,
                "screen": screen,
                "use_smogon_spreads": False,
                "lang": lang_code,
            }  # regulation and unit live in data["regulation"] / data["spread_caps"]: not tool params
            data["spread_caps"] = {"unit": unit, "per_stat": caps[0], "total": caps[1]}
            data["tera_allowed"] = not champions  # Champions has Mega Evolution, no Tera
            data["natures"] = NATURE_OPTIONS if not local else [
                {**n, "label": loc("nature", n["name"])} for n in NATURE_OPTIONS]
            data["move_options"] = _dedupe([move_display, *atk_usage["moves"]], 12)
            data["item_options"] = {
                side: _dedupe([
                    data[side]["item"],
                    *(mega_stones_for(name, reg_code) if champions else []),
                    *u["items"], *VGC_ITEMS,
                ], 60)
                for side, name, u in (("attacker", attacker_name, atk_usage), ("defender", defender_name, def_usage))
            }
            data["ability_options"] = {
                "attacker": _dedupe([data["attacker"]["ability"], *opts["atk_abilities"], *atk_usage["abilities"]], 8),
                "defender": _dedupe([data["defender"]["ability"], *opts["def_abilities"], *def_usage["abilities"]], 8),
            }
            data["pickers"] = build_pickers(data, opts, reg_code, champions, lang_code)
            inp = data["inputs"]
            data["pokepaste"] = {side: set_paste(
                data[side]["display_en"], inp[f"{side}_item"], inp[f"{side}_ability"], inp[f"{side}_tera_type"],
                inp[f"{side}_nature"], inp[f"{side}_spread"], unit, [move_display] if side == "attacker" else [],
            ) for side in ("attacker", "defender")}
            data["pokepaste"]["both"] = data["pokepaste"]["attacker"] + "\n\n" + data["pokepaste"]["defender"]
            for v in variants:
                v["matchup_text"] = matchup_line(data, v)
            data["matchup_text"] = active_variant["matchup_text"]
            data["speed_benchmarks"] = {
                "pokemon": [{"value": n, "label": loc("species", n) or n} for n in opts["meta"]],
                "percentiles": list(SPEED_PERCENTILES),
            }
            if solve_survival:
                speed = None
                if speed_target:
                    try:
                        speed = await resolve_speed_target(
                            speed_target, pokeapi=pokeapi, smogon=smogon, defender_name=defender_name,
                            nature=data["inputs"]["defender_nature"], champions=champions,
                        )
                    except (ValueError, asyncio.TimeoutError) as e:
                        return _error(error_response(ErrorCodes.INVALID_PARAMETER, f"speed_target: {e}"))
                if speed and not speed["possible"]:
                    data["survival"] = {**await solve(data, champions, physical, run, hit["def"], survival_threshold),
                                        "speed": speed, "speed_met": False}
                else:
                    data["survival"] = await solve(data, champions, physical, run, hit["def"], survival_threshold, speed)
            if solve_ko:
                data["ko_solver"] = await solve_attack(data, champions, physical, run, solve_ko)
            if meta_check:
                data["meta_check"] = await run_meta_check(
                    data, pokeapi=pokeapi, smogon=smogon, champions=champions, lang=lang_code,
                )
            return _result(damage_markdown(data), data)
        except Exception as e:  # noqa: BLE001 - surface as a structured tool error
            return _error(api_error("damage engine", str(e)))

    @mcp.tool(
        title="Render Team Card",
        annotations=_RENDER_ANNOTATIONS,
        meta=tool_meta("team-card"),
        description=(
            "Interactive team card: six slots (species, item, ability, Tera or Mega "
            "Stone, nature and EV/SP spread, moves) with the regulation and the same "
            "legality check as validate_team_legality. Uses `paste`, else the session "
            "team. lang: 9 languages. " + FOLLOW_UP_NOTE + _RENDER_NOTE
        ),
    )
    async def render_team_card(
        paste: Annotated[Optional[str], Field(description="Showdown team paste; omit to show the current session team")] = None,
        notes: Annotated[str, Field(description="Your short notes on the team, shown on the card", max_length=2000)] = "",
        regulation: Annotated[Optional[str], Field(description="Regulation code or phrase (e.g. 'reg_f', 'Reg MC'); defaults to the session or the paste's inferred format")] = None,
        lang: Annotated[Optional[str], Field(description="Card language: en, ja, es, ko, fr, de, it, zh-Hans or zh-Hant (default en)")] = None,
    ) -> CallToolResult:
        lang_code = resolve_lang(lang) or "en"
        if lang is not None and resolve_lang(lang) is None:
            return _error(error_response(ErrorCodes.INVALID_PARAMETER, f"Unsupported lang {lang!r}",
                                         suggestions=list(LANGS[:3])))
        cfg = get_regulation_config()
        try:
            if regulation:
                reg_code = resolve_regulation(regulation, cfg)
                if not reg_code:
                    return _error(error_response(
                        ErrorCodes.INVALID_PARAMETER,
                        f"Unknown regulation: {regulation}",
                        suggestions=cfg.list_regulation_codes()[:3],
                    ))
            else:
                reg_code = cfg.current_regulation

            if paste and paste.strip():
                parsed_team = parse_team_uncapped(paste)
                if not parsed_team:
                    return _error(error_response(ErrorCodes.PARSE_ERROR, "No Pokemon found in paste"))
                if len(parsed_team) > 6:
                    return _error(error_response(
                        ErrorCodes.INVALID_PARAMETER,
                        f"A team has at most 6 Pokemon; the paste has {len(parsed_team)}",
                        suggestions=["Remove the extra sets and render again"],
                    ))
                if not regulation and cfg.session_regulation is None:
                    info = infer_format_from_pokemon(
                        [p.species for p in parsed_team],
                        cfg,
                        items=[p.item for p in parsed_team],
                        sp_spread=any(has_sp_spread(p) for p in parsed_team),
                    )
                    reg_code = info.get("regulation") or reg_code
                hint = cfg.get_format_system(reg_code)
                builds = []
                for p in parsed_team:
                    species = p.species.lower().replace(" ", "-")
                    base = await pokeapi.get_base_stats(species)
                    types = await pokeapi.get_pokemon_types(species)
                    builds.append(parsed_to_pokemon_build(
                        p, base, types, extra_kwargs={"name": species}, format_hint=hint,
                    ))
                slots = [TeamSlot(pokemon=b, slot_index=i) for i, b in enumerate(builds)]
                # model_construct skips the species-clause validator so the
                # legality check can report a duplicate instead of crashing.
                team = Team.model_construct(name="Pasted team", slots=slots)
                source = "paste"
            else:
                current = team_manager.get_current_team()
                if not current or not current.slots:
                    return _error(error_response(
                        ErrorCodes.INVALID_PARAMETER,
                        "No team to show. Pass a Showdown paste or add Pokemon first.",
                    ))
                team = current
                source = "session"

            reg = get_regulation(reg_code)
            legality = validate_team_rules(team, reg_code)
            data: dict[str, Any] = {
                "card": "team_card",
                "lang": lang_code,
                "source": source,
                "regulation": {
                    "code": reg_code,
                    "name": reg.name if reg else reg_code,
                    "format_system": cfg.get_format_system(reg_code),
                },
                "legality": {
                    "valid": bool(legality.get("valid")),
                    "violations": list(legality.get("violations") or ([legality["error"]] if legality.get("error") else [])),
                    "warnings": list(legality.get("warnings") or []),
                },
                "slots": [_slot_view(i, s.pokemon, lang_code) for i, s in enumerate(team.slots)],
                "notes": notes,
            }
            # The repo exporter on the original builds keeps IVs (e.g. 0 Atk / 0 Spe Trick Room sets).
            data["pokepaste"] = "\n\n".join(pokemon_build_to_showdown(slot.pokemon) for slot in team.slots)
            return _result(team_markdown(data), data)
        except Exception as e:  # noqa: BLE001 - surface as a structured tool error
            return _error(api_error("team card", str(e)))

    @mcp.tool(
        title="Render Speed Tier Ladder",
        annotations=_RENDER_ANNOTATIONS,
        meta=tool_meta("speed-tiers"),
        description=(
            "Speed ladder: Normal, Tailwind (ally Speed x2) and Trick Room views with base/effective "
            "Speed, Scarf/Booster/stage/Paralysis tags, ties and who moves before `your_pokemon`. "
            "Same engine as compare_speed. lang: 9 languages; localized names "
            "accepted. " + FOLLOW_UP_NOTE + _RENDER_NOTE
        ),
    )
    async def render_speed_tiers(
        entries: Annotated[list[SpeedEntry], Field(min_length=1, max_length=24, description="Pokemon to rank")],
        your_pokemon: Annotated[Optional[str], Field(description="Name of the entry to highlight as yours")] = None,
        reasoning: Annotated[str, Field(description="Your short speed-control reasoning, shown on the card", max_length=1000)] = "",
        default_view: Annotated[Literal["normal", "tailwind", "trick_room"], Field(description="View the card opens on")] = "normal",
        lang: Annotated[Optional[str], Field(description="Card language: en, ja, es, ko, fr, de, it, zh-Hans or zh-Hant. Default: detected from localized names, else en")] = None,
    ) -> CallToolResult:
        if lang is not None and resolve_lang(lang) is None:
            return _error(error_response(ErrorCodes.INVALID_PARAMETER, f"Unsupported lang {lang!r}",
                                         suggestions=list(LANGS[:3])))
        try:
            entries = [SpeedEntry.model_validate(e) for e in entries]
            found: list[Optional[str]] = []
            for e in entries:  # localized species / nature -> canonical before the stat engine
                for attr, kind in (("name", "species"), ("nature", "nature")):
                    ident, detected = to_canonical(kind, getattr(e, attr), resolve_lang(lang))
                    found.append(detected)
                    if detected and detected != "en" and ident:
                        setattr(e, attr, ident)
            if your_pokemon:
                ident, detected = to_canonical("species", your_pokemon, resolve_lang(lang))
                found.append(detected)
                if detected and detected != "en" and ident:
                    your_pokemon = ident
            lang_code = resolve_lang(lang) or detect_lang(found)
            champions = detect_champions_format(*(e.name for e in entries))
            mine = normalize_pokemon_name(your_pokemon) if your_pokemon else None
            rows: list[dict[str, Any]] = []
            marked = False
            for e in entries:
                if champions and e.speed is None and e.speed_investment > 32:
                    return _error(error_response(
                        ErrorCodes.INVALID_PARAMETER,
                        f"{e.name}: Champions Speed Stat Points must be 0-32",
                    ))
                try:
                    nature = Nature(e.nature.lower())
                except ValueError:
                    return _error(error_response(ErrorCodes.INVALID_NATURE, f"Invalid nature: {e.nature}"))
                # A held Mega Stone battles at the Mega form's Speed (Gen 7+ rule).
                from vgc_mcp_core.calc.effective_speed import mega_form
                base = await pokeapi.get_base_stats(mega_form(e.name, e.item) or e.name)
                try:  # types only colour the monogram; never fail the ladder over them
                    types = list(await pokeapi.get_pokemon_types(e.name))
                except Exception as exc:  # noqa: BLE001
                    logger.debug("speed card: no types for %s: %s", e.name, exc)
                    types = []
                calc_fn = calculate_speed_sp if champions else calculate_speed
                stat = e.speed or calc_fn(base.speed, 31, e.speed_investment, 50, nature)
                speed = apply_stage_modifier(stat, e.stage)
                tags = [f"{e.stage:+d} Spe"] if e.stage else []
                if e.speed_boost:
                    speed = apply_speed_modifier(speed, 1.5)
                    tags.append("Booster")
                if e.item and normalize_item(e.item) == "choice-scarf":
                    speed = apply_speed_modifier(speed, 1.5)
                    tags.append("Scarf")
                tailwind = apply_speed_modifier(speed, 2.0) if e.side == "ally" else speed
                if e.paralyzed:
                    speed = apply_speed_modifier(speed, 0.5)
                    tailwind = apply_speed_modifier(tailwind, 0.5)
                    tags.append("Paralysis")
                is_yours = bool(mine) and not marked and normalize_pokemon_name(e.name) == mine
                marked = marked or is_yours
                rows.append({
                    "name": e.name,
                    "display": format_showdown_species(e.name),
                    "display_local": local_name("species", e.name, lang_code) if lang_code != "en" else None,
                    "sprite_url": sprite_url(e.name), "sprite_urls": sprite_urls(e.name),
                    "nature": nature.value.title(),
                    "speed_investment": e.speed_investment,
                    "item": _pretty(e.item),
                    "ability": _pretty(e.ability),
                    "types": types,
                    "base_speed": base.speed,
                    "stat_speed": stat,
                    "normal_speed": speed,
                    "tailwind_speed": tailwind,
                    "tags": tags,
                    "side": e.side,
                    "is_yours": is_yours,
                })
            data: dict[str, Any] = {
                "card": "speed_tiers",
                "lang": lang_code,
                "format_system": "champions" if champions else "mainline",
                "investment_unit": "SP" if champions else "EV",
                "your_pokemon": your_pokemon,
                "default_view": default_view,
                "reasoning": reasoning,
                "entries": rows,
                "views": build_speed_views(rows),
            }
            return _result(speed_markdown(data), data)
        except Exception as e:  # noqa: BLE001 - surface as a structured tool error
            return _error(api_error("speed engine", str(e)))
