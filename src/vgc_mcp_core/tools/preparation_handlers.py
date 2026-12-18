"""Preparation workflows shared by MCP transports; no client-specific UI."""

import asyncio
from dataclasses import replace
from datetime import datetime, timezone
from typing import Any, Optional, cast

from ..api import limitless as lt
from ..api.pokeapi import PokeAPIClient
from ..api.smogon import SmogonStatsClient, SmogonStatsError
from ..calc.damage import calculate_damage
from ..calc.effective_speed import SpeedResult, build_speed, mega_form
from ..calc.mega_evolution import get_mega_ability
from ..calc.modifiers import DamageModifiers
from ..calc.outcomes import calculate_move_outcomes, result_from_outcomes
from ..calc.verified_spreads import recommend_verified_candidates, verify_benchmarks
from ..data_source import reg_label
from ..formats.showdown import (
    normalize_mega_paste,
    parse_showdown_team,
    parsed_to_pokemon_build,
    pokemon_build_to_showdown,
    resolve_paste_pokemon,
)
from ..models.pokemon import (
    EVSpread,
    FormatSystem,
    Nature,
    PokemonBuild,
    StatPointSpread,
    get_nature_modifier,
)
from ..models.preparation import BenchmarkSpec, ResolvedBenchmark, SourcedSet, validated_conditions
from ..models.team import Team, TeamSlot
from ..rules.regulation_loader import get_regulation_config
from ..rules.regulation_router import resolve_regulation as regulation_code
from ..rules.vgc_rules import validate_team_rules
from ..team.analysis import TeamAnalyzer
from ..team.manager import TeamManager
from ..utils.normalize import (
    normalize_ability,
    normalize_item,
    normalize_move,
    normalize_pokemon_name,
)
from . import spread_contract as sc
from .ability_helpers import intimidate_effect
from .build_helpers import build_pokemon
from .meta_handlers import (
    MetaSource,
    fill_spreads_from_chaos,
    resolve_meta_source,
    smogon_data_source,
)


def resolve_regulation(regulation: str | None) -> tuple[str, FormatSystem]:
    config = get_regulation_config()
    code = regulation_code(regulation, config) if regulation else config.current_regulation
    if not code:
        raise ValueError(f"Unknown regulation: {regulation}")
    return code, cast(FormatSystem, config.get_format_system(code))


_ZERO_ALLOCATION = {"hp": 0, "atk": 0, "def": 0, "spa": 0, "spd": 0, "spe": 0}


async def hydrate_paste(
    paste: str, pokeapi: PokeAPIClient, regulation: str | None, missing: Optional[list[int]] = None,
) -> list[PokemonBuild]:
    """Builds from a paste. In Champions a set with no SPs/EVs line gets 0 SPs
    (index appended to ``missing``) instead of failing the format check."""
    _, system = resolve_regulation(regulation)
    parsed = parse_showdown_team(paste)
    if not 1 <= len(parsed) <= 6:
        raise ValueError("Provide a Showdown paste with 1-6 Pokemon")
    builds = []
    for index, mon in enumerate(parsed):
        if system == "champions" and mon.sps is None and not any(mon.evs.values()):
            mon = replace(mon, sps=dict(_ZERO_ALLOCATION))
            if missing is not None:
                missing.append(index)
        Nature(mon.nature.lower())  # Reject misspelled natures rather than silently using Serious.
        if system == "champions" and (mon.tera_type or any(iv != 31 for iv in mon.ivs.values())):
            raise ValueError("Champions has no Terastallization or adjustable IVs; remove Tera Type and non-31 IV lines")
        if normalize_mega_paste(mon) is mon:
            stats, types = await asyncio.gather(
                pokeapi.get_base_stats(mon.species), pokeapi.get_pokemon_types(mon.species)
            )
        else:  # a Mega in either paste style: one internal set (PasteFormatError is a ValueError)
            mon, _, stats, types = await resolve_paste_pokemon(pokeapi, mon)
        build = parsed_to_pokemon_build(mon, stats, types, format_hint=system)
        if build.format_system != system:
            raise ValueError("Paste allocation system does not match the selected regulation")
        builds.append(build)
    return builds


async def preparation_dataset(smogon: SmogonStatsClient, formats: list[str]) -> dict[str, Any]:
    """Allow configured BO3/BO1 fallbacks without ever crossing regulations."""
    for fmt in formats:
        try:
            return await smogon.get_usage_stats(fmt)
        except SmogonStatsError:
            continue
    raise SmogonStatsError(f"No chaos dataset found for the selected regulation's formats: {formats}")


