"""Speed tool handlers shared by canonical tools and their deprecated aliases."""

import logging
from typing import Any, Optional

from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.calc.speed import (
    META_SPEED_TIERS,
    SPEED_BENCHMARKS,
    get_competitive_speed_benchmarks,
)
from vgc_mcp_core.calc.stats import calculate_speed
from vgc_mcp_core.calc.stats_champions import calculate_speed_sp
from vgc_mcp_core.formats.showdown import format_showdown_species
from vgc_mcp_core.models.pokemon import Nature
from vgc_mcp_core.rules.format_detect import detect_champions_format
from vgc_mcp_core.tools.build_helpers import parse_ev_dict, parse_ev_string
from vgc_mcp_core.tools.response_contract import apply_contract, data_source_from_meta
from vgc_mcp_core.utils.errors import ErrorCodes, error_response

logger = logging.getLogger(__name__)


def speed_label(name: str, nature: Optional[str], invest: Optional[int], champions: bool) -> str:
    """spread_label-style line for a Speed-only investment: 'Jolly 0/0/0/0/0/252 Garchomp'."""
    species = format_showdown_species(name)
    if nature is None or invest is None:
        return species
    unit = " SP" if champions else ""
    return f"{str(nature).title()} 0/0/0/0/0/{invest}{unit} {species}"


async def outspeed_contract(result: dict[str, Any], smogon: Optional[SmogonStatsClient]) -> dict[str, Any]:
    """Response contract for `analyze_outspeed_probability`.

    The pre-contract string in ``data_source`` ('smogon', 'meta_tiers',
    'calculated', 'fallback') moves to ``speed_data_source``; ``data_source``
    becomes the chaos provenance when Smogon spreads were used.
    """
    if "error" in result:
        return result
    kind = result.pop("data_source", None)
    result["speed_data_source"] = kind
    meta_source = result.pop("meta_data_source", None)
    meta = None
    if kind == "smogon" and smogon is not None:
        try:
            usage = await smogon.get_pokemon_usage(result["target_pokemon"])
            meta = usage.get("_meta") if isinstance(usage, dict) else None
        except Exception:  # noqa: BLE001 - provenance is best effort
            meta = None
    champions = result.get("format_system") == "champions"
    invest = result.get("speed_sps" if champions else "speed_evs")
    if result.get("speed_stat") is not None:
        mine = f"{result['your_speed']} Spe {format_showdown_species(result['pokemon'])}"
    else:
        mine = speed_label(result["pokemon"], result.get("nature"), invest, champions)
    headline = (
        f"{format_showdown_species(result['pokemon'])} at {result['your_speed']} Speed outspeeds "
        f"{result['outspeed_percent']}% of {format_showdown_species(result['target_pokemon'])} "
        f"spreads (tie {result['tie_percent']}%)"
    )
    scarf = next((s for s in result.get("scenarios") or [] if s.get("target_item") == "Choice Scarf"), None)
    if scarf:
        headline += f"; {scarf['outspeed_percent']}% if it holds Choice Scarf"
    return apply_contract(
        result,
        headline=headline,
        spreads_used={"pokemon": mine},
        data_source=data_source_from_meta(meta) or meta_source,
    )


def speed_evs_contract(result: dict[str, Any], nature: str) -> dict[str, Any]:
    """Response contract for `find_speed_evs_to_outspeed`."""
    if "error" in result:
        return result
    champions = result.get("format_system") == "champions"
    unit = "SP" if champions else "EVs"
    name = result["pokemon"]
    species = format_showdown_species(name)
    if result.get("achievable"):
        invest = result["sps_needed" if champions else "evs_needed"]
        headline = (
            f"{species} needs {invest} Speed {unit} ({str(nature).title()}) to reach "
            f"{result['actual_speed']} Speed (target {result['target_speed']})"
        )
    else:
        invest = 32 if champions else 252
        best = result.get("max_speed_with_32_sps" if champions else "max_speed_with_252_evs")
        headline = (
            f"No, {species} can't reach {result['target_speed']} Speed with "
            f"{str(nature).title()}; max is {best}"
        )
    return apply_contract(
        result,
        headline=headline,
        spreads_used={"pokemon": speed_label(name, nature, invest, champions)},
    )


def speed_investment(value: int | str) -> int:
    """Speed EVs (or SPs) from an int or the Spe slot of an 'HP/Atk/Def/SpA/SpD/Spe' string."""
    if isinstance(value, int):
        return value
    speed = int(value) if value.strip().isdigit() else parse_ev_string(value)["speed"]
    if not 0 <= speed <= 252:
        raise ValueError(f"Speed investment must be 0-252, got {speed}")
    return speed


