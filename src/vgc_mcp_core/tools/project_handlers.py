"""Private, immutable snapshots of a player's Showdown team and preparation goals."""

import json
import os
import re
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..formats.showdown import ShowdownParseError, parse_showdown_team
from ..models.preparation import BenchmarkSpec


def snapshot(team_paste: str, regulation: str, benchmarks_by_slot: dict[int, list[BenchmarkSpec]] | None,
             notes: str) -> dict[str, Any]:
    paste = team_paste.strip().replace("\r\n", "\n")
    blocks = re.split(r"\n\s*\n", paste)
    if not paste or not regulation.strip() or len(blocks) > 6:
        raise ValueError("Supply a regulation and a Showdown paste with one to six Pokemon.")
    try:
        team = parse_showdown_team(paste)
    except ShowdownParseError as exc:
        raise ValueError("Could not parse this Showdown team.") from exc
    if len(team) != len(blocks):
        raise ValueError("Check each Showdown block before saving slot-specific goals.")
    slots = benchmarks_by_slot or {}
    if not team or any(not 1 <= slot <= len(team) or not 1 <= len(goals) <= 6 for slot, goals in slots.items()):
        raise ValueError("Use one to six benchmarks per occupied team slot, starting at 1.")
    return {
        "team_paste": paste, "regulation": regulation.strip(), "notes": notes,
        "benchmarks_by_slot": {str(slot): [goal.model_dump(mode="json", exclude_none=True) for goal in goals]
                               for slot, goals in slots.items()},
    }


def project_request(directory: Path, owner: str, action: str, name: str | None = None,
                    version: int | None = None, data: dict[str, Any] | None = None) -> dict[str, Any]:
    """Serialize edits with a write lock and require the last observed version."""
    name = (name or "").strip()
    if action != "list" and (not name or len(name) > 80 or not name.isprintable()):
        raise ValueError("Choose a project name of 1 to 80 printable characters.")
    key = (owner, name)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    database = directory / "teams.sqlite3"
    if os.name == "posix":
        # A pre-existing directory can have a permissive umask. Create privately
        # before SQLite writes any snapshots and tighten earlier installations.
        fd = os.open(database, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
        try:
            os.fchmod(fd, 0o600)
        finally:
            os.close(fd)
    with closing(sqlite3.connect(database)) as db, db:
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA secure_delete = ON")
        db.execute("""CREATE TABLE IF NOT EXISTS snapshots (
            owner TEXT, name TEXT, version INTEGER, saved_at TEXT, payload TEXT,
            PRIMARY KEY(owner, name, version))""")
        db.execute("BEGIN IMMEDIATE" if action in ("save", "delete") else "BEGIN")
        if action == "list":
            rows = db.execute("""SELECT name, MAX(version) AS version, MAX(saved_at) AS saved_at
                                 FROM snapshots WHERE owner=? GROUP BY name ORDER BY saved_at DESC""", (owner,))
            return {"projects": [dict(row) for row in rows]}
        latest = db.execute("SELECT MAX(version) FROM snapshots WHERE owner=? AND name=?", key).fetchone()[0] or 0
        if not latest and action != "save":
            raise ValueError("Project not found. List projects to check the name.")
        if action in ("save", "delete") and version != latest:
            raise ValueError("Project version changed. Load the latest version before editing.")
        if action == "delete":
            db.execute("DELETE FROM snapshots WHERE owner=? AND name=?", key)
            return {"name": name, "deleted_versions": latest}
        if action == "save":
            payload = json.dumps(data, ensure_ascii=False, allow_nan=False)
            if len(payload.encode()) > 65536:
                raise ValueError("Reduce the snapshot to 64 KiB or less.")
            total = db.execute("SELECT COUNT(*) FROM snapshots WHERE owner=?", (owner,)).fetchone()[0]
            if total >= 500 or latest >= 100:
                raise ValueError("Snapshot limit reached. Export and remove an unused project or start a new named project.")
            now = datetime.now(timezone.utc).isoformat()
            db.execute("INSERT INTO snapshots VALUES (?, ?, ?, ?, ?)", (*key, latest + 1, now, payload))
            return {"name": name, "version": latest + 1, "saved_at": now}
        if action == "history":
            rows = db.execute("""SELECT version, saved_at FROM snapshots WHERE owner=? AND name=?
                                 ORDER BY version DESC""", key)
            return {"name": name, "versions": [dict(row) for row in rows]}
        row = db.execute("SELECT * FROM snapshots WHERE owner=? AND name=? AND version=?",
                         (*key, latest if version is None else version)).fetchone()
        if not row:
            raise ValueError("Unknown version. Check the project's history.")
        result = {"name": name, "version": row["version"], "saved_at": row["saved_at"], **json.loads(row["payload"])}
        if action == "export":
            return {"filename": "team-project.json", "content": json.dumps(result, ensure_ascii=False, indent=2)}
        return result
