"""MCP Apps render tools: interactive cards for damage, teams and speed.

These are presentation tools. The data tools (calculate_damage_output,
validate_team_legality, compare_speed, ...) stay UI-free; a render tool reuses
the same engines, then returns the full result twice: as ``structuredContent``
for the card and as a Markdown text block with every value the card shows, so
clients without MCP Apps lose nothing.
"""

from __future__ import annotations

import asyncio
import itertools
import json
import logging
import re
from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import CallToolResult, TextContent, ToolAnnotations
from pydantic import BaseModel, Field

from vgc_mcp.ui import register_ui_resources, tool_meta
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
from vgc_mcp_core.calc.speed_control import apply_speed_modifier, apply_stage_modifier
from vgc_mcp_core.calc.stats import calculate_speed
from vgc_mcp_core.calc.stats_champions import calculate_speed_sp
from vgc_mcp_core.formats.showdown import (
    ParsedPokemon,
    ShowdownParseError,
    format_showdown_species,
    has_sp_spread,
    parse_showdown_pokemon,
    parsed_to_pokemon_build,
)
from vgc_mcp_core.models.move import GEN9_SPECIAL_MOVES
from vgc_mcp_core.models.pokemon import Nature, PokemonBuild, get_nature_modifier
from vgc_mcp_core.models.team import Team, TeamSlot
from vgc_mcp_core.rules.format_detect import detect_champions_format, inferred_regulation
from vgc_mcp_core.rules.regulation_loader import get_regulation_config
from vgc_mcp_core.rules.regulation_router import infer_format_from_pokemon, resolve_regulation
from vgc_mcp_core.rules.vgc_rules import get_regulation, validate_team_rules
from vgc_mcp_core.team.manager import TeamManager
from vgc_mcp_core.tools import damage_handlers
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
    "Renders an interactive card for the user in MCP Apps clients (Claude, "
    "ChatGPT and others); other clients get the same values as text. Call it "
    "AFTER the underlying data/calc work, when presenting the final result. Do "
    "not repeat the card's contents underneath; reply with a short takeaway."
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
        "is_spread": bool(args.get("is_spread")),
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


def _set_parts(line: str) -> tuple[str, str]:
    """'Jolly 4/252/0/0/0/252 Garchomp @ ...' -> ('Jolly', '4/252/0/0/0/252')."""
    tokens = (line or "").split()
    if len(tokens) < 2:
        return "", ""
    spread = tokens[1] + (" SP" if len(tokens) > 2 and tokens[2] == "SP" else "")
    return tokens[0], spread


