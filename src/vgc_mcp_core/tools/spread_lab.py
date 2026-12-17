"""Shared opponent resolution for the spread comparison card."""
import asyncio
from dataclasses import replace
from typing import Any

from ..api.pokeapi import PokeAPIClient
from ..api.smogon import SmogonStatsClient
from ..calc.verified_spreads import recommend_verified_candidates, verify_benchmarks
from ..models.pokemon import Nature
from ..models.preparation import BenchmarkSpec
from .preparation_handlers import (
    entry_effects,
    resolve_benchmarks,
    resolve_regulation,
    single_build,
)


async def spread_lab(
    pokeapi: PokeAPIClient, smogon: SmogonStatsClient, pokemon_paste: str,
    benchmarks: list[BenchmarkSpec], compare_pastes: list[str], optimize: bool,
    regulation: str | None, natures: list[Nature] | None,
) -> dict[str, Any]:
    original = await single_build(pokemon_paste, pokeapi, regulation)
    targets = await resolve_benchmarks(benchmarks, original, pokeapi, smogon, regulation)
    builds = []
    for i, paste in enumerate([pokemon_paste, *compare_pastes]):
        build = await single_build(paste, pokeapi, regulation) if i else original
        if build.format_system != original.format_system:
            raise ValueError("Compare builds from the same format.")
        # Move data may depend on the user. Keep opponent builds fixed.
        checks = targets
        if build.name != original.name or build.ability != original.ability:
            checks = []
            for target in targets:
                if target.request.kind == "ko" and target.request.move:
                    move = await pokeapi.get_move(target.request.move, user_name=build.name)
                    target = replace(target, move=move)
                checks.append(entry_effects(target, build))
        builds.append({"purpose": f"Build {i + 1}" if i else "Original",
                       "name": build.name, "types": build.types, **verify_benchmarks(build, checks)})
    note = ""
    if optimize:
        result = await asyncio.to_thread(recommend_verified_candidates, original, targets, natures)
        builds.extend({"name": original.name, "types": original.types, **candidate} for candidate in result.get("candidates", []))
        note = result.get("reason") or result.get("search_scope", "")
    # Lock resolved single opponents to their exact paste on follow-up. Percentiles
    # refer to the species distribution, never a fabricated single set.
    follow_up = []
    for target, row in zip(targets, builds[0]["benchmarks"]):
        goal = target.request.model_dump(mode="json", exclude_none=True)
        if not target.speed_distribution:
            goal.pop("opponent_name", None)
            goal["opponent_paste"] = row["opponent_showdown_paste"]
        follow_up.append(goal)
    return {"headline": f"{len(builds)} builds against {len(targets)} benchmark rows",
            "follow_up": {"benchmarks": follow_up, "regulation": resolve_regulation(regulation)[0],
                          "optimize": optimize, "natures": [n.value for n in natures] if natures else None},
            "builds": builds, "note": note, "format": original.format_system,
            "goals": [{**target.request.model_dump(mode="json", exclude_none=True),
                       "opponent_types": target.opponent.types} for target in targets]}