async def analyze_outspeed_probability(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    pokemon_name: str,
    target_pokemon: str,
    nature: str = "serious",
    speed_evs: int | str = 0,
    speed_stat: Optional[int] = None,
    item: Optional[str] = None,
    ability: Optional[str] = None,
    mega: Optional[bool] = None,
    tailwind: bool = False,
) -> dict[str, Any]:
    """Share of a target's common spreads that a given Speed outspeeds.

    Your Speed is effective Speed (Mega form, item, ability, Tailwind). When
    the target's meta holds a Choice Scarf, ``scenarios`` gives the shares
    with and without it.
    """
    from vgc_mcp_core.calc.effective_speed import effective_speed, mega_form
    from vgc_mcp_core.calc.mega_evolution import get_mega_ability
    try:
        speed_evs = speed_investment(speed_evs)
    except ValueError as ve:
        return error_response(ErrorCodes.INVALID_PARAMETER, f"speed_evs: {ve}")
    try:
        is_champions = detect_champions_format(pokemon_name)
        speed_calc = calculate_speed_sp if is_champions else calculate_speed
        if is_champions and speed_stat is None and speed_evs > 32:
            return error_response(ErrorCodes.INVALID_PARAMETER, "Speed Stat Points must be between 0 and 32")
        # Get base stats for your Pokemon (its Mega form when it Mega Evolves)
        form = mega_form(pokemon_name, item, mega)
        base_stats = await pokeapi.get_base_stats(form or pokemon_name)

        try:
            parsed_nature = Nature(nature.lower())
        except ValueError:
            return error_response(ErrorCodes.INVALID_NATURE, f'Invalid nature: {nature}')

        # Calculate your speed - use speed_stat directly if provided
        multipliers: list[str] = []
        if speed_stat is not None:
            your_speed = speed_stat
        else:
            mine = effective_speed(
                base_stats.speed, parsed_nature, speed_evs,
                format_system="champions" if is_champions else "mainline", item=item,
                ability=ability or (get_mega_ability(form) if form else None), tailwind=tailwind, form=form)
            your_speed, multipliers = mine.final, mine.multipliers

        # Normalize target name
        target_lower = target_pokemon.lower().replace(" ", "-")
        if target_lower.endswith("-mask"):
            target_lower = target_lower.replace("-mask", "")

        target_spreads = None
        target_base_speed = None
        target_stats = None
        data_source = "fallback"

        # Try Smogon data first (using get_speed_distribution)
        if smogon:
            try:
                target_base = await pokeapi.get_base_stats(target_pokemon)
                speed_dist = await smogon.get_speed_distribution(
                    target_pokemon,
                    target_base.speed
                )
                if speed_dist and speed_dist.get("distribution"):
                    target_spreads = speed_dist["distribution"]
                    target_base_speed = speed_dist["base_speed"]
                    target_stats = speed_dist.get("stats", {})
                    data_source = "smogon"
            except Exception:
                pass  # Fall through to fallbacks

        # Champions regs without their own chaos file: the labelled spreads
        # source (Limitless lists + nearest chaos reg's spreads).
        profile = await meta_speed_profile(smogon, target_pokemon, champions=is_champions) if smogon else None
        spreads_source_line = None
        if not target_spreads and profile and profile.get("spreads"):
            target_base = await pokeapi.get_base_stats(target_pokemon)
            dist: dict[int, float] = {}
            for spread in profile["spreads"]:
                alloc = spread.get("sps" if is_champions else "evs") or {}
                try:
                    spd = speed_calc(target_base.speed, 31, int(alloc.get("speed", 0)), 50,
                                     Nature(str(spread.get("nature", "serious")).lower()))
                except ValueError:
                    continue
                dist[spd] = dist.get(spd, 0) + float(spread.get("usage") or 1)
            if dist:
                target_spreads = [{"speed": k, "usage": round(v, 1)} for k, v in sorted(dist.items(), reverse=True)]
                target_base_speed = target_base.speed
                data_source = "meta_spreads"
                spreads_source_line = profile.get("spreads_source_line")

        # Fallback 1: META_SPEED_TIERS (calculated dynamically from spreads)
        if not target_spreads and not is_champions:
            from vgc_mcp_core.calc.speed import get_meta_speed_tier
            target_data = get_meta_speed_tier(target_pokemon)
            if target_data:
                # Calculate speeds dynamically from spreads if available
                common_speeds = target_data.get("common_speeds", [])
                if not common_speeds and "spreads" in target_data:
                    # Calculate from spreads (use module-level calculate_speed)
                    NATURE_MAP = {
                        "adamant": Nature.ADAMANT, "bashful": Nature.BASHFUL, "bold": Nature.BOLD,
                        "brave": Nature.BRAVE, "calm": Nature.CALM, "careful": Nature.CAREFUL,
                        "docile": Nature.DOCILE, "gentle": Nature.GENTLE, "hardy": Nature.HARDY,
                        "hasty": Nature.HASTY, "impish": Nature.IMPISH, "jolly": Nature.JOLLY,
                        "lax": Nature.LAX, "lonely": Nature.LONELY, "mild": Nature.MILD,
                        "modest": Nature.MODEST, "naive": Nature.NAIVE, "naughty": Nature.NAUGHTY,
                        "quiet": Nature.QUIET, "quirky": Nature.QUIRKY, "rash": Nature.RASH,
                        "relaxed": Nature.RELAXED, "sassy": Nature.SASSY, "serious": Nature.SERIOUS,
                        "timid": Nature.TIMID,
                    }
                    base = target_data["base"]
                    speed_set = set()
                    for spread in target_data["spreads"]:
                        nature_str = spread.get("nature", "Serious").lower()
                        # Distinct names: these must not clobber the caller's
                        # nature / speed_evs, which the response echoes back.
                        spread_evs = spread.get("evs", 0)
                        spread_nature = NATURE_MAP.get(nature_str, Nature.SERIOUS)
                        speed = calculate_speed(base, 31, spread_evs, 50, spread_nature)
                        if speed not in speed_set:
                            speed_set.add(speed)
                            common_speeds.append(speed)
                    common_speeds.sort(reverse=True)

                usage_per = 100 // len(common_speeds) if common_speeds else 100
                target_spreads = [
                    {"speed": s, "usage": usage_per}
                    for s in common_speeds
                ]
                target_base_speed = target_data["base"]
                data_source = "meta_tiers"

        # Fallback 2: Calculate standard spreads from base stats
        if not target_spreads:
            try:
                target_base = await pokeapi.get_base_stats(target_pokemon)
                max_investment = 32 if is_champions else 252
                target_spreads = [
                    {"speed": speed_calc(target_base.speed, 31, max_investment, 50, Nature.JOLLY), "usage": 35},
                    {"speed": speed_calc(target_base.speed, 31, max_investment, 50, Nature.SERIOUS), "usage": 25},
                    {"speed": speed_calc(target_base.speed, 31, 0, 50, Nature.SERIOUS), "usage": 20},
                    {"speed": speed_calc(target_base.speed, 31, 0, 50, Nature.BRAVE), "usage": 20},
                ]
                target_base_speed = target_base.speed
                data_source = "calculated"
            except Exception:
                return error_response(ErrorCodes.POKEMON_NOT_FOUND, f'Could not find data for {target_pokemon}')

        # Calculate outspeed percentage with interpolation for speeds between known tiers
        total_usage = sum(s["usage"] for s in target_spreads)
        sorted_by_speed = sorted(target_spreads, key=lambda s: s["speed"])
        speeds = [s["speed"] for s in sorted_by_speed]

        # Base calculation: speeds we definitively outspeed or tie
        outsped_usage = sum(
            s["usage"] for s in target_spreads
            if your_speed > s["speed"]
        )
        tied_usage = sum(
            s["usage"] for s in target_spreads
            if your_speed == s["speed"]
        )

        # Interpolation: if user speed is between two known tiers, estimate partial credit
        interpolation_bonus = 0.0
        if your_speed not in speeds and len(speeds) >= 2:
            lower_tier = None
            upper_tier = None
            for i, spd in enumerate(speeds):
                if spd > your_speed:
                    upper_tier = sorted_by_speed[i]
                    if i > 0:
                        lower_tier = sorted_by_speed[i - 1]
                    break

            if lower_tier and upper_tier:
                lower_speed = lower_tier["speed"]
                upper_speed = upper_tier["speed"]
                upper_usage = upper_tier["usage"]
                gap_progress = (your_speed - lower_speed) / (upper_speed - lower_speed)
                interpolation_bonus = upper_usage * gap_progress * 0.5

        outsped_usage += interpolation_bonus
        outspeed_percent = (outsped_usage / total_usage * 100) if total_usage > 0 else 0
        tie_percent = (tied_usage / total_usage * 100) if total_usage > 0 else 0
        outsped_by_percent = round(100 - outspeed_percent - tie_percent, 1)

        used_interpolation = interpolation_bonus > 0

        # Determine result description
        if outspeed_percent >= 100:
            result_text = f"{pokemon_name} outspeeds all common {target_pokemon} spreads"
        elif outspeed_percent > 50:
            result_text = f"{pokemon_name} outspeeds most common {target_pokemon} spreads"
        elif outspeed_percent > 0:
            result_text = f"{pokemon_name} outspeeds some common {target_pokemon} spreads"
        else:
            result_text = f"{pokemon_name} is outsped by all common {target_pokemon} spreads"

        # Build compact summary with full breakdown
        if speed_stat is not None:
            speed_source = f"At {your_speed} Speed:"
        else:
            unit = "SPs" if is_champions else "EVs"
            speed_source = f"At {your_speed} Speed ({nature}, {speed_evs} {unit}):"

        disclaimer = "(Estimated from Smogon usage data)"

        summary_lines = [
            speed_source,
            f"You outspeed: {round(outspeed_percent, 1)}% | Tie: {round(tie_percent, 1)}% | They outspeed you: {outsped_by_percent}%",
            disclaimer,
            "",
            "Speed Tier Breakdown:",
        ]
        # Sort spreads by speed for cleaner display
        sorted_spreads = sorted(target_spreads, key=lambda s: s["speed"])
        # Normalize percentages so they add up to 100%
        raw_total = sum(s["usage"] for s in sorted_spreads)
        for spread in sorted_spreads:
            speed = spread["speed"]
            raw_usage = spread["usage"]
            # Normalize to 100% of known spreads
            normalized_usage = (raw_usage / raw_total * 100) if raw_total > 0 else 0
            if your_speed > speed:
                result_label = "faster"
            elif your_speed == speed:
                result_label = "tie"
            else:
                result_label = "slower"
            summary_lines.append(f"{speed} Spe ({normalized_usage:.1f}%) - {result_label}")

        def shares(speed: int, spreads: list[dict[str, Any]]) -> dict[str, float]:
            total = sum(s["usage"] for s in spreads) or 1
            out = sum(s["usage"] for s in spreads if speed > s["speed"]) / total * 100
            tie = sum(s["usage"] for s in spreads if speed == s["speed"]) / total * 100
            return {"outspeed_percent": round(out, 1), "tie_percent": round(tie, 1),
                    "outsped_by_percent": round(100 - out - tie, 1)}

        scenarios: list[dict[str, Any]] = []
        share = _speed_item_share(profile.get("items") or {}, "Choice Scarf") if profile else None
        if share and profile:
            from vgc_mcp_core.calc.damage import poke_round
            scarfed = [{"speed": poke_round(s["speed"] * 1.5), "usage": s["usage"]} for s in target_spreads]
            target_label = format_showdown_species(target_pokemon)
            scenarios = [
                {"label": f"if {target_label} holds Choice Scarf ({share}% of {target_label} {profile['basis']})",
                 "target_item": "Choice Scarf", **shares(your_speed, scarfed)},
                {"label": f"if {target_label} has no speed item", "target_item": None,
                 **shares(your_speed, target_spreads)},
            ]
            summary_lines.append("")
            summary_lines.extend(f"{s['label']}: you outspeed {s['outspeed_percent']}%" for s in scenarios)

        analysis_str = f"{pokemon_name} at {your_speed} Speed: You outspeed {round(outspeed_percent, 1)}% | Tie {round(tie_percent, 1)}% | They outspeed you {outsped_by_percent}% {disclaimer}"

        return {
            "pokemon": pokemon_name,
            "your_speed": your_speed,
            "nature": nature if speed_stat is None else None,
            "speed_sps" if is_champions else "speed_evs": speed_evs if speed_stat is None else None,
            **({"format_system": "champions"} if is_champions else {}),
            "speed_stat": speed_stat,
            "item": item,
            "mega_form": form if speed_stat is None else None,
            "multipliers": multipliers,
            "target_pokemon": target_pokemon,
            "target_base_speed": target_base_speed,
            "target_spreads": target_spreads,
            "target_stats": target_stats,
            "outspeed_percent": round(outspeed_percent, 1),
            "tie_percent": round(tie_percent, 1),
            "outsped_by_percent": outsped_by_percent,
            "used_interpolation": used_interpolation,
            "result": result_text,
            "data_source": data_source,
            "scenarios": scenarios,
            "target_common_items": dict(list(((profile or {}).get("items") or {}).items())[:5]),
            **({"spreads_source_line": spreads_source_line} if spreads_source_line else {}),
            **({"meta_data_source": profile["data_source"], "source_line": profile["source_line"]}
               if profile and (scenarios or spreads_source_line) else {}),
            "summary_table": "\n".join(summary_lines),
            "analysis": analysis_str
        }

    except Exception as e:
        return error_response(ErrorCodes.INTERNAL_ERROR, str(e))