def damage_markdown(data: dict[str, Any]) -> str:
    atk, dfn, mv = data["attacker"], data["defender"], data["move"]

    def mon(m: dict[str, Any]) -> str:
        # Item and ability once, nature + spread once (v1 printed them twice).
        held = " · ".join(x for x in (f"@ {m['item']}" if m["item"] else "", m["ability"] or "") if x)
        parts = [f"{m['display']} [{'/'.join(m['types'])}]", held, f"{m['nature']} {m['spread']}".strip()]
        tera = f"; Tera {m['tera_type']}" if m["tera_type"] else ""
        return " — ".join(p for p in parts if p) + tera

    lines = [
        data["headline"],
        "",
        f"**Attacker:** {mon(atk)}",
        f"**Defender:** {mon(dfn)} ({dfn['hp']} HP)",
        f"**Move:** {mv['display']} ({mv['type']}, {mv['category']}, {mv['base_power']} BP)",
        f"**Effectiveness:** {data['effectiveness']['text']}",
    ]
    if data.get("regulation"):
        units = "Stat Points (SP)" if data["spread_unit"] == "SP" else "EVs"
        lines.append(f"**Regulation:** {data['regulation']['name']}; spreads are {units}")
    field = [f"{k.title()}: {v}" for k, v in data["field"].items() if v]
    if field:
        lines.append("**Field:** " + ", ".join(field))
    active = next(v for v in data["variants"] if v["key"] == data["active_variant"])
    if data["takeaway"]:
        # A model takeaway is about the opening calc; server ones exist per variant.
        about = f" (for {active['label']})" if data["takeaway_source"] == "model" else ""
        lines.append(f"**Takeaway{about}:** {data['takeaway']}")
    if data.get("survival"):
        sv = data["survival"]
        lines.append(f"**Survive this hit:** {sv['label']}. {sv['note']}")
    lines += [
        "",
        f"Shown first: {active['label']}",
        "",
        "| Toggles | Damage | % HP | KO |",
        "|---|---|---|---|",
    ]
    for v in data["variants"]:
        lines.append(
            f"| {v['label']} | {v['min_damage']}-{v['max_damage']} | "
            f"{_pct(v['min_percent'])}-{_pct(v['max_percent'])} | {v['ko_label']} |"
        )
    lines += ["", "**Per toggle set:** 16 rolls, OHKO% / 2HKO%, HP left, damage, applied modifiers"]
    for v in data["variants"]:
        rolls = ", ".join(f"{r} ({roll_pct(r, dfn['hp'])})" for r in v["rolls"])
        mods = ", ".join(v["modifiers"]) or "none"
        lines.append(
            f"- {v['label']}: {v['headline']}. Rolls {rolls} "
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


def _slot_view(index: int, build: PokemonBuild) -> dict[str, Any]:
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
    return "\n".join(lines)


async def solve(data: dict[str, Any], champions: bool, physical: bool, run: Any, hits_def: bool) -> dict[str, Any]:
    """Minimum HP + the stat the move hits (Def, or SpD for most special moves;
    ``hits_def`` comes from hits_defense) for the defender to survive every
    roll of the card's active variant, keeping its nature, item, ability, Tera,
    stages, field and other stats. Budget = cap minus the other four stats.

    Same engine call as the card, on the card's resolved ``inputs``. For each HP
    step a binary search finds the least defense (damage falls as defense
    rises), then the smallest total wins, ties going to more HP.
    """
    inputs, caps = data["inputs"], data["spread_caps"]
    unit, active = caps["unit"], next(v for v in data["variants"] if v["key"] == data["active_variant"])
    def_idx = 2 if hits_def else 4
    stat = "Def" if hits_def else "SpD"
    current = [int(x) for x in (inputs["defender_spread"] or "0/0/0/0/0/0").split()[0].split("/")]
    budget = caps["total"] - sum(v for i, v in enumerate(current) if i not in (0, def_idx))
    grid = investment_grid(champions)
    nature = inputs.get("defender_nature") or "Serious"
    cache: dict[tuple[int, int], dict[str, Any]] = {}

    async def hit(hp: int, dv: int) -> dict[str, Any]:
        if (hp, dv) not in cache:
            spread = list(current)
            spread[0], spread[def_idx] = hp, dv
            kwargs = engine_kwargs({**inputs, "defender_spread": "/".join(map(str, spread)) + f" {unit}"}, champions)
            r = await run(kwargs, active["crit"], active["helping_hand"], active["screen"], physical)
            if _is_error(r):
                raise ValueError(r.get("message") or "damage engine error")
            cache[(hp, dv)] = r
        return cache[(hp, dv)]

    async def survives(hp: int, dv: int) -> bool:
        r = await hit(hp, dv)
        return int(r["damage"]["max"]) < int(r["defender_hp"])

    best: Optional[tuple[int, int]] = None
    for hp in grid:
        if hp > budget:
            break
        options = [d for d in grid if hp + d <= budget]
        if not options or not await survives(hp, options[-1]):
            continue
        lo, hi = 0, len(options) - 1
        while lo < hi:
            mid = (lo + hi) // 2
            if await survives(hp, options[mid]):
                hi = mid
            else:
                lo = mid + 1
        cand = (hp, options[lo])
        if best is None or sum(cand) < sum(best) or (sum(cand) == sum(best) and cand[0] > best[0]):
            best = cand
    toggles = active["label"] if active["label"] != "None" else "no toggles"
    base = {"unit": unit, "stat": stat, "nature": nature.title(), "budget": budget,
            "variant": active["key"], "variant_label": toggles,
            "note": f"For the shown calc ({toggles}); other toggles are not included. "
                    f"Keeps the defender's other stats, so {budget} {unit} are available for HP + {stat}."}
    if best is None:
        return {**base, "survives": False, "hp": None, "defense": None, "spread": None,
                "label": f"Can't survive this hit with any HP / {stat} spread within {budget} {unit} "
                         f"({nature.title()}); change the nature, item or Tera, or free up other stats."}
    hp, dv = best
    r = await hit(hp, dv)
    spread = list(current)
    spread[0], spread[def_idx] = hp, dv
    defender_hp = int(r["defender_hp"])
    lo_pct, hi_pct = pct_of(int(r["damage"]["min"]), defender_hp), pct_of(int(r["damage"]["max"]), defender_hp)
    unit_word = "SPs" if unit == "SP" else "EVs"
    return {**base, "survives": True, "hp": hp, "defense": dv,
            "spread": "/".join(map(str, spread)), "spread_input": "/".join(map(str, spread)) + f" {unit}",
            "defender_hp": defender_hp, "min_percent": lo_pct, "max_percent": hi_pct,
            "already_survives": int(active["max_damage"]) < int(data["defender"]["hp"]),
            "label": f"{hp} HP / {dv} {stat} {unit_word} ({nature.title()}) -> survives 100% "
                     f"({fmt_pct(lo_pct)}-{fmt_pct(hi_pct)})"}


def register_render_tools(
    mcp: FastMCP,
    pokeapi: PokeAPIClient,
    smogon: SmogonStatsClient,
    team_manager: TeamManager,
) -> None:
    """Register the three MCP Apps render tools and their ui:// resources."""
    register_ui_resources(mcp)

    async def usage(name: str) -> dict[str, list[str]]:
        """Top usage moves/items/abilities for the editor; empty when there is no data."""
        try:
            u = await smogon.get_pokemon_usage(name) if smogon else None
        except Exception as exc:  # noqa: BLE001 - options are an affordance, never fail the card
            logger.debug("damage card: no usage for %s: %s", name, exc)
            u = None
        u = u or {}
        return {k: list(u.get(k) or {})[:12] for k in ("moves", "items", "abilities")}

    async def editor_options(atk: str, dfn: str) -> tuple[Any, Any, list[str], list[str]]:
        """Usage + abilities for both sides at once, within OPTIONS_DEADLINE_S. Suggestions
        are an affordance: on a slow network the card gets minimal options, not a timeout."""
        empty: dict[str, list[str]] = {"moves": [], "items": [], "abilities": []}
        try:
            got = await asyncio.wait_for(
                asyncio.gather(usage(atk), usage(dfn), abilities(atk), abilities(dfn)), OPTIONS_DEADLINE_S
            )
            return got[0], got[1], got[2], got[3]
        except Exception as exc:  # noqa: BLE001 - incl. TimeoutError
            logger.debug("damage card: editor options skipped: %r", exc)
            return empty, empty, [], []

    async def abilities(name: str) -> list[str]:
        try:
            return [_pretty(a) or a for a in await pokeapi.get_pokemon_abilities(name)]
        except Exception as exc:  # noqa: BLE001
            logger.debug("damage card: no abilities for %s: %s", name, exc)
            return []

    @mcp.tool(
        title="Render Damage Calc Card",
        annotations=_RENDER_ANNOTATIONS,
        meta=tool_meta("damage-calc"),
        description=(
            "Interactive damage calc card: sprites, HP bar, KO badge, 16 rolls, Crit / Helping "
            "Hand / Screen toggles (8 variants, same engine as calculate_damage_output). Spreads "
            "follow the session regulation: Stat Points in Champions, EVs in mainline ('SP'/'EV' "
            "suffix optional). The user can edit the matchup and solve a survival spread in the "
            "card; edits reach you via ui/update-model-context. " + _RENDER_NOTE
        ),
    )
    async def render_damage_calc(
        attacker_name: Annotated[str, Field(description="Attacking Pokemon", min_length=1)],
        defender_name: Annotated[str, Field(description="Defending Pokemon", min_length=1)],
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
        is_spread: Annotated[bool, Field(description="Spread move hitting two targets (0.75x)")] = False,
        critical_hit: Annotated[bool, Field(description="Card opens with Crit on")] = False,
        helping_hand: Annotated[bool, Field(description="Card opens with Helping Hand on")] = False,
        screen: Annotated[bool, Field(description="Card opens with Reflect (physical) or Light Screen (special) on")] = False,
        attacker_stage: Annotated[int, Field(ge=-6, le=6, description="Attacker's stage on the attacking stat (-1 for Intimidate)")] = 0,
        defender_stage: Annotated[int, Field(ge=-6, le=6, description="Defender's stage on the defending stat")] = 0,
        use_smogon_spreads: Annotated[bool, Field(description="Fill unset natures/spreads/items from Smogon usage")] = True,
        solve_survival: Annotated[bool, Field(description="Also find the defender's minimum HP + Def/SpD investment to survive the shown hit (the card's Survive button)")] = False,
    ) -> CallToolResult:
        # Same read-only format resolution calculate_damage_output runs, so the
        # spread unit here always matches the engine's (the v2 bug: SP strings
        # went in as *_evs and the engine converted 28 SP HP to 4 SP).
        cfg = get_regulation_config()
        champions = detect_champions_format(attacker_name, defender_name)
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
                attacker_attack_stage=attacker_stage if physical else 0,
                attacker_special_attack_stage=0 if physical else attacker_stage,
                defender_defense_stage=defender_stage if hit["def"] else 0,
                defender_special_defense_stage=0 if hit["def"] else defender_stage,
            )

        async def calc(crit: bool, hh: bool, screen_on: bool, physical: bool) -> dict[str, Any]:
            return await run(base_kwargs, crit, hh, screen_on, physical)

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
                variants.append({
                    "key": key,
                    "label": _variant_label(crit, hh, scr, screen_label),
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
                    "headline": variant_headline(r["ko_chance"], move_display, def_display, min_pct, max_pct),
                    "hp_left_min_percent": left_min,
                    "hp_left_max_percent": left_max,
                    "hp_left_label": f"HP left: {fmt_pct(left_min)}-{fmt_pct(left_max)}",
                    "damage_label": f"Damage: {fmt_pct(min_pct)}-{fmt_pct(max_pct)}"
                    + (" (overkill)" if min_pct >= 100 else ""),
                    "modifiers": list(r.get("modifiers") or []),
                })

            active_key = _variant_key(critical_hit, helping_hand, screen)
            active = responses[active_key]
            atk_types = await pokeapi.get_pokemon_types(attacker_name)
            def_types = await pokeapi.get_pokemon_types(defender_name)
            spreads_used = active.get("spreads_used") or {}
            atk_nature, atk_set = _set_parts(spreads_used.get("attacker", ""))
            def_nature, def_set = _set_parts(spreads_used.get("defender", ""))
            active_variant = next(v for v in variants if v["key"] == active_key)
            eff = effectiveness(active.get("type_effectiveness", 1.0))
            if not takeaway:
                for v in variants:  # server takeaway follows the toggles
                    v["takeaway"] = default_takeaway(move_display, def_display, is_spread, eff, v)
            data: dict[str, Any] = {
                "card": "damage_calc",
                "headline": active_variant["headline"],
                "attacker": {
                    "name": attacker_name,
                    "display": format_showdown_species(attacker_name),
                    "sprite_url": sprite_url(attacker_name), "sprite_urls": sprite_urls(attacker_name),
                    "types": list(atk_types),
                    "nature": atk_nature,
                    "spread": atk_set,
                    "item": _pretty(active.get("attacker_item")),
                    "ability": _pretty(active.get("attacker_ability")),
                    "tera_type": _pretty(active.get("attacker_tera")),
                },
                "defender": {
                    "name": defender_name,
                    "display": def_display,
                    "sprite_url": sprite_url(defender_name), "sprite_urls": sprite_urls(defender_name),
                    "types": list(def_types),
                    "nature": def_nature,
                    "spread": def_set,
                    "item": _pretty(active.get("defender_item")),
                    "ability": _pretty(active.get("defender_ability")),
                    "tera_type": _pretty(active.get("defender_tera")),
                    "hp": int(active["defender_hp"]),
                },
                "move": {
                    "name": move_name,
                    "display": move_display,
                    "type": str(active.get("move_type") or "").title(),
                    "category": str(active.get("move_category") or "").title(),
                    "base_power": active.get("base_power"),
                    "is_spread": is_spread,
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
            unit = "SP" if champions else "EV"
            caps = (SP_MAX_PER_STAT, SP_MAX_TOTAL) if champions else (EV_MAX_PER_STAT, EV_MAX_TOTAL)
            data["attacker"]["spread_unit"] = data["defender"]["spread_unit"] = unit
            data["spread_unit"] = unit
            data["regulation"] = {
                "code": reg_code,
                "name": cfg.get_regulation(reg_code).get("name", reg_code),
                "format_system": "champions" if champions else "mainline",
            }
            atk_usage, def_usage, atk_abilities, def_abilities = await editor_options(attacker_name, defender_name)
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
                "attacker_stage": attacker_stage,
                "defender_stage": defender_stage,
                "critical_hit": critical_hit,
                "helping_hand": helping_hand,
                "screen": screen,
                "use_smogon_spreads": False,
            }  # regulation and unit live in data["regulation"] / data["spread_caps"]: not tool params
            data["spread_caps"] = {"unit": unit, "per_stat": caps[0], "total": caps[1]}
            data["tera_allowed"] = not champions  # Champions has Mega Evolution, no Tera
            data["natures"] = NATURE_OPTIONS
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
                "attacker": _dedupe([data["attacker"]["ability"], *atk_abilities, *atk_usage["abilities"]], 8),
                "defender": _dedupe([data["defender"]["ability"], *def_abilities, *def_usage["abilities"]], 8),
            }
            if solve_survival:
                data["survival"] = await solve(data, champions, physical, run, hit["def"])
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
            "team. " + _RENDER_NOTE
        ),
    )
    async def render_team_card(
        paste: Annotated[Optional[str], Field(description="Showdown team paste; omit to show the current session team")] = None,
        notes: Annotated[str, Field(description="Your short notes on the team, shown on the card", max_length=2000)] = "",
        regulation: Annotated[Optional[str], Field(description="Regulation code or phrase (e.g. 'reg_f', 'Reg MC'); defaults to the session or the paste's inferred format")] = None,
    ) -> CallToolResult:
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
                "slots": [_slot_view(i, s.pokemon) for i, s in enumerate(team.slots)],
                "notes": notes,
            }
            return _result(team_markdown(data), data)
        except Exception as e:  # noqa: BLE001 - surface as a structured tool error
            return _error(api_error("team card", str(e)))

    @mcp.tool(
        title="Render Speed Tier Ladder",
        annotations=_RENDER_ANNOTATIONS,
        meta=tool_meta("speed-tiers"),
        description=(
            "Interactive speed ladder with Normal, Tailwind (ally Speed x2) and Trick "
            "Room (slowest first) views: base and effective Speed, Scarf / Booster / "
            "stage / Paralysis tags, relative bars, speed ties and who moves before "
            "`your_pokemon`. Same stat engine as compare_speed. " + _RENDER_NOTE
        ),
    )
    async def render_speed_tiers(
        entries: Annotated[list[SpeedEntry], Field(min_length=1, max_length=24, description="Pokemon to rank")],
        your_pokemon: Annotated[Optional[str], Field(description="Name of the entry to highlight as yours")] = None,
        reasoning: Annotated[str, Field(description="Your short speed-control reasoning, shown on the card", max_length=1000)] = "",
        default_view: Annotated[Literal["normal", "tailwind", "trick_room"], Field(description="View the card opens on")] = "normal",
    ) -> CallToolResult:
        try:
            entries = [SpeedEntry.model_validate(e) for e in entries]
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
                base = await pokeapi.get_base_stats(e.name)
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