async def single_build(paste: str, pokeapi: PokeAPIClient, regulation: str | None) -> PokemonBuild:
    builds = await hydrate_paste(paste, pokeapi, regulation)
    if len(builds) != 1:
        raise ValueError("This parameter requires exactly one Pokemon")
    return builds[0]


async def common_build(
    name: str, pokeapi: PokeAPIClient, smogon: SmogonStatsClient,
    regulation: str | None, dataset: dict[str, Any] | None = None,
) -> tuple[PokemonBuild, dict[str, Any]]:
    code, system = resolve_regulation(regulation)
    config = get_regulation_config()
    formats = config.get_smogon_formats(code)
    if dataset is None:
        dataset = (await preparation_dataset(smogon, formats))["_meta"]
    if dataset["format"] not in formats:
        raise ValueError("Usage dataset does not match the selected regulation")
    usage = await smogon.get_pokemon_usage(name, dataset["format"], dataset["rating"], dataset["month"])
    if not usage or not usage["spreads"]:
        raise ValueError(f"No usable chaos spread found for {name}")
    if any(usage["_meta"][key] != dataset[key] for key in ("format", "rating", "month")):
        raise ValueError("Usage source changed during preparation; retry with one dataset")
    spread = next((s for s in usage["spreads"] if ("sps" if system == "champions" else "evs") in s), None)
    if spread is None:
        raise ValueError(f"No valid {system} spread for {name}")
    stats, types = await asyncio.gather(pokeapi.get_base_stats(name), pokeapi.get_pokemon_types(name))
    def top(field: str) -> str:
        return str(next(iter(usage.get(field, {})), ""))
    build = PokemonBuild(
        name=normalize_pokemon_name(name), base_stats=stats, types=types,
        nature=Nature(spread["nature"].lower()), format_system=system,
        evs=EVSpread(**spread.get("evs", {})),
        sps=StatPointSpread(**spread["sps"]) if system == "champions" else None,
        ability=normalize_ability(top("abilities")) or None,
        item=normalize_item(top("items")) or None,
        moves=[normalize_move(m) for m in list(usage.get("moves", {}))[:4]],
        tera_type=top("tera_types").capitalize() or None if system == "mainline" else None,
    )
    source = {**dataset, "kind": "usage_components", "usage_percent": usage["usage_percent"],
              "spread_usage_percent": spread.get("usage"),
              "methodology": "Most frequent nature/allocation plus independently ranked item, ability and moves. Not an observed complete set."}
    return build, source


def entry_effects(benchmark: ResolvedBenchmark, defender: PokemonBuild) -> ResolvedBenchmark:
    """Resolve entry once per defender, starting from the original conditions on every comparison."""
    spec = benchmark.request
    if spec.kind != "survive" or (not spec.pair_id and not spec.apply_intimidate):
        return benchmark
    source = dict(benchmark.source)
    source.pop("intimidate", None)
    modifiers = validated_conditions(spec.conditions)
    if spec.apply_intimidate is not False and not {"attack_stage", "special_attack_stage"}.intersection(spec.conditions):
        attacker = benchmark.opponent
        effect = intimidate_effect(defender_ability=defender.ability, attacker_ability=attacker.ability,
                                   attacker_name=attacker.name, attacker_item=attacker.item)
        if effect:
            modifiers = replace(modifiers, attack_stage=effect["atk"], special_attack_stage=effect["spa"])
            if effect["label"] == "White Herb (blocked)":
                effect = {**effect, "label": "White Herb restored Attack after Intimidate"}
            source["intimidate"] = effect
    return replace(benchmark, modifiers=modifiers, source=source)


def _validate_pairs(specs: list[BenchmarkSpec]) -> None:
    for pair_id in {s.pair_id for s in specs if s.pair_id}:
        pair = [s for s in specs if s.pair_id == pair_id]
        if len(pair) != 2:
            raise ValueError(f"Provide exactly two survival checks for pair {pair_id}")
        first, second = pair
        if (first.priority != second.priority or first.required_probability != second.required_probability
                or first.prior_damage != second.prior_damage):
            raise ValueError("Both hits need the same priority, probability and prior_damage")
        if any(first.conditions.get(k) != second.conditions.get(k) for k in ("weather", "terrain")):
            raise ValueError("Both hits need the same weather and terrain")


