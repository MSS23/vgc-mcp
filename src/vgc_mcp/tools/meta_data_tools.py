"""MCP tools for live meta data: snapshot, top tournament teams, meta spread.

Usage comes from Smogon chaos when the regulation's own file exists, else
Limitless tournament team lists (https://docs.limitlesstcg.com/developer).
Handlers live in vgc_mcp_core.tools.meta_handlers / meta_spread_handlers.
"""

from typing import Annotated, Any, Optional

from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.tools import meta_handlers, meta_spread_handlers
from vgc_mcp_core.utils.errors import api_error

_READ_ONLY = ToolAnnotations(
    readOnlyHint=True,
    destructiveHint=False,
    idempotentHint=True,
    openWorldHint=True,
)

Regulation = Annotated[
    Optional[str],
    Field(description="Regulation, e.g. 'Reg M-D' or 'reg_md_champs'; omit for the session's"),
]
Days = Annotated[int, Field(ge=1, le=30, description="Look back this many days of tournaments (max 30)")]


def register_meta_data_tools(mcp: FastMCP, smogon: SmogonStatsClient, pokeapi: PokeAPIClient) -> None:
    """Register the live meta data tools."""

    @mcp.tool(title="Get Meta Snapshot", annotations=_READ_ONLY)
    async def get_meta_snapshot(
        regulation: Regulation = None,
        days: Days = 7,
        top: Annotated[int, Field(ge=1, le=50, description="Number of Pokemon to list")] = 12,
    ) -> dict[str, Any]:
        """Current meta for a regulation: usage %, top-cut %, top items,
        abilities and moves, and standout tournament teams.

        Uses the regulation's Smogon file if it exists, else recent Limitless
        tournaments. Always show `source_line` and any `warnings`.
        """
        try:
            return await meta_handlers.get_meta_snapshot(smogon, regulation, days, top)
        except Exception as e:  # noqa: BLE001
            return api_error(str(e))

    @mcp.tool(title="Get Top Tournament Teams", annotations=_READ_ONLY)
    async def get_top_teams(
        pokemon: Annotated[str, Field(description="Pokemon, e.g. 'Mega Tatsugiri' or 'Hisuian Arcanine'", min_length=1)],
        regulation: Regulation = None,
        limit: Annotated[int, Field(ge=1, le=30, description="Number of teams to return")] = 12,
        days: Days = 7,
    ) -> dict[str, Any]:
        """Recent tournament teams using a Pokemon, best placing first, each
        with player, event, record and a Showdown paste (Level 50, no
        EVs/SPs, no Tera). Also returns teammate, item, ability and move rates.

        Mega-aware: 'Mega Tatsugiri' matches any Tatsugiri holding its stone.
        Data: Limitless team lists. Show `source_line`.
        """
        try:
            return await meta_handlers.get_top_teams(smogon, pokemon, regulation, limit, days)
        except Exception as e:  # noqa: BLE001
            return api_error(str(e))

    @mcp.tool(title="Optimise Spread vs Meta", annotations=_READ_ONLY)
    async def optimise_spread_vs_meta(
        pokemon: Annotated[str, Field(description="Your Pokemon", min_length=1)],
        nature: Annotated[Optional[str], Field(description="Nature; omit to compare useful natures for coverage and point cost")] = None,
        item: Annotated[Optional[str], Field(description="Held item; omit for its most common")] = None,
        ability: Annotated[Optional[str], Field(description="Ability; omit for its most common")] = None,
        top_n: Annotated[int, Field(ge=1, le=6, description="How many top meta threats to check")] = 6,
        survive: Annotated[bool, Field(description="Try to survive each threat's strongest move")] = True,
        outspeed: Annotated[bool, Field(description="Try to outspeed each threat")] = True,
        regulation: Regulation = None,
    ) -> dict[str, Any]:
        """Pokemon Champions only: a Stat Point spread (32/stat, 66 total)
        that survives and/or outspeeds the top tournament threats.

        Threat sets come from Limitless team lists, which have no Stat Points,
        so every opponent spread is ASSUMED (32 SP attack stat, 32 SP Speed);
        say so. Show the `showdown_paste`, each threat's verdict, `uncovered`
        and `source_line`.
        """
        try:
            return await meta_spread_handlers.optimise_spread_vs_meta(
                pokeapi, smogon, pokemon, nature, item, ability, top_n, survive, outspeed, regulation
            )
        except Exception as e:  # noqa: BLE001
            return api_error(str(e))