def benchmark_speed_tiers(min_base_speed: int, max_base_speed: int, investment: str) -> dict[str, Any]:
    """Fixed-benchmark speed tiers at one investment level, fastest first."""
    try:
        tiers = []

        for mon_name, data in SPEED_BENCHMARKS.items():
            base = data.get("base", 0)

            if not (min_base_speed <= base <= max_base_speed):
                continue

            if investment == "max":
                speed = data.get("max_positive", calculate_speed(base, 31, 252, 50, Nature.JOLLY))
                config = "+Speed nature, 252 EVs, 31 IV"
            elif investment == "neutral":
                speed = data.get("max_neutral", calculate_speed(base, 31, 252, 50, Nature.SERIOUS))
                config = "Neutral nature, 252 EVs, 31 IV"
            elif investment == "min":
                speed = data.get("min_negative", calculate_speed(base, 0, 0, 50, Nature.BRAVE))
                config = "-Speed nature, 0 EVs, 0 IV"
            else:
                speed = data.get("neutral_0ev", calculate_speed(base, 31, 0, 50, Nature.SERIOUS))
                config = "Neutral nature, 0 EVs, 31 IV"

            tiers.append({
                "pokemon": mon_name.replace("-", " ").title(),
                "base_speed": base,
                "final_speed": speed,
                "config": config
            })

        # Sort by final speed descending
        tiers.sort(key=lambda x: x["final_speed"], reverse=True)

        return {
            "investment": investment,
            "speed_tiers": tiers
        }

    except Exception as e:
        return error_response(ErrorCodes.INTERNAL_ERROR, str(e))


