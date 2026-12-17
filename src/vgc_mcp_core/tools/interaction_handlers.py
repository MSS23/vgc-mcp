"""Conditional checks for the rules in the VGC glossary."""

from typing import Any

from vgc_mcp_core.calc.priority import check_prankster_immunity


def check_interaction(
    term: str, *, grounded: bool | None = None, max_hp: int | None = None,
    prankster: bool | None = None, opposing_dark: bool | None = None,
) -> dict[str, Any] | None:
    """Evaluate only the requested rule. Never infer a grounded state or a successful turn."""
    if term in {"Parting Shot", "Encore", "Prankster"} and opposing_dark is not None:
        boosted = True if term == "Prankster" else prankster
        if boosted is None:
            return None
        blocked = check_prankster_immunity(["Dark"] if opposing_dark else [], boosted)
        note = "Dark-type immunity to Prankster does not block this move. Other checks still apply."
        if blocked:
            note = "The opposing Dark type is immune to this targeted Prankster status move."
            if term == "Parting Shot":
                note += " No stat drops occur and the user stays in."
        return {"blocked_by_prankster_immunity": blocked, "summary": note}
    if grounded is None:
        return None
    if term == "Misty Terrain":
        return {
            "status_prevented": grounded,
            "summary": ("Misty Terrain prevents new major status conditions and confusion on this grounded target."
                        if grounded else "This airborne target has no status protection from Misty Terrain."),
        }
    if term == "Psychic Terrain":
        return {
            "opposing_priority_blocked": grounded,
            "summary": ("A grounded target is protected from opposing positive-priority moves aimed at it."
                        if grounded else "This airborne target has no priority protection from Psychic Terrain."),
        }
    if term == "Grassy Terrain" and max_hp is not None:
        hp = max(1, max_hp // 16) if grounded else 0
        return {
            "recovery_limit": hp,
            "summary": (f"If it survives the turn, this grounded Pokemon can recover up to {hp} HP at turn end."
                        if grounded else "This airborne Pokemon gets no Grassy Terrain recovery."),
        }
    return None
