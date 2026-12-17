"""MCP tools for Smogon usage data."""

from typing import Annotated, Any, Literal, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.data_source import mismatch_warning
from vgc_mcp_core.team.manager import TeamManager
from vgc_mcp_core.tools import meta_handlers as mh
from vgc_mcp_core.tools.preparation_handlers import reference_sets
from vgc_mcp_core.utils.errors import ErrorCodes, error_response


async def _source(smogon: SmogonStatsClient, rating: Optional[int]) -> mh.MetaSource:
    """Data priority for a tool call with no explicit Smogon format or month."""
    return await mh.resolve_meta_source(smogon, str(smogon.requested_regulation()), rating=rating)


def _not_in_lists(pokemon_name: str, src: mh.MetaSource) -> dict[str, Any]:
    return src.attach(error_response(
        ErrorCodes.POKEMON_NOT_FOUND,
        f"No tournament team lists in this sample include {pokemon_name}",
        suggestions=["Check spelling (e.g. 'Mega Tatsugiri', 'Hisuian Arcanine')", "This Pokemon may be unused right now"],
    ))


def register_usage_tools(mcp: FastMCP, smogon: SmogonStatsClient, team_manager: Optional[TeamManager] = None) -> None:
    """Register Smogon usage data tools with the MCP server."""

    @mcp.tool(
        title="Get Pokemon Usage Stats",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_usage_stats(
        pokemon_name: Annotated[
            str,
            Field(
                description="Name of the Pokemon (e.g. 'flutter-mane', 'incineroar')", min_length=1
            ),
        ],
        format_name: Annotated[
            Optional[str], Field(description="VGC format (auto-detects latest if not specified)")
        ] = None,
        rating: Annotated[
            Optional[Literal[0, 1500, 1630, 1760]],
            Field(
                description="Smogon weighting cutoff; omit for the competitive default (1630), use 0 for unweighted data, 1500 for average ladder, or 1760 for elite play"
            ),
        ] = None,
        month: Annotated[
            Optional[str],
            Field(
                pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                description="Smogon stats month in YYYY-MM format; omit for the latest available month",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Get usage statistics for a Pokemon in VGC.

        Returns usage percentage, common items, abilities, moves, spreads,
        and teammates. Uses the session regulation's Smogon file when it
        exists, else Limitless team lists (spreads from Pikalytics' same-reg
        ladder, then the nearest older reg's Smogon file; each spread has a
        `source`), else an older reg's Smogon file labelled
        regulation_mismatch. 'Floette' resolves to the form the lists hold
        (`resolved_from`). Always show `source_line`; for Pikalytics spreads
        say "According to Pikalytics", the format and capture date, and link
        `page_url`.
        """
        try:
            if format_name is None and month is None:
                src = await _source(smogon, rating)
                if src.kind == "limitless":
                    found = mh.limitless_species_usage(src, pokemon_name)
                    if found is None or "error" in found:
                        return found or _not_in_lists(pokemon_name, src)
                    lookup = mh.resolve_name(src, pokemon_name)["query"]
                    return await mh.fill_spreads_from_chaos(smogon, src, lookup, found, "spreads", rating=rating)
                stats_meta = src.meta
                usage = await smogon.get_pokemon_usage(
                    pokemon_name, stats_meta.get("format"), stats_meta.get("rating"), stats_meta.get("month")
                )
                if usage:
                    return src.attach(usage)
            else:
                usage = await smogon.get_pokemon_usage(
                    pokemon_name,
                    format_name,
                    rating,
                    month,
                )
                if usage:
                    return mh.label_smogon_result(usage)

            if not usage:
                return error_response(
                    ErrorCodes.INTERNAL_ERROR,
                    f"No usage data found for {pokemon_name}",
                    suggestions=[
                        "Check spelling (use hyphens: 'flutter-mane' not 'Flutter Mane')",
                        "Try a different format or rating",
                        "This Pokemon may not have enough usage data",
                    ],
                )

            return usage

        except Exception as e:
            return error_response(ErrorCodes.INTERNAL_ERROR, str(e))

    @mcp.tool(
        title="Get Common Competitive Sets",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_common_sets(
        pokemon_name: Annotated[str, Field(description="Name of the Pokemon", min_length=1)],
        format_name: Annotated[
            Optional[str], Field(description="VGC format (auto-detects latest if not specified)")
        ] = None,
        rating: Annotated[
            Optional[Literal[0, 1500, 1630, 1760]],
            Field(description="Smogon weighting cutoff; omit for 1630 competitive data"),
        ] = None,
        month: Annotated[
            Optional[str],
            Field(
                pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                description="Smogon stats month in YYYY-MM format; omit for latest",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Get the most common competitive sets for a Pokemon.

        Returns top items, abilities, moves, EV/SP spreads, and Tera types with
        usage rates. Same source priority as get_usage_stats (under Limitless,
        spreads come from Pikalytics' same-regulation ladder and/or an older
        regulation's Smogon file: show `spreads_source_line`).
        Always show `source_line`. For a Mega, `top_abilities` are the base
        form's pre-Mega abilities; `mega_ability` is the one calcs use (show
        `ability_note`).
        """
        try:
            src = None
            if format_name is None and month is None:
                src = await _source(smogon, rating)
                if src.kind == "limitless":
                    found = mh.limitless_common_sets(src, pokemon_name)
                    if found is None or "error" in found:
                        return found or _not_in_lists(pokemon_name, src)
                    lookup = mh.resolve_name(src, pokemon_name)["query"]
                    await mh.fill_spreads_from_chaos(smogon, src, lookup, found, "top_spreads", limit=5, rating=rating)
                    found["complete_sets"] = reference_sets(
                        team_manager, pokemon_name, [src.regulation]
                    ) if team_manager is not None else []
                    return mh.label_mega_abilities(found)
                format_name, rating, month = (src.meta.get(k) for k in ("format", "rating", "month"))
            sets = await smogon.get_common_sets(
                pokemon_name,
                format_name,
                rating,
                month=month,
            )

            if not sets:
                return error_response(
                    ErrorCodes.INTERNAL_ERROR, f"No set data found for {pokemon_name}"
                )

            sets["complete_sets"] = reference_sets(
                team_manager, pokemon_name, [sets.get("_meta", {}).get("format", "")]
            ) if team_manager is not None else []
            return mh.label_mega_abilities(src.attach(sets) if src else mh.label_smogon_result(sets))

        except Exception as e:
            return error_response(ErrorCodes.INTERNAL_ERROR, str(e))

    @mcp.tool(
        title="Suggest Teammates",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def suggest_teammates(
        pokemon_name: Annotated[
            str, Field(description="Pokemon to find teammates for", min_length=1)
        ],
        format_name: Annotated[
            Optional[str], Field(description="VGC format (auto-detects latest if not specified)")
        ] = None,
        rating: Annotated[
            Optional[Literal[0, 1500, 1630, 1760]],
            Field(description="Smogon weighting cutoff; omit for 1630 competitive data"),
        ] = None,
        limit: Annotated[int, Field(ge=1, description="Number of suggestions to return")] = 10,
        month: Annotated[
            Optional[str],
            Field(
                pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                description="Smogon stats month in YYYY-MM format; omit for latest",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Get suggested teammates based on Smogon usage data.

        Returns common teammates with usage correlation percentages.
        """
        try:
            src = None
            if format_name is None and month is None:
                src = await _source(smogon, rating)
                if src.kind == "limitless":
                    found = mh.limitless_teammates(src, pokemon_name, limit)
                    return found or _not_in_lists(pokemon_name, src)
                format_name, rating, month = (src.meta.get(k) for k in ("format", "rating", "month"))
            teammates = await smogon.suggest_teammates(
                pokemon_name,
                format_name,
                rating,
                limit,
                month,
            )

            if not teammates:
                return error_response(
                    ErrorCodes.INTERNAL_ERROR, f"No teammate data found for {pokemon_name}"
                )

            return src.attach(teammates) if src else mh.label_smogon_result(teammates)

        except Exception as e:
            return error_response(ErrorCodes.INTERNAL_ERROR, str(e))

    @mcp.tool(
        title="Get Current Format Info",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_current_format_info() -> dict[str, Any]:
        """Get information about the currently detected VGC format.

        Returns the current format name, month, actual and configured
        regulation, available formats, and any mismatch warnings. The
        configured regulation and the data's regulation may differ if Smogon
        doesn't have the latest regulation's stats yet.
        """
        try:
            src = await _source(smogon, None)
            if src.kind == "limitless":
                return src.attach({
                    "current_format": None,
                    "requested_regulation": src.regulation,
                    "configured_regulation": smogon.regulation_config.current_regulation_name,
                    "data_regulation": src.regulation,
                    "notice": "No Smogon stats for this regulation yet; usage comes from Limitless tournament team lists.",
                })
            stats = src.stats or {}

            actual_reg_letter = smogon.current_regulation_from_data
            configured_formats = smogon.ACTIVE_VGC_FORMATS
            data_format = stats.get("_meta", {}).get("format")

            result = {
                "current_format": smogon.current_format,
                "current_month": smogon.current_month,
                "current_rating": stats.get("_meta", {}).get("rating"),
                "source_url": stats.get("_meta", {}).get("source_url"),
                "data_regulation": f"Regulation {actual_reg_letter}"
                if actual_reg_letter
                else "Unknown",
                "configured_regulation": smogon.regulation_config.current_regulation_name,
                "available_formats": smogon.VGC_FORMATS[:5],
                "rating_cutoffs": smogon.RATING_CUTOFFS,
            }

            # Check for regulation mismatch
            if src.data_source.get("regulation_mismatch"):
                result["notice"] = mismatch_warning(src.regulation, src.data_source.get("regulation"))
            elif data_format not in configured_formats:
                result["notice"] = (
                    f"Configured formats {configured_formats} but using {data_format} "
                    "because the preferred Smogon dataset was unavailable."
                )
            else:
                # Include data freshness notice if available
                notice = smogon.check_data_freshness()
                if notice:
                    result["notice"] = notice

            return src.attach(result)

        except Exception as e:
            return error_response(ErrorCodes.INTERNAL_ERROR, str(e))

    @mcp.tool(
        title="Get Top Used Pokemon",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def get_top_pokemon(
        format_name: Annotated[
            Optional[str], Field(description="VGC format (auto-detects latest if not specified)")
        ] = None,
        rating: Annotated[
            Optional[Literal[0, 1500, 1630, 1760]],
            Field(description="Smogon weighting cutoff; omit for 1630 competitive data"),
        ] = None,
        limit: Annotated[int, Field(ge=1, description="Number of Pokemon to return")] = 20,
        month: Annotated[
            Optional[str],
            Field(
                pattern=r"^\d{4}-(0[1-9]|1[0-2])$",
                description="Smogon stats month in YYYY-MM format; omit for latest",
            ),
        ] = None,
    ) -> dict[str, Any]:
        """Get the top used Pokemon in the current VGC format.

        Returns a list of top Pokemon with usage percentages.
        """
        try:
            src = None
            if format_name is None and month is None:
                src = await _source(smogon, rating)
                if src.kind == "limitless":
                    return mh.limitless_top_pokemon(src, limit)
                stats = src.stats or {}
            else:
                stats = await smogon.get_usage_stats(format_name, rating, month)

            if "data" not in stats:
                return error_response(ErrorCodes.API_ERROR, "Could not fetch usage stats")

            # Sort by usage
            pokemon_list = []
            for name, data in stats["data"].items():
                usage = data.get("usage", 0) * 100
                if usage > 0:
                    pokemon_list.append({"name": name, "usage_percent": round(usage, 2)})

            pokemon_list.sort(key=lambda x: x["usage_percent"], reverse=True)

            result = {
                "format": stats.get("_meta", {}).get("format"),
                "month": stats.get("_meta", {}).get("month"),
                "rating": stats.get("_meta", {}).get("rating"),
                "source_url": stats.get("_meta", {}).get("source_url"),
                "top_pokemon": pokemon_list[:limit],
                "_meta": stats.get("_meta", {}),
            }
            return src.attach(result) if src else mh.label_smogon_result(result)

        except Exception as e:
            return error_response(ErrorCodes.INTERNAL_ERROR, str(e))

    @mcp.tool(
        title="Compare Usage Month over Month",
        annotations=ToolAnnotations(
            readOnlyHint=True,
            destructiveHint=False,
            idempotentHint=True,
            openWorldHint=True,
        ),
    )
    async def compare_pokemon_month_over_month(
        pokemon_name: Annotated[
            str, Field(description="Name of the Pokemon to analyze", min_length=1)
        ],
        format_name: Annotated[
            Optional[str], Field(description="VGC format (auto-detects latest if not specified)")
        ] = None,
        rating: Annotated[
            Optional[Literal[0, 1500, 1630, 1760]],
            Field(description="Smogon weighting cutoff; omit for 1630 competitive data"),
        ] = None,
    ) -> dict[str, Any]:
        """Compare a Pokemon's usage between the current and previous month.

        Returns comparison data with identified meta shifts: usage percentage
        changes, speed tier shifts, item preference changes, and move
        popularity changes.
        """
        try:
            src = None
            if format_name is None:
                src = await _source(smogon, rating)
                if src.kind == "limitless":
                    current = mh.limitless_species_usage(src, pokemon_name)
                    if current is None or "error" in current:
                        return current or _not_in_lists(pokemon_name, src)
                    return src.attach({
                        "pokemon": pokemon_name,
                        "current": current,
                        "previous": None,
                        "changes": [],
                        "notice": (
                            "This regulation has no Smogon monthly stats yet and Limitless has no "
                            "monthly history; showing current tournament usage only."
                        ),
                    })
                format_name = src.meta.get("format")
                rating = src.meta.get("rating")
            comparison = await smogon.compare_pokemon_usage(pokemon_name, format_name, rating)

            if not comparison:
                return error_response(
                    ErrorCodes.POKEMON_NOT_FOUND,
                    f"Could not find comparison data for {pokemon_name}",
                    suggestion="Pokemon may not have been used enough in both months",
                )

            if src:
                comparison["_meta"] = src.meta
                return src.attach(comparison)
            return comparison

        except Exception as e:
            return error_response(ErrorCodes.INTERNAL_ERROR, str(e))