async def meta_speed_tiers(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    format_type: str = "general",
    tier: Optional[str] = None,
    use_competitive_data: bool = True,
    min_base_speed: int = 0,
    max_base_speed: int = 999,
) -> dict[str, Any]:
    """Current-meta speed tiers from Smogon spreads (theoretical fallback)."""
    result = []

    if use_competitive_data:
        # Fetch competitive speed benchmarks from Smogon
        try:
            competitive_benchmarks = await get_competitive_speed_benchmarks(
                smogon,
                top_n_pokemon=30,
                top_n_speeds=3
            )

            for mon_name, speeds in competitive_benchmarks.items():
                if not speeds:
                    continue

                # Get base speed for categorization
                base = SPEED_BENCHMARKS.get(mon_name, {}).get("base", 0)
                if base == 0:
                    # Try to fetch from PokeAPI if not in benchmarks
                    try:
                        base_stats = await pokeapi.get_base_stats(mon_name)
                        base = base_stats.speed
                    except Exception:
                        continue

                entry = {
                    "pokemon": mon_name,
                    "base_speed": base,
                    "competitive_speeds": speeds,  # List of dicts with speed, nature, evs, usage
                    "max_speed_positive": calculate_speed(base, 31, 252, 50, Nature.JOLLY),
                    "max_speed_neutral": calculate_speed(base, 31, 252, 50, Nature.HARDY),
                    "min_speed": calculate_speed(base, 0, 0, 50, Nature.BRAVE),
                }

                # Categorize
                if base >= 120:
                    entry["tier"] = "fast"
                elif base >= 80:
                    entry["tier"] = "medium"
                else:
                    entry["tier"] = "slow"

                # Filter by tier if specified
                if tier and entry["tier"] != tier.lower():
                    continue
                if not (min_base_speed <= base <= max_base_speed):
                    continue

                result.append(entry)

        except Exception:
            # Fallback to META_SPEED_TIERS if Smogon fetch fails
            use_competitive_data = False

    if not use_competitive_data:
        # Fallback to theoretical speeds from META_SPEED_TIERS
        from vgc_mcp_core.calc.speed import get_meta_speed_tier

        for mon in META_SPEED_TIERS.keys():
            data = get_meta_speed_tier(mon)
            if not data:
                continue
            base = data["base"]
            speeds = data.get("common_speeds", [])

            entry = {
                "pokemon": mon,
                "base_speed": base,
                "common_speeds": speeds,
                "max_speed_positive": calculate_speed(base, 31, 252, 50, Nature.JOLLY),
                "max_speed_neutral": calculate_speed(base, 31, 252, 50, Nature.HARDY),
                "min_speed": calculate_speed(base, 0, 0, 50, Nature.BRAVE),
            }

            # Categorize
            if base >= 120:
                entry["tier"] = "fast"
            elif base >= 80:
                entry["tier"] = "medium"
            else:
                entry["tier"] = "slow"

            # Filter by tier if specified
            if tier and entry["tier"] != tier.lower():
                continue
            if not (min_base_speed <= base <= max_base_speed):
                continue

            result.append(entry)

    # Sort by base speed
    result.sort(key=lambda x: -x["base_speed"])

    # Add tailwind/TR info if requested
    if format_type == "tailwind":
        for entry in result:
            entry["tailwind_max"] = entry["max_speed_positive"] * 2
    elif format_type == "trick_room":
        result.sort(key=lambda x: x["base_speed"])  # Reverse order

    return {
        "format": format_type,
        "tier_filter": tier,
        "pokemon_count": len(result),
        "speed_tiers": result
    }