async def resolve_benchmarks(
    specs: list[BenchmarkSpec], pokemon: PokemonBuild, pokeapi: PokeAPIClient,
    smogon: SmogonStatsClient, regulation: str | None,
) -> list[ResolvedBenchmark]:
    if not 1 <= len(specs) <= 6:
        raise ValueError("Provide 1-6 benchmarks")
    _validate_pairs(specs)
    resolved = []
    dataset: dict[str, Any] | None = None
    snapshot = None
    if any(s.required_percentile is not None for s in specs):
        if pokemon.level != 50:
            raise ValueError("Weighted Speed goals require a level 50 build")
        code, _ = resolve_regulation(regulation)
        formats = get_regulation_config().get_smogon_formats(code)
        snapshot = await preparation_dataset(smogon, formats)
        dataset = snapshot["_meta"]
        if dataset["format"] not in formats:
            raise ValueError("Speed data does not match the selected regulation")
    for spec in specs:
        tiers: tuple[tuple[int, float], ...] = ()
        if spec.required_percentile is not None:
            assert snapshot is not None and spec.opponent_name
            name = normalize_pokemon_name(spec.opponent_name)
            stats, types = await asyncio.gather(pokeapi.get_base_stats(name), pokeapi.get_pokemon_types(name))
            dist = smogon.speed_distribution_from_stats(snapshot, name, stats.speed)
            if not dist:
                raise ValueError(f"No weighted Speed data for {name} in the selected regulation")
            tiers = tuple((t["speed"], t["usage"]) for t in dist["distribution"])
            opponent = build_pokemon(name, stats, types, champions=pokemon.format_system == "champions")
            source: dict[str, Any] = {**snapshot["_meta"], "kind": "speed_distribution"}
        elif spec.opponent_paste:
            opponent = await single_build(spec.opponent_paste, pokeapi, regulation)
            source = {"kind": "explicit_paste", "source_verified": False}
        else:
            opponent, source = await common_build(spec.opponent_name or "", pokeapi, smogon, regulation, dataset)
            dataset = source
        attacker = opponent if spec.kind == "survive" else pokemon
        move = await pokeapi.get_move(spec.move, user_name=attacker.name) if spec.move else None
        if move is not None and not move.is_damaging:
            raise ValueError(f"{move.name} is not a damaging move")
        modifiers = validated_conditions(spec.conditions)
        if pokemon.format_system == "champions" and (modifiers.tera_active or modifiers.defender_tera_active):
            raise ValueError("Champions does not support Terastallization")
        target = ResolvedBenchmark(spec, opponent, move, modifiers, source, tiers)
        resolved.append(entry_effects(target, pokemon))
    return resolved


async def benchmark_handler(
    paste: str, benchmarks: list[BenchmarkSpec], pokeapi: PokeAPIClient,
    smogon: SmogonStatsClient, regulation: str | None, *, recommend: bool = False,
    natures: list[Nature] | None = None,
) -> dict[str, Any]:
    pokemon = await single_build(paste, pokeapi, regulation)
    resolved = await resolve_benchmarks(benchmarks, pokemon, pokeapi, smogon, regulation)
    opponents = {(f"opponent_{i}" if len(resolved) > 1 else "opponent"):
                 (f"{r.opponent.name} weighted Speed distribution" if r.speed_distribution else sc.spread_label(r.opponent))
                 for i, r in enumerate(resolved, 1)}
    spreads = {"pokemon": sc.spread_label(pokemon), **opponents}
    source = sc.data_source_from_meta(sc.first_meta(
        r.source for r in resolved if r.source.get("kind") in ("usage_components", "speed_distribution")))
    if recommend:
        result = await asyncio.to_thread(recommend_verified_candidates, pokemon, resolved, natures)
        candidates = result.get("candidates") or []
        if candidates:
            best = candidates[0]
            headline = (f"{len(candidates)} verified {sc.species(pokemon.name)} spread(s); "
                        f"{best['purpose'].replace('_', ' ')} uses {best['investment']} {best['units']}s")
            if result["preferred_indices"]:
                headline += f", {best['preferred_passed']}/{len(result['preferred_indices'])} optional goals met"
        else:
            headline = f"No verified {sc.species(pokemon.name)} spread found in the searched natures and allocations"
        return sc.apply_contract(result, headline=headline, spreads_used=spreads, data_source=source,
                                 showdown_paste=candidates[0]["showdown_paste"] if candidates else result.get("current_showdown_paste"))
    result = verify_benchmarks(pokemon, resolved)
    rows = result["benchmarks"]
    passed = sum(1 for row in rows if row["passed"])
    return sc.apply_contract(result, headline=f"{sc.subject(pokemon)} passes {passed}/{len(rows)} benchmarks",
                             spreads_used=spreads, data_source=source)


