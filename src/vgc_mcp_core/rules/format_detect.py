"""Read-only Champions-format detection for tool dispatch.

Pure calc/spread/stat tools need to know whether the active session is the
Champions (Reg MA) Stat-Point format so they can branch their math and output.
They must NOT mutate session state to find that out.

`regulation_router.auto_detect_regulation` DOES mutate (it calls
`set_session_regulation(..., by_user=False)` + `record_auto_detection`), which
is correct for the user-surfaced auto-detect tool and import/team/build flows
but wrong for a plain damage or speed calc — a mainline user shouldn't have
their session silently rewritten just by mentioning a Pokemon in a calc.

`detect_champions_format` is side-effect free: an existing session choice
(explicit or auto-detected) always wins; otherwise it INFERS the format from
the mentioned Pokemon via the read-only `infer_format_from_pokemon` without
persisting anything.
"""

from __future__ import annotations

from contextvars import ContextVar
from typing import Optional

from .regulation_loader import RegulationConfig, get_regulation_config
from .regulation_router import auto_detect_regulation, infer_format_from_pokemon

# The regulation inferred for the current tool call when the session has no
# regulation of its own. Usage-data lookups read it so a calc that resolved to
# mainline Reg F does not pull Champions sets from the default regulation.
# A ContextVar is scoped to one request's task, so the hint never reaches
# another call or another session, and the session itself is never changed.
_INFERRED_REGULATION: ContextVar[Optional[str]] = ContextVar(
    "vgc_inferred_regulation", default=None
)


def inferred_regulation() -> Optional[str]:
    """Regulation inferred by detect_champions_format in this call, if any."""
    return _INFERRED_REGULATION.get()


def detect_champions_format(
    *pokemon_names: Optional[str],
    cfg: Optional[RegulationConfig] = None,
    sp_spread: bool = False,
) -> bool:
    """Return True when the active format resolves to a Champions regulation.

    Read-only: never calls set_session_regulation / record_auto_detection.

    Resolution order:
    1. An existing user/session regulation always wins.
    2. Explicit Stat Points (`sp_spread=True`: the caller got an `*_sps`
       argument or an SP-unit spread) mean Champions, whatever the allowlist
       says. Stat Points exist only in Champions.
    3. Otherwise infer (read-only) from the mentioned Pokemon names.
    4. Otherwise fall back to the configured default regulation.

    A False return with `sp_spread=True` means the session is explicitly
    mainline; callers must reject the SP input, never drop it silently.
    """
    cfg = cfg or get_regulation_config()

    # 1. A persisted session choice wins outright. This includes the result of
    # the user-facing auto-detect tool: a later single-Pokemon calculation must
    # not silently reinterpret that established session as another format.
    if cfg.session_regulation is not None:
        return (cfg.get_format_system() or "mainline") == "champions"

    # 2. + 3. Read-only inference from Stat Points and the Pokemon mentioned.
    names = [n for n in pokemon_names if n]
    if names or sp_spread:
        try:
            info = infer_format_from_pokemon(names, cfg, sp_spread=sp_spread)
            reg = info.get("regulation")
            if reg:
                _INFERRED_REGULATION.set(reg)
                return cfg.get_format_system(reg) == "champions"
        except Exception:  # noqa: BLE001 — inference must never break a calc
            pass

    # 3. Fall back to the session's current (possibly default) format.
    return (cfg.get_format_system() or "mainline") == "champions"


def champions_legality_notes(
    *pokemon_names: Optional[str],
    cfg: Optional[RegulationConfig] = None,
) -> list[str]:
    """Warnings for names not legal in the Champions reg this call resolved to.

    Used after `detect_champions_format` returned True, so a roster-lag day
    (a species added in-game before the data) warns instead of switching the
    calc to mainline. Returns [] when the resolved reg is not Champions.
    """
    cfg = cfg or get_regulation_config()
    reg = cfg.session_regulation or inferred_regulation() or cfg.active_regulation("champions")
    if cfg.get_format_system(reg) != "champions":
        return []
    notes = []
    for name in dict.fromkeys(n for n in pokemon_names if n):
        if not cfg.is_pokemon_legal(name, reg):
            notes.append(f"{name} is not legal in {reg} yet; calculated with Champions rules anyway.")
    return notes


def auto_detect_champions_format(
    *pokemon_names: str,
    cfg: Optional[RegulationConfig] = None,
) -> bool:
    """MUTATING variant for build/team/import flows.

    Runs `auto_detect_regulation`, which may persist an auto-detected session
    regulation (an explicit user choice still wins), then reports whether the
    resolved format is Champions. Use `detect_champions_format` for pure
    calc/spread/stat tools that must not touch session state.
    """
    cfg = cfg or get_regulation_config()
    try:
        auto_detect_regulation(list(pokemon_names), cfg)
    except Exception:  # noqa: BLE001 — detection must never break a build
        pass
    return (cfg.get_format_system() or "mainline") == "champions"