async def speed_tiers(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    min_base_speed: int = 50,
    max_base_speed: int = 200,
    investment: str = "max",
    format_type: str = "general",
) -> dict[str, Any]:
    """`get_speed_tiers`: fixed benchmarks, or the live meta when investment='meta'."""
    if investment == "meta":
        result = await meta_speed_tiers(
            pokeapi, smogon, format_type=format_type,
            min_base_speed=min_base_speed, max_base_speed=max_base_speed,
        )
        return {"investment": "meta", **result}
    result = benchmark_speed_tiers(min_base_speed, max_base_speed, investment)
    if "speed_tiers" in result and format_type == "trick_room":
        result["speed_tiers"].sort(key=lambda x: x["final_speed"])
    elif "speed_tiers" in result and format_type == "tailwind":
        for entry in result["speed_tiers"]:
            entry["tailwind_speed"] = entry["final_speed"] * 2
    if format_type != "general":
        result["format"] = format_type
    return result


async def _speed_from_spread(pokeapi: PokeAPIClient, entry: dict[str, Any]) -> int:
    """Final Speed for a chart entry from 'nature' + 'evs' (dict, slash string or int)."""
    base = await pokeapi.get_base_stats(entry["name"])
    nature = Nature(str(entry.get("nature") or "serious").lower())
    evs = entry.get("evs") or {}
    if isinstance(evs, str):
        speed_evs = parse_ev_string(evs)["speed"]
    elif isinstance(evs, int):
        speed_evs = evs
    else:
        speed_evs = parse_ev_dict(evs).speed
    return calculate_speed(base.speed, 31, speed_evs, 50, nature)