async def outcomes_handler(
    attacker_paste: str, defender_paste: str, move_name: str, pokeapi: PokeAPIClient,
    regulation: str | None, conditions: dict[str, Any] | None,
    include_accuracy: bool, random_hits: bool,
) -> dict[str, Any]:
    attacker, defender = await asyncio.gather(
        single_build(attacker_paste, pokeapi, regulation), single_build(defender_paste, pokeapi, regulation)
    )
    move = await pokeapi.get_move(move_name, user_name=attacker.name)
    if not move.is_damaging:
        raise ValueError("Select a damaging move")
    modifiers = validated_conditions(conditions or {})
    if attacker.format_system == "champions" and (modifiers.tera_active or modifiers.defender_tera_active):
        raise ValueError("Champions does not support Terastallization")
    outcomes = await asyncio.to_thread(calculate_move_outcomes, attacker, defender, move,
                                     modifiers,
                                     include_accuracy=include_accuracy, random_hits=random_hits)
    result = result_from_outcomes(outcomes)
    payload = {"attacker_showdown_paste": pokemon_build_to_showdown(attacker),
               "defender_showdown_paste": pokemon_build_to_showdown(defender),
               "move": move.name, "damage": result.damage_range,
               "ohko_percent": result.ohko_percent, "survival_percent": result.survival_percent,
               "ko_percent_by_uses": [float(p * 100) for p in outcomes.ko_chances],
               "details": result.details}
    headline = (f"{sc.species(attacker.name)}'s {sc.words(move.name)} vs {sc.species(defender.name)}: "
                f"{result.ohko_percent:.1f}% to KO in one use, {result.survival_percent:.1f}% survival")
    return sc.apply_contract(payload, headline=headline, spreads_used={
        "attacker": sc.spread_label(attacker), "defender": sc.spread_label(defender)})


def reference_sets(manager: TeamManager, name: str, formats: list[str]) -> list[dict[str, Any]]:
    from ..state.session_registry import session_rescued

    if session_rescued():
        return []  # optional context: a rescued call has no stored sets, lookups still answer
    config = get_regulation_config()
    return [{"showdown_paste": pokemon_build_to_showdown(item.pokemon),
             **item.model_dump(exclude={"pokemon"})}
            for item in manager.sourced_sets
            if normalize_pokemon_name(item.pokemon.name) == normalize_pokemon_name(name)
            and any(fmt in config.get_smogon_formats(item.regulation) for fmt in formats)]


async def import_reference_handler(
    paste: str, source_name: str, source_url: str | None, regulation: str | None,
    pokeapi: PokeAPIClient, manager: TeamManager,
) -> dict[str, Any]:
    code, _ = resolve_regulation(regulation)
    builds = await hydrate_paste(paste, pokeapi, code)
    if any(not p.ability or len(p.moves) != 4 for p in builds):
        raise ValueError("A complete reference set requires an ability and four moves; no held item is allowed")
    sourced = [SourcedSet(pokemon=p, regulation=code, source_name=source_name, source_url=source_url) for p in builds]
    count = manager.add_sourced_sets(sourced)
    return {"imported": len(sourced), "session_reference_count": count,
            "source_verified": False, "source_kind": "user_imported_complete",
            "showdown_paste": "\n\n".join(pokemon_build_to_showdown(p) for p in builds),
            "notice": "Source attribution is supplied by the user, not independently authenticated. Stored for this MCP session."}


_STATS = ("attack", "defense", "special_attack", "special_defense", "speed")
_SPEED_ITEMS = ("Choice Scarf",)


def default_allocation(nature: Nature, base: Any) -> dict[str, int]:
    """Neutral legal SP spread when no source has one: max the nature's
    boosted stat, then Speed (attackers) or the other defence (bulky natures)."""
    boosted = next((st for st in _STATS if get_nature_modifier(nature, st) > 1), None)
    offense = "attack" if base.attack >= base.special_attack else "special_attack"
    if boosted in (None, "attack", "special_attack", "speed"):
        main = boosted if boosted in ("attack", "special_attack") else offense
        return {"hp": 2, main: 32, "speed": 32}
    other = "special_defense" if boosted == "defense" else "defense"
    return {"hp": 32, str(boosted): 32, other: 2}


def _allocation_label(alloc: dict[str, Any]) -> str:
    return "/".join(str(alloc.get(k, 0)) for k in ("hp", *_STATS))


def _share(items: dict[str, Any], item: str) -> Optional[float]:
    target = normalize_item(item)
    return next((float(v) for k, v in items.items() if normalize_item(str(k)) == target), None)


