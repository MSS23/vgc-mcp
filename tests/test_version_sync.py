"""The package version lives in four places; the MCP Registry rejects a reused one."""

import json
import tomllib
from pathlib import Path

import vgc_mcp
import vgc_mcp_core

ROOT = Path(__file__).resolve().parents[1]


def test_versions_match_pyproject():
    version = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
    server = json.loads((ROOT / "server.json").read_text(encoding="utf-8"))
    assert vgc_mcp.__version__ == vgc_mcp_core.__version__ == server["version"] == version