async def visualize_speed_tiers(
    pokeapi: PokeAPIClient,
    *,
    pokemon_speeds: list[dict[str, Any]],
    include_tailwind: bool = False,
    include_trick_room: bool = False,
    compare_to_meta: bool = True,
) -> dict[str, Any]:
    """Text speed-tier chart; entries give 'speed' or 'nature' + 'evs'."""
    all_pokemon = []

    # Add user's Pokemon
    for p in pokemon_speeds:
        try:
            speed = p["speed"] if "speed" in p else await _speed_from_spread(pokeapi, p)
        except Exception as e:  # noqa: BLE001 - skip one bad entry, chart the rest
            logger.warning("Skipping %s in speed chart: %s", p.get("name"), e)
            continue
        all_pokemon.append({
            "name": p["name"],
            "speed": speed,
            "is_yours": True,
            "tailwind_speed": speed * 2 if include_tailwind else None
        })

    # Add meta Pokemon for reference
    if compare_to_meta:
        from vgc_mcp_core.calc.speed import get_meta_speed_tier
        for mon in META_SPEED_TIERS.keys():
            data = get_meta_speed_tier(mon)
            if data:
                common_speeds = data.get("common_speeds", [])
                for speed in common_speeds[:2]:  # Top 2 common speeds
                    all_pokemon.append({
                        "name": mon,
                        "speed": speed,
                        "is_yours": False,
                        "base_speed": data["base"],
                        "tailwind_speed": speed * 2 if include_tailwind else None
                    })

    # Sort by speed (descending for normal, ascending for TR)
    if include_trick_room:
        all_pokemon.sort(key=lambda x: x["speed"])
    else:
        all_pokemon.sort(key=lambda x: -x["speed"])

    # Build visualization
    lines = []
    mode = "Trick Room" if include_trick_room else "Normal"
    lines.append(f"=== SPEED TIERS ({mode}) ===")
    if include_tailwind:
        lines.append("(TW = speed under Tailwind, 2x)")
    lines.append("")

    current_tier = None
    for p in all_pokemon:
        speed = p["speed"]

        # Determine tier
        if speed >= 200:
            tier = "ULTRA FAST"
        elif speed >= 150:
            tier = "VERY FAST"
        elif speed >= 120:
            tier = "FAST"
        elif speed >= 90:
            tier = "MEDIUM"
        elif speed >= 60:
            tier = "SLOW"
        else:
            tier = "VERY SLOW"

        if tier != current_tier:
            lines.append(f"--- {tier} ---")
            current_tier = tier

        marker = ">>>" if p["is_yours"] else "   "
        tw_info = f" (TW: {p['tailwind_speed']})" if p.get("tailwind_speed") else ""
        lines.append(f"{marker} {speed:3d} | {p['name']}{tw_info}")

    # Summary
    your_pokemon = [p for p in all_pokemon if p["is_yours"]]
    if your_pokemon:
        lines.append("")
        lines.append("=== YOUR TEAM SUMMARY ===")
        fastest = max(your_pokemon, key=lambda x: x["speed"])
        slowest = min(your_pokemon, key=lambda x: x["speed"])
        lines.append(f"Fastest: {fastest['name']} ({fastest['speed']})")
        lines.append(f"Slowest: {slowest['name']} ({slowest['speed']})")

        # What you outspeed/underspeed
        outspeeds = []
        underspeeds = []
        for p in all_pokemon:
            if not p["is_yours"]:
                if fastest["speed"] > p["speed"]:
                    outspeeds.append(p["name"])
                elif slowest["speed"] < p["speed"]:
                    underspeeds.append(p["name"])

        if outspeeds:
            lines.append(f"Your fastest outspeeds: {', '.join(list(set(outspeeds))[:5])}")
        if underspeeds:
            lines.append(f"Faster than your slowest: {', '.join(list(set(underspeeds))[:5])}")

    result = {
        "visualization": "\n".join(lines),
        "your_pokemon": your_pokemon,
        "all_pokemon": all_pokemon,
        "mode": mode
    }

    return result


# ---------- Effective Speed: compare_speed and meta speed profiles ----------

# Held items that change Speed; a scenario is shown whenever the meta has them.
SPEED_SCENARIO_ITEMS = ("Choice Scarf",)
NO_ITEM = {"", "none", "no item", "nothing"}


async def meta_speed_profile(
    smogon: Any, pokemon_name: str, regulation: Optional[str] = None, *, champions: Optional[bool] = None,
) -> Optional[dict[str, Any]]:
    """Most common nature, Speed investment, item and ability for a species.

    Follows ``resolve_meta_source`` (exact Smogon file, else Limitless lists
    with spreads from ``fill_spreads_from_chaos``). Returns None when no
    source knows the species; never raises.
    """
    import inspect

    from vgc_mcp_core.api import limitless as lt
    from vgc_mcp_core.rules.regulation_loader import get_regulation_config
    from vgc_mcp_core.rules.regulation_router import resolve_regulation
    from vgc_mcp_core.tools.meta_handlers import fill_spreads_from_chaos, resolve_meta_source

    if smogon is None:
        return None
    try:
        code: Any = regulation or smogon.requested_regulation()
        if not isinstance(code, str):
            if inspect.iscoroutine(code):
                code.close()
            return None
        code = code if code in get_regulation_config().list_regulation_codes() else resolve_regulation(code)
        if not code:
            return None
        src = await resolve_meta_source(smogon, code)
        if src.kind == "limitless":
            summary = lt.species_summary(src.snapshot or {}, pokemon_name)
            if summary is None:
                return None
            filled = await fill_spreads_from_chaos(smogon, src, pokemon_name, {"top_spreads": []}, "top_spreads")
            items, natures, abilities = summary["items"], summary["natures"], summary["abilities"]
            spreads = filled["top_spreads"]
            spreads_line = filled.get("spreads_source_line")
            nature = next(iter(natures), None)
            basis = "lists"
        else:
            meta = (src.stats or {}).get("_meta") or {}
            usage = await smogon.get_pokemon_usage(pokemon_name, meta.get("format"), meta.get("rating"), meta.get("month"))
            if not isinstance(usage, dict) or not usage:
                return None
            items, abilities = dict(usage.get("items") or {}), dict(usage.get("abilities") or {})
            spreads = list(usage.get("spreads") or [])
            spreads_line = src.source_line
            nature = spreads[0].get("nature") if spreads else None
            basis = "usage"
        key = "sps" if champions else "evs"
        fitting = [s for s in spreads if isinstance(s.get(key), dict)] if champions is not None else spreads
        spread = next((s for s in fitting if str(s.get("nature", "")).lower() == str(nature or "").lower()),
                      fitting[0] if fitting else None)
        alloc = (spread or {}).get("sps") or (spread or {}).get("evs") or {}
        return {
            "pokemon": pokemon_name,
            "regulation": code,
            "nature": (nature or (spread or {}).get("nature")),
            "speed_investment": alloc.get("speed") if spread else None,
            "spread_nature": (spread or {}).get("nature"),
            "item": next((k for k in items if k.lower() not in NO_ITEM), None),
            "items": items,
            "ability": next(iter(abilities), None),
            "basis": basis,
            "data_source": src.data_source,
            "source_line": src.source_line,
            "spreads_source_line": spreads_line if spread else None,
            "spreads": fitting,
            "warnings": list(src.warnings),
        }
    except Exception:  # noqa: BLE001 - meta fill is best effort; callers fall back and say so
        logger.debug("meta_speed_profile failed for %s", pokemon_name, exc_info=True)
        return None