async def species_spreads(
    name: str, src: MetaSource, smogon: SmogonStatsClient, system: FormatSystem,
) -> tuple[list[dict[str, Any]], Optional[str]]:
    """Spreads for a species from the labelled spreads source, and its source line."""
    key = "sps" if system == "champions" else "evs"
    if src.kind == "limitless":
        for query in dict.fromkeys([name, name.split("-")[0]]):
            filled = await fill_spreads_from_chaos(smogon, src, query, {"spreads": []}, "spreads")
            spreads = [sp for sp in filled["spreads"] if isinstance(sp.get(key), dict)]
            if spreads:
                return spreads, filled.get("spreads_source_line")
        return [], None
    meta = (src.stats or {}).get("_meta") or {}
    usage = await smogon.get_pokemon_usage(name, meta.get("format"), meta.get("rating"), meta.get("month"))
    if not usage and "-mega" in name:  # chaos files list a team-sheet Mega under its base species
        usage = await smogon.get_pokemon_usage(
            name.split("-mega")[0], meta.get("format"), meta.get("rating"), meta.get("month"))
    spreads = [sp for sp in (usage or {}).get("spreads") or [] if isinstance(sp.get(key), dict)]
    return spreads, src.source_line if spreads else None


def _pick_spread(spreads: list[dict[str, Any]], nature: Optional[str]) -> Optional[dict[str, Any]]:
    same = [sp for sp in spreads if str(sp.get("nature", "")).lower() == str(nature or "").lower()]
    return (same or spreads)[0] if (same or spreads) else None


def _limitless_id(snapshot: dict[str, Any], name: str) -> str:
    """Server species id for a Limitless query ("Mega Floette" -> its Mega id)."""
    is_mega = lt._query_keys(name)[1]
    for team in snapshot.get("lists") or []:
        for m in team["mons"]:
            if lt.mon_matches(m, name, include_megas=is_mega):
                return str(m["mega_id"] if is_mega and m["mega_id"] else m["species"])
    return normalize_pokemon_name(name)


async def limitless_build(
    name: str, src: MetaSource, smogon: SmogonStatsClient, pokeapi: PokeAPIClient, system: FormatSystem,
) -> tuple[PokemonBuild, dict[str, Any]]:
    """Opponent from Limitless lists (most common nature/item/ability/moves)
    with its allocation from the labelled spreads source."""
    summary = lt.species_summary(src.snapshot or {}, name)
    if summary is None:
        raise ValueError(f"{name} does not appear in the {src.regulation} Limitless team lists")
    species = _limitless_id(src.snapshot or {}, name)
    nature_name = next(iter(summary["natures"]), None)
    spreads, spreads_line = await species_spreads(species, src, smogon, system)
    spread = _pick_spread(spreads, nature_name)
    nature = Nature(str(nature_name or (spread or {}).get("nature") or "serious").lower())
    stats, types = await asyncio.gather(pokeapi.get_base_stats(species), pokeapi.get_pokemon_types(species))
    key = "sps" if system == "champions" else "evs"
    alloc = dict(spread[key]) if spread else default_allocation(nature, stats)
    ability = (get_mega_ability(species) if mega_form(species) else None) or next(iter(summary["abilities"]), None)
    build = PokemonBuild(
        name=species, base_stats=stats, types=types, nature=nature, format_system=system,
        evs=EVSpread(**alloc) if system == "mainline" else EVSpread(),
        sps=StatPointSpread(**alloc) if system == "champions" else None,
        ability=normalize_ability(ability) if ability else None,
        item=normalize_item(next(iter(summary["items"]), "")) or None,
        moves=[normalize_move(m) for m in list(summary["moves"])[:4]],
    )
    source = {
        "kind": "limitless_marginals", "regulation": src.regulation, "query": name,
        "usage_percent": summary["usage_percent"], "sample": summary["sample"],
        "items": summary["items"], "spread_usage_percent": (spread or {}).get("usage"),
        "allocation_source": spreads_line or f"No spread found; assumed default {_allocation_label(alloc)}.",
        "data_source": src.data_source, "source_line": src.source_line,
        "methodology": ("Most common nature, item and ability plus the four most common moves from Limitless "
                        "team lists, each ranked independently: not an observed complete set. Allocation from "
                        "the labelled spreads source."),
    }
    return build, source


async def battle_form(build: PokemonBuild, pokeapi: PokeAPIClient) -> PokemonBuild:
    """The build as it battles: a base species holding its Mega Stone becomes
    the Mega form (stats, types, ability); the paste keeps the base species."""
    form = mega_form(build.name, build.item)
    if not form or "-mega" in normalize_pokemon_name(build.name):
        return build
    try:
        stats, types = await asyncio.gather(pokeapi.get_base_stats(form), pokeapi.get_pokemon_types(form))
    except Exception:  # noqa: BLE001 - keep the base form; prepare_team says so in assumptions
        return build
    ability = get_mega_ability(form)
    return build.model_copy(update={"base_stats": stats, "types": types,
                                    "ability": normalize_ability(ability) if ability else build.ability})


