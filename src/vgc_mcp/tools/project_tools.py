"""Authenticated access to persistent private projects."""

import asyncio
import hashlib
import json
import os
import re
import secrets
import sqlite3
from pathlib import Path
from typing import Annotated, Any, Literal

from mcp.server.fastmcp import Context, FastMCP
from mcp.types import ToolAnnotations
from pydantic import Field

from vgc_mcp_core.models.preparation import BenchmarkSpec
from vgc_mcp_core.tools.project_handlers import project_request, snapshot
from vgc_mcp_core.utils.errors import ErrorCodes, error_response

_stdio = False


def enable_stdio_projects() -> None:
    """Trust the local OS account only when started via the stdio entry point."""
    global _stdio
    _stdio = True


def _identity(ctx: Context[Any, Any, Any]) -> tuple[Path, str]:
    request = ctx.request_context.request
    directory = os.getenv("VGC_PROJECT_DIR")
    if request is None and _stdio:
        return (Path(directory) if directory else Path.home() / ".vgc-mcp" / "projects"), "local"
    if request is not None and directory and Path(directory).is_absolute():
        headers = request.headers.getlist("x-vgc-project-key")
        if len(headers) == 1 and 32 <= len(headers[0]) <= 512:
            digest = hashlib.sha256(headers[0].encode()).hexdigest()
            try:
                keys = json.loads(os.environ.get("VGC_PROJECT_KEYS", "{}"))
                if isinstance(keys, dict):
                    matches = [user for user, expected in keys.items()
                               if isinstance(expected, str) and re.fullmatch("[a-f0-9]{64}", expected)
                               and secrets.compare_digest(expected, digest)]
                    if len(matches) == 1 and matches[0].strip():
                        return Path(directory), "remote:" + matches[0]
            except json.JSONDecodeError:
                pass
    raise PermissionError


async def _run(ctx: Context[Any, Any, Any], action: str, name: str | None, version: int | None,
               **values: Any) -> dict[str, Any]:
    try:
        directory, owner = _identity(ctx)
        data = snapshot(**values) if action == "save" else None
        return await asyncio.to_thread(project_request, directory, owner, action, name, version, data)
    except PermissionError:
        return error_response(ErrorCodes.INVALID_PARAMETER, "Use local stdio or a configured private project connection. Never paste keys in chat.")
    except (sqlite3.Error, OSError, json.JSONDecodeError):
        return error_response(ErrorCodes.API_ERROR, "Private project storage unavailable.")
    except ValueError as exc:
        return error_response(ErrorCodes.INVALID_PARAMETER, str(exc))


def register_project_tools(mcp: FastMCP) -> None:
    """Register private project snapshots."""

    @mcp.tool(title="Browse Team Projects", annotations=ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, idempotentHint=True, openWorldHint=False))
    async def read_team_project(
        ctx: Context[Any, Any, Any], action: Literal["list", "history", "load", "export"] = "list",
        name: str | None = None, version: Annotated[int, Field(ge=1)] | None = None,
    ) -> dict[str, Any]:
        """List private projects, inspect history, load a snapshot or export it as JSON.

        Supply name except for list. Defaults to the latest version. Pass team_paste,
        regulation and benchmarks_by_slot to prepare_team to recheck a saved build.
        """
        return await _run(ctx, action, name, version)

    @mcp.tool(title="Save Team Project", annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=False))
    async def save_team_project(
        ctx: Context[Any, Any, Any], name: str, team_paste: Annotated[str, Field(max_length=16000)],
        regulation: Annotated[str, Field(max_length=80)], expected_version: Annotated[int, Field(ge=0)] = 0,
        benchmarks_by_slot: dict[int, list[BenchmarkSpec]] | None = None,
        notes: Annotated[str, Field(max_length=4000)] = "",
    ) -> dict[str, Any]:
        """Explicitly save a complete private Showdown team snapshot with notes and goals.

        Use expected_version=0 to create or the current version to append.
        Include all desired notes and one-based slot benchmarks on each save.
        """
        return await _run(ctx, "save", name, expected_version, team_paste=team_paste,
                          regulation=regulation, benchmarks_by_slot=benchmarks_by_slot, notes=notes)

    @mcp.tool(title="Delete Team Project", annotations=ToolAnnotations(
        readOnlyHint=False, destructiveHint=True, idempotentHint=False, openWorldHint=False))
    async def delete_team_project(
        ctx: Context[Any, Any, Any], name: str, expected_version: Annotated[int, Field(ge=1)],
    ) -> dict[str, Any]:
        """Permanently delete a named project and all its versions only on explicit request."""
        return await _run(ctx, "delete", name, expected_version)