def _speed_item_share(items: dict[str, Any], item: str) -> Optional[float]:
    for name, pct in items.items():
        if name.lower().replace("-", " ") == item.lower():
            return float(pct)
    return None


async def compare_speed_handler(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    names: tuple[str, str],
    natures: tuple[Optional[str], Optional[str]],
    investments: tuple[Optional[int | str], Optional[int | str]],
    items: tuple[Optional[str], Optional[str]] = (None, None),
    abilities: tuple[Optional[str], Optional[str]] = (None, None),
    megas: tuple[Optional[bool], Optional[bool]] = (None, None),
    paralysis: tuple[bool, bool] = (False, False),
    stages: tuple[int, int] = (0, 0),
    tailwind_side: str = "none",
    trick_room: bool = False,
    weather: Optional[str] = None,
    terrain: Optional[str] = None,
) -> dict[str, Any]:
    """Who moves first, from effective Speed (Mega form, items, abilities, field).

    A side with no nature/investment/item given is filled from the meta and
    labelled; when that species' meta holds a Choice Scarf, ``scenarios``
    shows the result with and without it.
    """
    from vgc_mcp_core.calc.effective_speed import effective_speed, mega_form, move_order
    from vgc_mcp_core.calc.mega_evolution import get_mega_ability

    try:
        invest_in = [None if v is None else speed_investment(v) for v in investments]
    except ValueError as ve:
        return error_response(ErrorCodes.INVALID_PARAMETER, f"speed_evs: {ve}")
    try:
        parsed_natures = [Nature(n.lower()) if n else None for n in natures]
    except ValueError as e:
        return error_response(ErrorCodes.INVALID_NATURE, f"Invalid nature: {e}")
    if tailwind_side not in ("none", "pokemon1", "pokemon2", "both"):
        return error_response(ErrorCodes.INVALID_PARAMETER, "tailwind_side must be none, pokemon1, pokemon2 or both")
    try:
        champions = detect_champions_format(*names)
        cap = 32 if champions else 252
        if any(v is not None and v > cap for v in invest_in):
            return error_response(ErrorCodes.INVALID_PARAMETER, f"Speed investment must be 0-{cap}")
        sides: list[dict[str, Any]] = []
        assumptions: list[str] = []
        profiles: list[Optional[dict[str, Any]]] = []
        for i in range(2):
            name, nature, invest, item = names[i], parsed_natures[i], invest_in[i], items[i]
            needs = nature is None or invest is None or item is None
            profile = await meta_speed_profile(smogon, name, champions=champions) if needs else None
            profiles.append(profile)
            filled: list[str] = []
            if nature is None:
                meta_nature = (profile or {}).get("nature")
                try:
                    nature = Nature(str(meta_nature).lower()) if meta_nature else None
                except ValueError:
                    nature = None
                if nature is not None:
                    filled.append("nature")
                else:
                    nature = Nature.SERIOUS
                    assumptions.append(f"{format_showdown_species(name)}: no nature given or found in the meta; assumed Serious.")
            if invest is None:
                meta_invest = (profile or {}).get("speed_investment")
                if isinstance(meta_invest, int) and 0 <= meta_invest <= cap:
                    invest = meta_invest
                    filled.append("speed")
                else:
                    invest = 0
                    assumptions.append(f"{format_showdown_species(name)}: no Speed investment given or found; assumed 0.")
            if item is None and profile and profile.get("item"):
                item = profile["item"]
                filled.append("item")
            if item is not None and item.strip().lower() in NO_ITEM:
                item = None
            form = mega_form(name, item, megas[i])
            base_name = form or name
            base = await pokeapi.get_base_stats(base_name)
            ability = abilities[i] or (get_mega_ability(form) if form else None) or (
                (profile or {}).get("ability") if profile else None)
            battle: dict[str, Any] = dict(item=item, ability=ability, paralysis=paralysis[i], stage=stages[i],
                          tailwind=tailwind_side in ("both", f"pokemon{i + 1}"), weather=weather, terrain=terrain)
            res = effective_speed(base.speed, nature, invest, format_system="champions" if champions else "mainline",
                                  form=form, **battle)
            if filled and profile:
                assumptions.append(
                    f"{format_showdown_species(name)}: {', '.join(filled)} filled from the most common meta set. "
                    f"{profile['source_line']}" + (f" {profile['spreads_source_line']}" if profile.get("spreads_source_line") and "speed" in filled else ""))
            sides.append({"name": name, "nature": nature.value, "invest": invest, "item": item, "ability": ability,
                          "result": res, "battle": battle, "filled": filled, "profile": profile})

        def order_of(s1: int, s2: int) -> str:
            who = move_order(s1, s2, trick_room)
            return "tie" if who == "tie" else names[0 if who == "pokemon1" else 1]

        speed1, speed2 = sides[0]["result"].final, sides[1]["result"].final
        first = order_of(speed1, speed2)
        if speed1 > speed2:
            result_text, winner = f"{names[0]} outspeeds {names[1]}", names[0]
        elif speed2 > speed1:
            result_text, winner = f"{names[1]} outspeeds {names[0]}", names[1]
        else:
            result_text, winner = "Speed tie - 50/50 chance to move first", "tie"
        if trick_room:
            result_text += " (Trick Room: " + ("50/50 tie" if first == "tie" else f"{first} moves first") + ")"

        scenarios = []
        for i, side in enumerate(sides):
            profile = side["profile"]
            if items[i] is not None or not profile:
                continue
            for scen_item in SPEED_SCENARIO_ITEMS:
                share = _speed_item_share(profile.get("items") or {}, scen_item)
                if not share:
                    continue
                other = sides[1 - i]["result"].final
                for label, held in ((f"if {scen_item} ({share}% of {format_showdown_species(side['name'])} {profile['basis']})", scen_item),
                                    (f"if no speed item ({format_showdown_species(side['name'])})", None)):
                    alt = effective_speed(side["result"].base_speed, side["nature"], side["invest"],
                                          format_system="champions" if champions else "mainline",
                                          **{**side["battle"], "item": held})
                    s1, s2 = (alt.final, other) if i == 0 else (other, alt.final)
                    scenarios.append({"label": label, "pokemon": side["name"], "item": held,
                                      "pokemon1_speed": s1, "pokemon2_speed": s2, "moves_first": order_of(s1, s2)})

        invest_key = "sps" if champions else "evs"

        def side_out(side: dict[str, Any]) -> dict[str, Any]:
            res = side["result"]
            return {"name": side["name"], "base_speed": res.base_speed, "nature": side["nature"],
                    invest_key: side["invest"], "item": side["item"], "ability": side["ability"],
                    "mega_form": res.form, "stat": res.stat, "final_speed": res.final,
                    "multipliers": res.multipliers, "filled_from_meta": side["filled"]}

        n1, n2 = (format_showdown_species(n) for n in names)
        if first == "tie":
            headline = f"Speed tie: {n1} and {n2} both at {speed1} Speed"
        else:
            fast_name = n1 if first == names[0] else n2
            slow_name = n2 if first == names[0] else n1
            fs, ss = (speed1, speed2) if first == names[0] else (speed2, speed1)
            verb = "moves before" if trick_room else "outspeeds"
            headline = f"{fast_name} ({fs}) {verb} {slow_name} ({ss})" + (" under Trick Room" if trick_room else "")
        if scenarios:
            flips = {s["moves_first"] for s in scenarios}
            if len(flips) > 1:
                headline += "; depends on Choice Scarf"
        diff = abs(speed1 - speed2)
        table = [
            "| Pokemon | Speed | Modifiers |",
            "|---|---|---|",
            *(f"| {format_showdown_species(s['name'])} | {s['result'].final} | {', '.join(s['result'].multipliers) or 'none'} |" for s in sides),
        ]
        assumptions.append("Equal move priority assumed; Speed decides order only within the same priority bracket.")
        response: dict[str, Any] = {
            "pokemon1": side_out(sides[0]),
            "pokemon2": side_out(sides[1]),
            "difference": diff,
            "result": result_text,
            "winner": winner,
            "moves_first": first,
            "trick_room": trick_room,
            "tailwind_side": tailwind_side,
            "scenarios": scenarios,
            "assumptions": assumptions,
            "summary_table": "\n".join(table),
            "analysis": (f"Speed tie at {speed1}" if winner == "tie"
                         else f"{winner} outspeeds ({max(speed1, speed2)} vs {min(speed1, speed2)})"),
        }
        if champions:
            response["format_system"] = "champions"
            response["stat_units"] = "Stat Points (SPs)"
            response["note"] = "Champions Stat Points (0-32 per stat, 66 total); 32 SP gives the same stat as 252 EVs"
        source = next((p for p in profiles if p), None)
        if source:
            response["source_line"] = source["source_line"]
        return apply_contract(
            response,
            headline=headline,
            spreads_used={f"pokemon{i + 1}": speed_label(s["name"], s["nature"], s["invest"], champions)
                          + (f" @ {s['item']}" if s["item"] else "") for i, s in enumerate(sides)},
            data_source=(source or {}).get("data_source"),
        )
    except Exception as e:  # noqa: BLE001
        return error_response(ErrorCodes.INTERNAL_ERROR, str(e))