async def prepare_team_handler(
    team_paste: str | None, regulation: str | None, opponent_names: list[str] | None,
    meta_limit: int, benchmarks_by_slot: dict[int, list[BenchmarkSpec]] | None,
    pokeapi: PokeAPIClient, smogon: SmogonStatsClient, manager: TeamManager,
) -> dict[str, Any]:
    code, system = resolve_regulation(regulation)
    missing: list[int] = []
    if team_paste:
        builds = await hydrate_paste(team_paste, pokeapi, code, missing)
    else:
        current = manager.get_current_team()
        if current is None:
            raise ValueError("Provide a team_paste or load a team first")
        builds = list(current.pokemon)
    if any(p.format_system != system for p in builds):
        raise ValueError("Team format differs from selected regulation")
    if any(slot < 1 or slot > len(builds) for slot in (benchmarks_by_slot or {})):
        raise ValueError("Benchmark slots are one-based and must exist in the team")
    formats = get_regulation_config().get_smogon_formats(code)
    notes: list[str] = []
    try:
        stats: Optional[dict[str, Any]] = await preparation_dataset(smogon, formats)
    except SmogonStatsError:
        stats = None
    if stats is not None:
        dataset = stats["_meta"]
        src = MetaSource("smogon", code, smogon_data_source(dataset, code), stats=stats)
        names = opponent_names or sorted(stats["data"], key=lambda name: -stats["data"][name].get("usage", 0))[:meta_limit]
    else:
        # No chaos file for this regulation (Reg M-D today): Limitless lists, else
        # an older regulation's chaos file, labelled as such.
        src = await resolve_meta_source(smogon, code)
        notes.extend(w for w in src.warnings if w)
        if src.kind == "limitless":
            names = opponent_names or [row["species"] for row in lt.usage_rows(src.snapshot or {})[:meta_limit]]
        else:
            data = (src.stats or {}).get("data") or {}
            names = opponent_names or sorted(data, key=lambda name: -data[name].get("usage", 0))[:meta_limit]
        dataset = (src.stats or {}).get("_meta") or {}
    if not 1 <= len(names) <= 12:
        raise ValueError("Choose 1-12 opponent names")
    if src.kind == "limitless":
        opponents = [await limitless_build(name, src, smogon, pokeapi, system) for name in names]
    else:
        used = src.data_source.get("regulation") or code
        opponents = [await common_build(name, pokeapi, smogon, used, dataset) for name in names]
        if used != code:
            for _, source in opponents:
                source.update(requested_regulation=code, regulation_mismatch=True)
    filled_assumptions = []
    for index in missing:
        pokemon = builds[index]
        spreads, line = await species_spreads(pokemon.name, src, smogon, system)
        spread = _pick_spread(spreads, pokemon.nature.value)
        alloc = dict(spread["sps"]) if spread else default_allocation(pokemon.nature, pokemon.base_stats)
        builds[index] = pokemon.model_copy(update={"sps": StatPointSpread(**alloc)})
        how = (f"from the most common {sc.species(pokemon.name)} spread"
               + (f" (a {spread['nature']} spread)" if spread and str(spread["nature"]).lower() != pokemon.nature.value else "")
               + f". {line}") if spread else ("as a neutral default (no spread in the source): the nature's boosted "
                                            "stat plus Speed, or HP plus both defences for bulky natures.")
        filled_assumptions.append(f"{sc.species(pokemon.name)}: no SPs in the paste; filled {_allocation_label(alloc)} SP {how}")
    team = Team(slots=[TeamSlot(pokemon=p, slot_index=i) for i, p in enumerate(builds)])
    battlers = [await battle_form(p, pokeapi) for p in builds]
    my_speed = [await build_speed(b, pokeapi) for b in battlers]
    opp_speed = [await build_speed(o, pokeapi) for o, _ in opponents]
    move_cache: dict[tuple[str, str], Any] = {}
    async def moves_for(pokemon: PokemonBuild) -> list[Any]:
        moves = []
        for name in pokemon.moves:
            key = pokemon.name, name
            if key not in move_cache:
                move_cache[key] = await pokeapi.get_move(name, user_name=pokemon.name)
            if move_cache[key].is_damaging:
                moves.append(move_cache[key])
        return moves

    def field_for(attacker: PokemonBuild, defender: PokemonBuild) -> tuple[DamageModifiers, Optional[str]]:
        effect = intimidate_effect(defender_ability=defender.ability, attacker_ability=attacker.ability,
                                   attacker_item=attacker.item)
        if not effect:
            return DamageModifiers(multiple_targets=True), None
        return DamageModifiers(multiple_targets=True, attack_stage=effect["atk"],
                               special_attack_stage=effect["spa"]), effect["label"]

    async def speed_note(opponent: PokemonBuild, source: dict[str, Any], mine: SpeedResult) -> Optional[str]:
        """Say how a common Choice Scarf changes the order, whichever item the opponent got."""
        for item in _SPEED_ITEMS:
            share = _share(source.get("items") or {}, item)
            if not share:
                continue
            held = normalize_item(opponent.item or "") == normalize_item(item)
            alt = await build_speed(opponent, pokeapi, item=None if held else item)
            word = "without" if held else "with"
            order = "faster" if mine.final > alt.final else "slower" if mine.final < alt.final else "tied"
            return (f"{share}% of {sc.species(opponent.name)} sets hold {item}; {word} it, "
                    f"{sc.species(opponent.name)} is at {alt.final} Speed and you are {order}.")
        return None

    rows: list[dict[str, Any]] = []
    for pokemon, battler, mine in zip(builds, battlers, my_speed):
        moves = await moves_for(battler)
        for (opponent, source), theirs in zip(opponents, opp_speed):
            opposing_moves = await moves_for(opponent)
            out_field, out_intim = field_for(battler, opponent)
            in_field, in_intim = field_for(opponent, battler)
            outgoing = [(move, calculate_damage(battler, opponent, move, out_field)) for move in moves]
            incoming = [(move, calculate_damage(opponent, battler, move, in_field)) for move in opposing_moves]
            def best(calcs: list[Any]) -> dict[str, Any] | None:
                if not calcs:
                    return None
                move, damage = max(calcs, key=lambda pair: (pair[1].ohko_percent, pair[1].max_damage))
                return {"move": move.name, "damage": damage.damage_range, "ohko_percent": damage.ohko_percent}
            result = "faster" if mine.final > theirs.final else "slower" if mine.final < theirs.final else "tie"
            speed = {"pokemon": mine.final, "opponent": theirs.final, "result": result,
                     "pokemon_multipliers": mine.multipliers, "opponent_multipliers": theirs.multipliers,
                     "pokemon_form": mine.form, "opponent_form": theirs.form, "opponent_item": opponent.item}
            note = await speed_note(opponent, source, mine)
            if note:
                speed["item_note"] = note
            row = {"pokemon": pokemon.name, "opponent": opponent.name, "outgoing": best(outgoing),
                   "incoming": best(incoming), "faster": mine.final > theirs.final, "speed": speed,
                   "pokemon_showdown_paste": pokemon_build_to_showdown(pokemon),
                   "opponent_showdown_paste": pokemon_build_to_showdown(opponent), "source": source}
            if out_intim or in_intim:
                row["intimidate"] = {"on_your_attacks": out_intim, "on_their_attacks": in_intim}
            rows.append(row)
    adjustments = []
    for slot, specs in (benchmarks_by_slot or {}).items():
        pokemon = builds[slot - 1]
        resolved = await resolve_benchmarks(specs, pokemon, pokeapi, smogon, code)
        recommendation = await asyncio.to_thread(recommend_verified_candidates, pokemon, resolved)
        adjustments.append({"slot": slot, "pokemon": pokemon.name, **recommendation})
    legality = validate_team_rules(team, code)
    for pokemon in builds:
        if pokemon.level != 50:
            legality["violations"].append(f"{pokemon.name}: calculations use level {pokemon.level}, regulation uses 50")
        if len(pokemon.moves) != 4:
            legality["warnings"].append(f"{pokemon.name}: fewer than four moves supplied")
    legality["valid"] = not legality["violations"]
    legality["message"] = "Configured species, team and allocation checks passed" if legality["valid"] else "Team has rule violations"
    legality["scope"] = "Configured species, restricted limit, item/species clauses and validated allocation caps. Move learnsets and event-specific availability require separate validation."
    paste = "\n\n".join(pokemon_build_to_showdown(p) for p in builds)
    if src.kind == "limitless":
        ds = src.data_source
        spreads_lines = list(dict.fromkeys(s["allocation_source"] for _, s in opponents))
        date_range = ds.get("date_range") or {}
        source = {
            "kind": "limitless", "month": f"{date_range.get('start')} to {date_range.get('end')}",
            "format": f"Limitless {reg_label(code)} team lists",
            "rating": "n/a", "source_url": (ds.get("event_urls") or [ds.get("api")])[0],
            "age_months": 0, "stale": bool(ds.get("stale")), "data_source": ds,
            "source_line": src.source_line, "spreads_source_lines": spreads_lines,
        }
        source_lines = [src.source_line, *spreads_lines]
        opponent_note = ("Limitless opponents use the most common nature, item and ability plus the four most common "
                         "moves from tournament team lists, each ranked independently: not observed complete sets. "
                         "Their allocations come from the spreads source named in each opponent's source.")
    else:
        now = datetime.now(timezone.utc)
        month = datetime.strptime(dataset["month"], "%Y-%m")
        age_months = (now.year - month.year) * 12 + now.month - month.month
        source = {**dataset, "age_months": age_months, "stale": age_months > 2}
        if src.data_source.get("regulation_mismatch"):
            source.update(regulation_mismatch=True, requested_regulation=code)
        source_lines = [f"Source: {dataset['month']} / {dataset['format']} / rating {dataset['rating']}",
                        f"Chaos data: {dataset['source_url']}"]
        opponent_note = "Chaos opponents combine independent usage components, not observed complete sets."
    report: dict[str, Any] = {
        "regulation": code, "format_system": system, "showdown_paste": paste,
        "source": source, "data_source": src.data_source, "source_line": src.source_line,
        "legality": legality, "team_summary": TeamAnalyzer().get_summary(team),
        "speed_tiers": sorted(({"pokemon": p.name, "speed": r.final, "stat": r.stat, "mega_form": r.form,
                                "multipliers": r.multipliers} for p, r in zip(builds, my_speed)),
                              key=lambda row: -cast(int, row["speed"])),
        "matchups": rows, "verified_adjustments": adjustments,
        "complete_reference_sets": [r for p, _ in opponents for r in reference_sets(manager, p.name, formats)],
        "warnings": notes,
        "assumptions": [
            *filled_assumptions,
            "Doubles with two targets present for spread moves, full HP, neutral field, conditional on landing the default number of hits.",
            "A Pokemon holding its Mega Stone is calculated as its Mega form (stats, types, ability, Speed) from turn one.",
            "Speed tiers and faster flags use effective Speed: Mega form, Choice Scarf/Iron Ball and Speed abilities that need no field. Tailwind, Trick Room, paralysis, weather and terrain are not applied, and a Speed tie is not 'faster'. Move priority is not compared.",
            "When an opponent's sets commonly hold Choice Scarf, the matchup's speed item_note gives the order with and without it.",
            "Intimidate is applied once to physical attacks into a Pokemon with Intimidate (Defiant, Competitive, Clear Body and the other blockers follow the shared rules); other entry effects are not.",
            opponent_note,
            "Matchups compare individual attacks; they are not battle-win probabilities.",
            "Supply benchmarks_by_slot to obtain verified minimum-investment, offense and bulk alternatives.",
        ],
    }
    lines = [f"# Team preparation: {code}", "", "```", paste, "```", "",
             "Copy this and paste it directly into Pokemon Showdown's teambuilder.", "",
             *source_lines, *notes, "", legality["message"], "",
             "| Pokemon | Opponent | Best damage dealt | Strongest incoming attack | Speed |",
             "|---|---|---|---|---|"]
    for row in rows:
        def label(value: Any) -> str:
            return f"{value['move']}: {value['damage']} ({value['ohko_percent']:.2f}% OHKO)" if value else "No damaging moves"
        spd: Any = row["speed"]
        lines.append(f"| {row['pokemon']} | {row['opponent']} | {label(row['outgoing'])} | {label(row['incoming'])} | "
                     f"{spd['pokemon']} vs {spd['opponent']} ({spd['result']}) |")
    item_notes = list(dict.fromkeys(row["speed"]["item_note"] for row in rows if row["speed"].get("item_note")))
    if item_notes:
        lines.extend(["", "## Speed items to watch", "", *item_notes])
    lines.extend(["", "## Exact opponent spreads", ""])
    for opponent, _ in opponents:
        lines.extend(["```", pokemon_build_to_showdown(opponent), "```", ""])
    for adjustment in adjustments:
        lines.extend([f"## Verified alternatives: {adjustment['pokemon']}", ""])
        for candidate in adjustment.get("candidates", []):
            lines.extend([candidate["purpose"], "```", candidate["showdown_paste"], "```", ""])
    lines.extend(["## Assumptions and validation scope", "", legality["scope"], *report["assumptions"],
                  *legality["violations"], *legality["warnings"]])
    report["report_markdown"] = "\n".join(lines)
    return report
