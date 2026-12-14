"""Effective in-battle Speed: one rule set for every speed comparison.

``effective_speed`` is pure: it takes a base Speed and the battle state and
returns the raw stat, the final Speed and the multipliers it applied.
``mega_form`` names the Mega form a Pokemon battles as (held Mega Stone,
``mega=True`` or a Mega name); callers fetch that form's base Speed, because
from Gen 7 on a Pokemon uses its Mega Speed on the turn it Mega Evolves.
``build_speed`` does that lookup for a ``PokemonBuild``.

Order follows Showdown: stat stages, then the chained Speed modifiers
(Choice Scarf, Tailwind, weather/terrain abilities, Unburden, Quick Feet,
Iron Ball) with 4096-based rounding, then paralysis (halved, floored).
Trick Room is not a multiplier: ``move_order`` reverses the order instead.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal, Optional

from ..models.pokemon import Nature
from .damage import poke_round
from .mega_evolution import (
    MEGA_STONE_SPECIES,
    _norm_item,
    get_mega_ability,
    is_mega_form,
    is_mega_stone,
)
from .stats import calculate_speed
from .stats_champions import calculate_speed_sp

if TYPE_CHECKING:
    from ..models.pokemon import PokemonBuild

STAGE_MULTIPLIERS = {-6: 2 / 8, -5: 2 / 7, -4: 2 / 6, -3: 2 / 5, -2: 2 / 4, -1: 2 / 3,
                     0: 1.0, 1: 3 / 2, 2: 4 / 2, 3: 5 / 2, 4: 6 / 2, 5: 7 / 2, 6: 8 / 2}

# Ability -> the weather (or terrain) that doubles its holder's Speed.
_WEATHER_ABILITIES = {"swift-swim": "rain", "chlorophyll": "sun", "sand-rush": "sand", "slush-rush": "snow"}
SPEED_ITEMS = {"choice-scarf": 1.5, "iron-ball": 0.5}


def _norm(text: Optional[str]) -> str:
    return (text or "").strip().lower().replace(" ", "-").replace("_", "-")


def _weather(value: Optional[str]) -> str:
    w = _norm(value)
    for key, words in (("rain", ("rain",)), ("sun", ("sun",)), ("sand", ("sand",)), ("snow", ("snow", "hail"))):
        if any(word in w for word in words):
            return key
    return ""


@dataclass
class SpeedResult:
    """Raw Speed stat, final in-battle Speed and what changed it."""

    stat: int
    final: int
    base_speed: int
    multipliers: list[str] = field(default_factory=list)
    form: Optional[str] = None  # Mega form used, if any

    def as_dict(self) -> dict[str, Any]:
        return {"base_speed": self.base_speed, "stat": self.stat, "final": self.final,
                "multipliers": list(self.multipliers), "form": self.form}


def effective_speed(
    base_speed: int,
    nature: Nature | str,
    investment: int,
    *,
    format_system: str = "mainline",
    item: Optional[str] = None,
    ability: Optional[str] = None,
    tailwind: bool = False,
    paralysis: bool = False,
    stage: int = 0,
    weather: Optional[str] = None,
    terrain: Optional[str] = None,
    unburden_active: bool = False,
    iv: int = 31,
    level: int = 50,
    form: Optional[str] = None,
) -> SpeedResult:
    """Final Speed for one Pokemon. ``investment`` is SPs in Champions, else EVs.

    ``base_speed`` must already be the Mega form's when the Pokemon Mega
    Evolves (see ``mega_form``); pass the Mega's ability as ``ability``.
    """
    nat = nature if isinstance(nature, Nature) else Nature(str(nature).lower())
    if format_system == "champions":
        stat = calculate_speed_sp(base_speed, 31, investment, level, nat)
    else:
        stat = calculate_speed(base_speed, iv, investment, level, nat)
    notes: list[str] = []
    speed = stat
    stage = max(-6, min(6, stage))
    if stage:
        speed = int(speed * STAGE_MULTIPLIERS[stage])
        notes.append(f"{stage:+d} Speed stage")

    held, abil = _norm(item), _norm(ability)
    umbrella = held == "utility-umbrella"
    w = _weather(weather)
    mods: list[tuple[float, str]] = []
    if held in SPEED_ITEMS:
        mods.append((SPEED_ITEMS[held], f"{held.replace('-', ' ').title()} x{SPEED_ITEMS[held]:g}"))
    if tailwind:
        mods.append((2.0, "Tailwind x2"))
    needed = _WEATHER_ABILITIES.get(abil)
    if needed and w == needed and not (umbrella and needed in ("rain", "sun")):
        mods.append((2.0, f"{ability} in {w} x2"))
    if abil == "surge-surfer" and "electric" in _norm(terrain):
        mods.append((2.0, "Surge Surfer in Electric Terrain x2"))
    if abil == "unburden" and unburden_active:
        mods.append((2.0, "Unburden x2"))
    if abil == "quick-feet" and paralysis:
        mods.append((1.5, "Quick Feet x1.5"))
    if mods:
        chain = 4096
        for value, label in mods:
            chain = (chain * round(value * 4096) + 2048) >> 12
            notes.append(label)
        speed = poke_round(speed * chain / 4096)
    if paralysis and abil != "quick-feet":
        # Showdown data/conditions.ts `par` (Gen 7+): after finalModify, Math.floor(spe * 50 / 100).
        speed = speed * 50 // 100
        notes.append("Paralysis x0.5")
    return SpeedResult(stat=stat, final=speed, base_speed=base_speed, multipliers=notes, form=form)


def mega_form(name: str, item: Optional[str] = None, mega: Optional[bool] = None) -> Optional[str]:
    """PokeAPI id of the Mega form this Pokemon battles as, else None.

    A Mega name ("Mega Metagross", "metagross-mega") is already the form.
    Otherwise a held Mega Stone for this species (or ``mega=True``) means it
    Mega Evolves; ``mega=False`` turns that off.
    """
    from ..utils.normalize import reorder_mega_prefix

    n = reorder_mega_prefix(_norm(name))
    if is_mega_form(n) or "-mega" in n:
        return n if mega is not False else None
    if mega is False:
        return None
    root = n.split("-")[0]
    if item and is_mega_stone(item):
        stone = _norm_item(item)
        suffix = stone[-2:] if stone[-2:] in ("-x", "-y", "-z") else ""
        stem = stone[: -len(suffix)] if suffix else stone
        if MEGA_STONE_SPECIES.get(stem, root) == root:
            return f"{root}-mega{suffix}"
        return None
    return f"{root}-mega" if mega else None


def move_order(speed1: int, speed2: int, trick_room: bool = False) -> Literal["pokemon1", "pokemon2", "tie"]:
    """Who moves first at equal priority. Trick Room: the slower one."""
    if speed1 == speed2:
        return "tie"
    first_is_faster = speed1 > speed2
    return "pokemon1" if first_is_faster != trick_room else "pokemon2"


def speed_investment_of(build: "PokemonBuild") -> int:
    if build.format_system == "champions":
        return build.sps.speed if build.sps else 0
    return build.evs.speed


async def build_speed(build: "PokemonBuild", pokeapi: Any = None, **battle: Any) -> SpeedResult:
    """``effective_speed`` for a build, using its Mega form when it Mega Evolves.

    ``pokeapi`` fetches the Mega form's base Speed when the build is the base
    species holding its stone; without it (or on a lookup miss) the build's
    own base Speed is used and no form is reported.
    """
    form = mega_form(build.name, build.item, battle.pop("mega", None))
    base = build.base_stats.speed
    ability = battle.pop("ability", None) or build.ability
    if form and not is_mega_form(build.name) and "-mega" not in _norm(build.name):
        try:
            base = (await pokeapi.get_base_stats(form)).speed if pokeapi is not None else base
        except Exception:  # noqa: BLE001 - keep the base form's Speed, unlabelled
            form = None
        if pokeapi is None:
            form = None
    if form:
        ability = get_mega_ability(form) or ability
    return effective_speed(
        base, build.nature, speed_investment_of(build), format_system=build.format_system,
        item=battle.pop("item", build.item), ability=ability, iv=build.ivs.speed, level=build.level,
        form=form, **battle,
    )
