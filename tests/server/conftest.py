"""Shared fixtures for the regulation script tests."""

import json

import pytest

from scripts import apply_regulation as ar


def _through_mc() -> str:
    """Shipped regulations.json without anything that starts after M-C.

    Tests add fake successors (M-D, reg_zz_champs) on top of M-C; once official
    M-D ships it would collide with them and break tests that are not about it.
    """
    shipped = ar.REG_PATH.read_text(encoding="utf-8")
    data = json.loads(shipped)
    regs = data["regulations"]
    mc_start = ar._window(regs["reg_mc_champs"])[0]
    later = [c for c, r in regs.items() if (ar._window(r)[0] or mc_start) > mc_start]
    if not later:
        return shipped  # keep the hand-formatted file the scripts edit in place
    for code in later:
        del regs[code]
    return json.dumps(data, indent=2, ensure_ascii=False) + "\n"


@pytest.fixture
def through_mc_text() -> str:
    return _through_mc()
