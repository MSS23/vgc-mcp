"""Damage calculation tool handlers (transport-agnostic, return dicts)."""

import logging
from string import capwords
from typing import Any, Optional

from vgc_mcp_core.api.pokeapi import PokeAPIClient
from vgc_mcp_core.api.smogon import SmogonStatsClient
from vgc_mcp_core.calc.conversion import ev_to_sp, evs_to_sps_spread
from vgc_mcp_core.calc.damage import (
    calculate_bulk_threshold,
    calculate_damage,
    calculate_ko_threshold,
    format_percent,
)
from vgc_mcp_core.calc.modifiers import DamageModifiers
from vgc_mcp_core.calc.terrain import spread_attack
from vgc_mcp_core.formats.showdown import pokemon_build_to_showdown
from vgc_mcp_core.models.move import weight_move_power
from vgc_mcp_core.models.pokemon import (
    EVSpread,
    Nature,
    PokemonBuild,
    StatPointSpread,
    get_nature_modifier,
)
from vgc_mcp_core.rules.format_detect import champions_legality_notes, detect_champions_format
from vgc_mcp_core.tools.build_helpers import (
    attach_weights,
    build_pokemon,
    parse_ev_string,
    parse_sp_string,
)
from vgc_mcp_core.tools.response_contract import apply_contract, data_source_from_meta, spread_label
from vgc_mcp_core.tools.smogon_helpers import (
    get_common_spread as _shared_get_common_spread,
)
from vgc_mcp_core.tools.smogon_helpers import (
    get_common_spreads as _shared_get_common_spreads,
)
from vgc_mcp_core.tools.smogon_helpers import sps_from_smogon_spread
from vgc_mcp_core.utils.errors import (
    ErrorCodes,
    api_error,
    error_response,
    invalid_nature_error,
    pokemon_not_found_error,
)
from vgc_mcp_core.utils.fuzzy import suggest_nature, suggest_pokemon_name
from vgc_mcp_core.utils.normalize import normalize_move as _normalize_move
from vgc_mcp_core.utils.normalize import (
    normalize_smogon_name as _normalize_smogon_name,  # noqa: F401  (re-exported for back-compat)
)

# Smogon client registered by damage_tools. Only the module-level
# _get_common_spread(s) helpers (imported by other tool modules) read it; the
# handlers below take the client explicitly.
_smogon_client: Optional[SmogonStatsClient] = None


logger = logging.getLogger(__name__)


async def _get_common_spreads(pokemon_name: str, limit: int = 3) -> list[dict]:
    """Module-local wrapper — passes the registered Smogon client through."""
    return await _shared_get_common_spreads(_smogon_client, pokemon_name, limit)


async def _get_common_spread(pokemon_name: str) -> Optional[dict]:
    """Module-local wrapper — passes the registered Smogon client through."""
    return await _shared_get_common_spread(_smogon_client, pokemon_name)


def _display(name: str) -> str:
    """'flutter-mane' -> 'Flutter Mane' for headlines."""
    return capwords(name.replace("-", " "))  # str.title() gives "Dragon'S Maw"


def damage_headline(move: str, defender: str, result: Any) -> str:
    """One-line OHKO verdict, e.g. 'Yes, Moonblast OHKOs Incineroar 62.50% of the time (87-104%)'."""
    rng = f"({format_percent(result.min_percent)}-{format_percent(result.max_percent)}%)"
    move, defender = _display(move), _display(defender)
    if result.is_guaranteed_ohko:
        return f"Yes, {move} OHKOs {defender} {rng}"
    if result.is_possible_ohko and "chance to OHKO" in result.ko_chance:
        odds = result.ko_chance.split("%")[0]
        return f"Yes, {move} OHKOs {defender} {odds}% of the time {rng}"
    return f"No, {move} does not OHKO {defender}: {result.ko_chance} {rng}"


def format_transparent_output(
    attacker: PokemonBuild,
    defender: PokemonBuild,
    move,
    damage_result,
    modifiers_applied: list[str],
    calculation_steps: Optional[list[dict]] = None
) -> str:
    """Generate transparent markdown output showing full calculation.

    Args:
        attacker: Attacking Pokemon build
        defender: Defending Pokemon build
        move: Move object
        damage_result: DamageResult from calculate_damage
        modifiers_applied: List of modifier strings
        calculation_steps: Optional list of calculation step dicts

    Returns:
        Formatted markdown string with full calculation breakdown
    """
    from vgc_mcp_core.calc.stats import calculate_all_stats

    # Calculate final stats for both Pokemon
    attacker_stats = calculate_all_stats(attacker)
    defender_stats = calculate_all_stats(defender)

    # Format nature string
    def format_nature(nature: Nature) -> str:
        if nature == Nature.SERIOUS:
            return "Serious"
        plus_stat = nature.value.split("_")[0].title()
        minus_stat = nature.value.split("_")[1].title() if "_" in nature.value else ""
        if minus_stat:
            return f"{plus_stat} (+{plus_stat}, -{minus_stat})"
        return plus_stat

    # Get stat abbreviations

    lines = []
    lines.append("## Damage Calculation\n")

    # Attacker section
    lines.append(f"### Attacker: {attacker.name}")
    lines.append("| Stat | HP | Atk | Def | SpA | SpD | Spe |")
    lines.append("|------|-----|-----|-----|-----|-----|-----|")

    # Base stats
    base_line = "| Base |"
    for stat in ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]:
        base_line += f" {attacker.base_stats.__dict__[stat]} |"
    lines.append(base_line)

    # EVs / SPs (Champions builds invest Stat Points, not EVs)
    atk_alloc = attacker.sps if attacker.is_champions() else attacker.evs
    ev_line = ("| SPs  |" if attacker.is_champions() else "| EVs  |")
    for stat in ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]:
        ev_value = (atk_alloc.__dict__.get(stat, 0) if atk_alloc else 0)
        ev_line += f" {ev_value} |"
    lines.append(ev_line)

    # Final stats
    final_line = "| Final|"
    for stat in ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]:
        final_line += f" {attacker_stats[stat]} |"
    lines.append(final_line)
    lines.append("")

    # Attacker details
    lines.append(f"**Nature:** {format_nature(attacker.nature)}")
    lines.append(f"**Item:** {attacker.item or 'None'}")
    lines.append(f"**Ability:** {_display(attacker.ability) if attacker.ability else 'None'}")
    if attacker.tera_type:
        lines.append(f"**Tera:** {attacker.tera_type.title()} (Active)")
    else:
        lines.append("**Tera:** None")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Defender section
    lines.append(f"### Defender: {defender.name}")
    lines.append("| Stat | HP | Atk | Def | SpA | SpD | Spe |")
    lines.append("|------|-----|-----|-----|-----|-----|-----|")

    # Base stats
    base_line = "| Base |"
    for stat in ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]:
        base_line += f" {defender.base_stats.__dict__[stat]} |"
    lines.append(base_line)

    # EVs / SPs (Champions builds invest Stat Points, not EVs)
    def_alloc = defender.sps if defender.is_champions() else defender.evs
    ev_line = ("| SPs  |" if defender.is_champions() else "| EVs  |")
    for stat in ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]:
        ev_value = (def_alloc.__dict__.get(stat, 0) if def_alloc else 0)
        ev_line += f" {ev_value} |"
    lines.append(ev_line)

    # Final stats
    final_line = "| Final|"
    for stat in ["hp", "attack", "defense", "special_attack", "special_defense", "speed"]:
        final_line += f" {defender_stats[stat]} |"
    lines.append(final_line)
    lines.append("")

    # Defender details
    lines.append(f"**Nature:** {format_nature(defender.nature)}")
    lines.append(f"**Item:** {defender.item or 'None'}")
    lines.append(f"**Ability:** {_display(defender.ability) if defender.ability else 'None'}")
    if defender.tera_type:
        lines.append(f"**Tera:** {defender.tera_type.title()} (Active)")
    else:
        lines.append("**Tera:** None")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Move section
    lines.append(f"### Move: {move.name}")
    lines.append("| Base Power | Type | Category | Accuracy |")
    lines.append("|------------|------|----------|----------|")
    accuracy_str = f"{move.accuracy}%" if move.accuracy else "—"
    lines.append(f"| {move.power} | {move.type.title()} | {move.category.value.title()} | {accuracy_str} |")
    lines.append("")
    lines.append("---")
    lines.append("")

    # Calculation breakdown
    if calculation_steps:
        lines.append("### Calculation Breakdown")
        lines.append("| Step | Value | Notes |")
        lines.append("|------|-------|-------|")
        for step in calculation_steps:
            step_name = step.get("name", "")
            value = step.get("value", "")
            notes = step.get("notes", "")
            lines.append(f"| {step_name} | {value} | {notes} |")
        lines.append("")

    # Result section
    lines.append("### Result")
    lines.append("| Min | Max | % Range | HP After | Verdict |")
    lines.append("|-----|-----|---------|----------|---------|")

    hp_after_min = max(0, defender_stats["hp"] - damage_result.max_damage)
    hp_after_max = max(0, defender_stats["hp"] - damage_result.min_damage)

    verdict = damage_result.ko_chance
    if damage_result.is_guaranteed_ohko:
        verdict = "OHKO"
    elif damage_result.is_possible_ohko:
        verdict = f"{damage_result.ko_chance}"

    lines.append(f"| {damage_result.min_damage} | {damage_result.max_damage} | "
                f"{format_percent(damage_result.min_percent)}-{format_percent(damage_result.max_percent)}% | "
                f"{hp_after_min}-{hp_after_max} | {verdict} |")
    lines.append("")

    # Modifiers applied
    if modifiers_applied:
        lines.append("### Modifiers Applied")
        for mod in modifiers_applied:
            lines.append(f"- {mod}")

    return "\n".join(lines)


def last_respects_labels(
    attacker: Any, defender: Any, move: Any, modifiers: DamageModifiers, result: Any,
    fainted_allies: Optional[int],
) -> dict[str, Any]:
    """Last Respects is 50 BP + 50 per fainted ally (max 300): say which BP was used.

    Without ``fainted_allies`` the 0-3 fainted ranges come too, since the
    move is rarely used at 50 BP.
    """
    from dataclasses import replace

    n = fainted_allies or 0
    labels: dict[str, Any] = {
        "move_note": (
            f"Last Respects at {result.details.get('base_power', min(300, 50 + 50 * n))} BP "
            f"({n} fainted all{'y' if n == 1 else 'ies'})"
            + ("; pass fainted_allies for later turns." if fainted_allies is None else ".")
        ),
    }
    if fainted_allies is None:
        rows = []
        for count in range(4):
            r = calculate_damage(attacker, defender, move, replace(modifiers, fainted_party_count=count))
            rows.append({
                "fainted_allies": count,
                "base_power": min(300, 50 + 50 * count),
                "damage": f"{r.min_damage}-{r.max_damage}",
                "percent": f"{format_percent(r.min_percent)}-{format_percent(r.max_percent)}%",
                "ko_chance": r.ko_chance,
            })
        labels["last_respects_scaling"] = rows
    return labels


async def calculate_damage_output(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    attacker_name: str,
    defender_name: str,
    move_name: str,
    attacker_nature: Optional[str] = None,
    attacker_atk_evs: Optional[int] = None,
    attacker_spa_evs: Optional[int] = None,
    attacker_hp_evs: Optional[int] = None,
    attacker_def_evs: Optional[int] = None,
    attacker_spd_evs: Optional[int] = None,
    attacker_spe_evs: Optional[int] = None,
    defender_nature: Optional[str] = None,
    defender_hp_evs: Optional[int] = None,
    defender_def_evs: Optional[int] = None,
    defender_spd_evs: Optional[int] = None,
    defender_atk_evs: Optional[int] = None,
    defender_spa_evs: Optional[int] = None,
    defender_spe_evs: Optional[int] = None,
    attacker_sps: Optional[str] = None,
    defender_sps: Optional[str] = None,
    use_smogon_spreads: bool = True,
    num_defender_spreads: int = 3,
    is_spread: Optional[bool] = None,
    weather: Optional[str] = None,
    terrain: Optional[str] = None,
    attacker_item: Optional[str] = None,
    defender_item: Optional[str] = None,
    attacker_ability: Optional[str] = None,
    defender_ability: Optional[str] = None,
    attacker_tera_type: Optional[str] = None,
    defender_tera_type: Optional[str] = None,
    reflect: bool = False,
    light_screen: bool = False,
    helping_hand: bool = False,
    commander_active: bool = False,
    defender_commander_active: bool = False,
    beads_of_ruin: bool = False,
    sword_of_ruin: bool = False,
    tablets_of_ruin: bool = False,
    vessel_of_ruin: bool = False,
    attacker_booster_energy: Optional[bool] = None,
    defender_booster_energy: Optional[bool] = None,
    attacker_attack_stage: Optional[int] = None,
    attacker_special_attack_stage: Optional[int] = None,
    apply_defender_intimidate: bool = False,
    intimidate_after_mega: bool = False,
    defender_defense_stage: int = 0,
    defender_special_defense_stage: int = 0,
    aurora_veil: bool = False,
    friend_guard: bool = False,
    defender_starting_hp_percent: float = 100.0,
    attacker_starting_hp_percent: float = 100.0,
    critical_hit: bool = False,
    fainted_allies: Optional[int] = None,
) -> dict[str, Any]:
    """Handler for the `calculate_damage_output` tool. ⭐ PRIMARY DAMAGE TOOL — use this for ANY damage / KO / survival question."""
    try:
        if fainted_allies is not None and not 0 <= fainted_allies <= 5:
            return error_response(ErrorCodes.INVALID_PARAMETER, "fainted_allies must be 0-5")
        # Auto-assign signature items for Pokemon that require them
        if attacker_item is None:
            from vgc_mcp_core.calc.items import get_signature_item
            sig_item = get_signature_item(attacker_name)
            if sig_item:
                attacker_item = sig_item

        # Auto-assign fixed Tera types (Ogerpon forms, Terapagos)
        from vgc_mcp_core.calc.items import get_fixed_tera_type
        if attacker_tera_type is not None:
            fixed_tera = get_fixed_tera_type(attacker_name)
            if fixed_tera and attacker_tera_type.lower() != fixed_tera.lower():
                attacker_tera_type = fixed_tera
        if defender_tera_type is not None:
            fixed_tera = get_fixed_tera_type(defender_name)
            if fixed_tera and defender_tera_type.lower() != fixed_tera.lower():
                defender_tera_type = fixed_tera

        # Fetch Pokemon data
        atk_base = await pokeapi.get_base_stats(attacker_name)
        def_base = await pokeapi.get_base_stats(defender_name)
        atk_types = await pokeapi.get_pokemon_types(attacker_name)
        def_types = await pokeapi.get_pokemon_types(defender_name)
        # Pass attacker_name for form-dependent move types (e.g., Ivy Cudgel)
        move = await pokeapi.get_move(move_name, user_name=attacker_name)

        # Auto-detect Ogerpon mask from Ivy Cudgel type
        # If user passes "ogerpon" with Fire-type Ivy Cudgel, assign Hearthflame Mask
        normalized_attacker = attacker_name.lower().replace(" ", "-")
        if normalized_attacker.startswith("ogerpon") and move.name.lower().replace(" ", "-") == "ivy-cudgel":
            mask_from_type = {
                "Fire": "hearthflame-mask",
                "Water": "wellspring-mask",
                "Rock": "cornerstone-mask",
                "Grass": "teal-mask",
            }
            inferred_mask = mask_from_type.get(move.type)
            if inferred_mask and attacker_item is None:
                attacker_item = inferred_mask

        # Champions (Reg MA) detection. When the session resolves to the
        # Stat-Point format we build PokemonBuilds with format_system=
        # 'champions' + a StatPointSpread (32/stat, 66 total) instead of EVs.
        # Explicit Stat Points force Champions (they exist only there) even when
        # the roster data lags the game; a mainline session rejects them.
        is_champions = detect_champions_format(
            attacker_name, defender_name, sp_spread=bool(attacker_sps or defender_sps)
        )
        if not is_champions and (attacker_sps or defender_sps):
            return error_response(ErrorCodes.INVALID_PARAMETER, "Stat Points are Champions-only, but this session is set to a mainline regulation. Pass EVs, or switch the session to a Champions regulation.")
        champions_notices: list[str] = (
            champions_legality_notes(attacker_name, defender_name) if is_champions else []
        )

        # Parse explicit SP inputs ("HP/Atk/Def/SpA/SpD/Spe"). These win over
        # any EV params / Smogon fetch when the session is Champions.
        def _parse_sp_string(s: Optional[str]) -> Optional[StatPointSpread]:
            if not s:
                return None
            spread = parse_sp_string(s)
            if not spread.is_valid():
                raise ValueError(f"Total Stat Points ({spread.total}) exceed maximum of 66")
            return spread

        attacker_sp_spread: Optional[StatPointSpread] = None
        defender_sp_spread: Optional[StatPointSpread] = None
        if is_champions:
            try:
                attacker_sp_spread = _parse_sp_string(attacker_sps)
                defender_sp_spread = _parse_sp_string(defender_sps)
            except ValueError as ve:
                return error_response(ErrorCodes.INVALID_PARAMETER, str(ve))

        # Track what spreads we used for the response
        attacker_spread_source = "custom"
        defender_spread_source = "custom"
        attacker_spread_info = None
        defender_spread_info = None
        defender_spreads_list = []  # For multi-spread calculations

        # Auto-fetch Smogon spreads if enabled and values not provided
        if use_smogon_spreads:
            # Check if user manually specified ANY attacker EVs
            user_specified_attacker_evs = (
                attacker_hp_evs is not None or
                attacker_atk_evs is not None or
                attacker_def_evs is not None or
                attacker_spa_evs is not None or
                attacker_spd_evs is not None or
                attacker_spe_evs is not None
            )

            # Only fetch from Smogon if user didn't specify any EVs
            attacker_needs_spread = (
                not user_specified_attacker_evs and
                (attacker_nature is None or attacker_atk_evs is None or attacker_spa_evs is None)
            )
            if attacker_needs_spread:
                atk_spread = await _shared_get_common_spread(smogon, attacker_name)
                if atk_spread and is_champions and atk_spread.get("format_system") != "champions":
                    champions_notices.append(
                        f"No Champions usage data yet for {attacker_name}; "
                        + ("using your Stat Points." if attacker_sp_spread else "using 0 Stat Points.")
                    )
                    atk_spread = None
                if atk_spread:
                    attacker_spread_source = "smogon"
                    attacker_spread_info = atk_spread
                    # Add regulation info
                    if smogon and smogon.current_regulation_from_data:
                        attacker_spread_info["regulation"] = f"Reg {smogon.current_regulation_from_data}"
                    if attacker_nature is None:
                        attacker_nature = atk_spread["nature"]
                    evs = atk_spread.get("evs", {})
                    if attacker_atk_evs is None:
                        attacker_atk_evs = evs.get("attack", 0)
                    if attacker_spa_evs is None:
                        attacker_spa_evs = evs.get("special_attack", 0)
                    if attacker_hp_evs is None:
                        attacker_hp_evs = evs.get("hp", 0)
                    if attacker_def_evs is None:
                        attacker_def_evs = evs.get("defense", 0)
                    if attacker_spd_evs is None:
                        attacker_spd_evs = evs.get("special_defense", 0)
                    if attacker_spe_evs is None:
                        attacker_spe_evs = evs.get("speed", 0)
                    # Champions: pull the Stat-Point allocation (smogon helper
                    # carries 'sps' + format_system) rather than the empty
                    # 'evs' dict.
                    if is_champions and attacker_sp_spread is None:
                        attacker_sp_spread = sps_from_smogon_spread(atk_spread)
                    # Also use common item/ability if not specified
                    if attacker_item is None and atk_spread.get("item"):
                        attacker_item = _normalize_smogon_name(atk_spread["item"])
                    if attacker_ability is None and atk_spread.get("ability"):
                        attacker_ability = _normalize_smogon_name(atk_spread["ability"])

            # Check if user manually specified ANY defender EVs
            user_specified_defender_evs = (
                defender_hp_evs is not None or
                defender_atk_evs is not None or
                defender_def_evs is not None or
                defender_spa_evs is not None or
                defender_spd_evs is not None or
                defender_spe_evs is not None
            )

            # Only fetch from Smogon if user didn't specify any EVs
            defender_needs_spread = (
                not user_specified_defender_evs and
                (defender_nature is None or defender_hp_evs is None or
                 defender_def_evs is None or defender_spd_evs is None)
            )
            if defender_needs_spread:
                defender_spreads_list = await _shared_get_common_spreads(smogon, defender_name, limit=num_defender_spreads)
                if defender_spreads_list and is_champions and defender_spreads_list[0].get("format_system") != "champions":
                    champions_notices.append(
                        f"No Champions usage data yet for {defender_name}; "
                        + ("using your Stat Points." if defender_sp_spread else "using 0 Stat Points.")
                    )
                    defender_spreads_list = []
                if defender_spreads_list:
                    defender_spread_source = "smogon"
                    # Use first spread as the primary for backwards compatibility
                    def_spread = defender_spreads_list[0]
                    defender_spread_info = def_spread
                    if defender_nature is None:
                        defender_nature = def_spread["nature"]
                    evs = def_spread.get("evs", {})
                    if defender_hp_evs is None:
                        defender_hp_evs = evs.get("hp", 0)
                    if defender_def_evs is None:
                        defender_def_evs = evs.get("defense", 0)
                    if defender_spd_evs is None:
                        defender_spd_evs = evs.get("special_defense", 0)
                    if defender_atk_evs is None:
                        defender_atk_evs = evs.get("attack", 0)
                    if defender_spa_evs is None:
                        defender_spa_evs = evs.get("special_attack", 0)
                    if defender_spe_evs is None:
                        defender_spe_evs = evs.get("speed", 0)
                    if is_champions and defender_sp_spread is None:
                        defender_sp_spread = sps_from_smogon_spread(def_spread)
                    if defender_ability is None and def_spread.get("ability"):
                        defender_ability = _normalize_smogon_name(def_spread["ability"])
                    # Also get defender item from Smogon if not specified
                    if defender_item is None and def_spread.get("item"):
                        defender_item = _normalize_smogon_name(def_spread["item"])

        # Set defaults for any remaining None values
        attacker_nature = attacker_nature or "serious"
        attacker_hp_evs = attacker_hp_evs if attacker_hp_evs is not None else 0
        attacker_atk_evs = attacker_atk_evs if attacker_atk_evs is not None else 0
        attacker_def_evs = attacker_def_evs if attacker_def_evs is not None else 0
        attacker_spa_evs = attacker_spa_evs if attacker_spa_evs is not None else 0
        attacker_spd_evs = attacker_spd_evs if attacker_spd_evs is not None else 0
        attacker_spe_evs = attacker_spe_evs if attacker_spe_evs is not None else 0
        defender_nature = defender_nature or "serious"
        defender_hp_evs = defender_hp_evs if defender_hp_evs is not None else 0
        defender_atk_evs = defender_atk_evs if defender_atk_evs is not None else 0
        defender_def_evs = defender_def_evs if defender_def_evs is not None else 0
        defender_spa_evs = defender_spa_evs if defender_spa_evs is not None else 0
        defender_spd_evs = defender_spd_evs if defender_spd_evs is not None else 0
        defender_spe_evs = defender_spe_evs if defender_spe_evs is not None else 0

        # Champions fallback: if no SP spread was supplied or fetched, treat
        # the (possibly user-supplied) offensive/defensive EV integers as
        # Stat Points so callers who pass attacker_atk_evs etc. in a
        # Champions session still get an SP-scale build (capped at 32).
        if is_champions:
            if attacker_sp_spread is None:
                attacker_sp_spread = StatPointSpread(
                    hp=ev_to_sp(attacker_hp_evs, round_mode="floor"),
                    attack=ev_to_sp(attacker_atk_evs, round_mode="floor"),
                    defense=ev_to_sp(attacker_def_evs, round_mode="floor"),
                    special_attack=ev_to_sp(attacker_spa_evs, round_mode="floor"),
                    special_defense=ev_to_sp(attacker_spd_evs, round_mode="floor"),
                    speed=ev_to_sp(attacker_spe_evs, round_mode="floor"),
                )
            if defender_sp_spread is None:
                defender_sp_spread = StatPointSpread(
                    hp=ev_to_sp(defender_hp_evs, round_mode="ceil"),
                    attack=ev_to_sp(defender_atk_evs, round_mode="floor"),
                    defense=ev_to_sp(defender_def_evs, round_mode="ceil"),
                    special_attack=ev_to_sp(defender_spa_evs, round_mode="floor"),
                    special_defense=ev_to_sp(defender_spd_evs, round_mode="ceil"),
                    speed=ev_to_sp(defender_spe_evs, round_mode="floor"),
                )

        # Auto-fetch abilities if not specified — use Smogon-aware resolver
        # (Mega-form > Smogon's most-used > pokeapi first-listed) so VGC
        # builds get the right ability (e.g. Dragonite → Multiscale, not
        # pokeapi's first-listed Inner Focus).
        from vgc_mcp_core.tools.ability_helpers import resolve_ability
        if attacker_ability is None:
            attacker_ability, _ = await resolve_ability(
                attacker_name, pokeapi=pokeapi, smogon_client=smogon,
                use_smogon=use_smogon_spreads,
            )
        if defender_ability is None:
            defender_ability, _ = await resolve_ability(
                defender_name, pokeapi=pokeapi, smogon_client=smogon,
                use_smogon=use_smogon_spreads,
            )
        # Normalize both inferred and explicitly supplied values so the
        # tool-level ability routing and explanatory notes stay in sync
        # with the core calculator's normalized matching.
        if attacker_ability:
            attacker_ability = attacker_ability.lower().replace(" ", "-")
        if defender_ability:
            defender_ability = defender_ability.lower().replace(" ", "-")

        # Auto-detect Ruinous abilities from attacker/defender
        # Create temporary modifiers to use the helper function
        from vgc_mcp_core.calc.abilities import apply_ruin_abilities
        from vgc_mcp_core.calc.modifiers import DamageModifiers

        temp_modifiers = DamageModifiers.from_scenario(
            sword_of_ruin=sword_of_ruin,
            beads_of_ruin=beads_of_ruin,
            tablets_of_ruin=tablets_of_ruin,
            vessel_of_ruin=vessel_of_ruin,
        )
        apply_ruin_abilities(
            attacker_ability=attacker_ability,
            defender_ability=defender_ability,
            modifiers=temp_modifiers
        )
        # Extract the updated values
        sword_of_ruin = temp_modifiers.sword_of_ruin
        beads_of_ruin = temp_modifiers.beads_of_ruin
        tablets_of_ruin = temp_modifiers.tablets_of_ruin
        vessel_of_ruin = temp_modifiers.vessel_of_ruin

        # Tri-state Booster Energy semantics: an omitted flag auto-detects
        # from the held item, while an explicit False must remain False.
        # This lets callers model an unactivated/already-spent item without
        # losing the held-item information in the returned build.
        if attacker_booster_energy is None:
            attacker_booster_energy = bool(
                attacker_item
                and attacker_item.lower().replace(" ", "-") == "booster-energy"
            )
        if defender_booster_energy is None:
            defender_booster_energy = bool(
                defender_item
                and defender_item.lower().replace(" ", "-") == "booster-energy"
            )

        # Helper function to determine which stat Protosynthesis/Quark Drive boosts
        def get_paradox_boost_stat(base_stats, nature_enum, evs_dict) -> Optional[str]:
            """Determine which stat gets boosted by Protosynthesis/Quark Drive.
            Boosts the highest stat (excluding HP). Speed gets 1.5x, others get 1.3x."""
            from vgc_mcp_core.calc.stats import calculate_speed, calculate_stat
            from vgc_mcp_core.models.pokemon import get_nature_modifier

            stats = {
                "attack": calculate_stat(
                    base_stats.attack, 31, evs_dict.get("attack", 0), 50,
                    get_nature_modifier(nature_enum, "attack")
                ),
                "defense": calculate_stat(
                    base_stats.defense, 31, evs_dict.get("defense", 0), 50,
                    get_nature_modifier(nature_enum, "defense")
                ),
                "special_attack": calculate_stat(
                    base_stats.special_attack, 31, evs_dict.get("special_attack", 0), 50,
                    get_nature_modifier(nature_enum, "special_attack")
                ),
                "special_defense": calculate_stat(
                    base_stats.special_defense, 31, evs_dict.get("special_defense", 0), 50,
                    get_nature_modifier(nature_enum, "special_defense")
                ),
                "speed": calculate_speed(
                    base_stats.speed, 31, evs_dict.get("speed", 0), 50,
                    get_nature_modifier(nature_enum, "speed")
                ),
            }
            # Find highest stat - Speed takes priority when tied
            max_value = max(stats.values())
            tied_stats = [stat for stat, val in stats.items() if val == max_value]
            if "speed" in tied_stats:
                return "speed"
            return tied_stats[0]

        # Parse natures
        try:
            atk_nature = Nature(attacker_nature.lower())
        except ValueError:
            suggestions = suggest_nature(attacker_nature)
            return invalid_nature_error(attacker_nature, suggestions if suggestions else [n.value for n in Nature])

        try:
            def_nature = Nature(defender_nature.lower())
        except ValueError:
            suggestions = suggest_nature(defender_nature)
            return invalid_nature_error(defender_nature, suggestions if suggestions else [n.value for n in Nature])

        # Create Pokemon builds. For Champions we attach a StatPointSpread +
        # format_system='champions'; mainline keeps the EVSpread path
        # byte-for-byte unchanged.
        if is_champions:
            attacker = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                champions=True,
                spread=attacker_sp_spread or StatPointSpread(),
                item=attacker_item,
                ability=attacker_ability,
                tera_type=attacker_tera_type,
            )
            defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                champions=True,
                spread=defender_sp_spread or StatPointSpread(),
                ability=defender_ability,
                tera_type=defender_tera_type,
            )
        else:
            attacker = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                spread=EVSpread(
                    hp=attacker_hp_evs,
                    attack=attacker_atk_evs,
                    defense=attacker_def_evs,
                    special_attack=attacker_spa_evs,
                    special_defense=attacker_spd_evs,
                    speed=attacker_spe_evs,
                ),
                item=attacker_item,
                ability=attacker_ability,
                tera_type=attacker_tera_type,
            )

            defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                spread=EVSpread(
                    hp=defender_hp_evs,
                    attack=defender_atk_evs,
                    defense=defender_def_evs,
                    special_attack=defender_spa_evs,
                    special_defense=defender_spd_evs,
                    speed=defender_spe_evs,
                ),
                ability=defender_ability,
                tera_type=defender_tera_type,
            )

        # Weight-based moves: fetch both weights, and carry the worked-out
        # power on the move so every display below shows it.
        await attach_weights(pokeapi, [move.name], attacker, defender)
        weight_power = weight_move_power(move.name, attacker.weight_kg, defender.weight_kg)
        if weight_power:
            move = move.model_copy(update={"power": weight_power})

        # Determine Protosynthesis/Quark Drive boost stats
        attacker_proto_boost = None
        attacker_quark_boost = None
        defender_proto_boost = None
        defender_quark_boost = None

        # Mainline: pre-compute the Paradox boost stat from EVs. Champions
        # builds let calculate_damage auto-detect the boost from the
        # format-aware stats (the EV ints are SP-scale here, so the mainline
        # formula would mis-pick) — leave the *_boost vars None.
        if not is_champions:
            # Check if attacker has Protosynthesis and conditions are met
            if attacker_ability == "protosynthesis":
                if weather == "sun" or attacker_booster_energy:
                    attacker_proto_boost = get_paradox_boost_stat(
                        atk_base, atk_nature,
                        {
                            "attack": attacker_atk_evs,
                            "defense": attacker_def_evs,
                            "special_attack": attacker_spa_evs,
                            "special_defense": attacker_spd_evs,
                            "speed": attacker_spe_evs,
                        }
                    )

            # Check if attacker has Quark Drive and conditions are met
            if attacker_ability == "quark-drive":
                if terrain == "electric" or attacker_booster_energy:
                    attacker_quark_boost = get_paradox_boost_stat(
                        atk_base, atk_nature,
                        {
                            "attack": attacker_atk_evs,
                            "defense": attacker_def_evs,
                            "special_attack": attacker_spa_evs,
                            "special_defense": attacker_spd_evs,
                            "speed": attacker_spe_evs,
                        }
                    )

            # Check if defender has Protosynthesis and conditions are met
            if defender_ability == "protosynthesis":
                if weather == "sun" or defender_booster_energy:
                    defender_proto_boost = get_paradox_boost_stat(
                        def_base, def_nature,
                        {
                            "attack": defender_atk_evs,
                            "defense": defender_def_evs,
                            "special_attack": defender_spa_evs,
                            "special_defense": defender_spd_evs,
                            "speed": defender_spe_evs,
                        }
                    )

            # Check if defender has Quark Drive and conditions are met
            if defender_ability == "quark-drive":
                if terrain == "electric" or defender_booster_energy:
                    defender_quark_boost = get_paradox_boost_stat(
                        def_base, def_nature,
                        {
                            "attack": defender_atk_evs,
                            "defense": defender_def_evs,
                            "special_attack": defender_spa_evs,
                            "special_defense": defender_spd_evs,
                            "speed": defender_spe_evs,
                        }
                    )

        # Defender Intimidate as a switch-in stage event (opt-in; explicit stages add on top)
        # A stage the caller passed (even 0) is final; Intimidate only fills an omitted one.
        explicit = {"atk": attacker_attack_stage is not None, "spa": attacker_special_attack_stage is not None}
        attacker_attack_stage = attacker_attack_stage or 0
        attacker_special_attack_stage = attacker_special_attack_stage or 0
        intimidate = None
        if apply_defender_intimidate:
            from vgc_mcp_core.tools.ability_helpers import intimidate_effect
            intimidate = intimidate_effect(
                defender_ability=defender_ability, attacker_ability=attacker_ability, attacker_item=attacker_item,
                attacker_name=attacker_name, after_mega=intimidate_after_mega,
            )
            if intimidate:
                if not explicit["atk"]:
                    attacker_attack_stage = max(-6, min(6, intimidate["atk"]))
                if not explicit["spa"]:
                    attacker_special_attack_stage = max(-6, min(6, intimidate["spa"]))
                intimidate = {**intimidate, "overridden": [k for k, v in explicit.items() if v]}

        # Give Gale Wings (and HP-scaled moves) the same starting HP in each comparison.
        max_hp = current_hp = None
        if 0 < attacker_starting_hp_percent < 100:
            from vgc_mcp_core.calc.stats import calculate_all_stats
            max_hp = calculate_all_stats(attacker)["hp"]
            current_hp = max(1, int(max_hp * attacker_starting_hp_percent / 100))

        # Set up modifiers
        modifiers = DamageModifiers.from_scenario(
            multiple_targets=is_spread,
            attacker_current_hp=current_hp,
            attacker_max_hp=max_hp,
            weather=weather,
            terrain=terrain,
            attacker_item=attacker_item,
            defender_item=defender_item,
            attacker_ability=attacker_ability,
            defender_ability=defender_ability,
            tera_type=attacker_tera_type,
            defender_tera_type=defender_tera_type,
            reflect_up=reflect,
            light_screen_up=light_screen,
            aurora_veil_up=aurora_veil,
            helping_hand=helping_hand,
            friend_guard=friend_guard,
            commander_active=commander_active,
            defender_commander_active=defender_commander_active,
            beads_of_ruin=beads_of_ruin,
            sword_of_ruin=sword_of_ruin,
            tablets_of_ruin=tablets_of_ruin,
            vessel_of_ruin=vessel_of_ruin,
            protosynthesis_boost=attacker_proto_boost,
            quark_drive_boost=attacker_quark_boost,
            defender_protosynthesis_boost=defender_proto_boost,
            defender_quark_drive_boost=defender_quark_boost,
            attacker_booster_energy=attacker_booster_energy,
            defender_booster_energy=defender_booster_energy,
            attack_stage=attacker_attack_stage,
            special_attack_stage=attacker_special_attack_stage,
            defense_stage=defender_defense_stage,
            special_defense_stage=defender_special_defense_stage,
            is_critical=critical_hit,
            fainted_party_count=fainted_allies or 0,
        )

        # Calculate damage against multiple defender spreads if available
        results_by_spread = []

        if len(defender_spreads_list) > 1:
            # Multi-spread mode: calculate against each defender spread
            for spread_data in defender_spreads_list:
                spread_nature = spread_data["nature"]
                spread_evs = spread_data.get("evs", {})
                spread_item = _normalize_smogon_name(spread_data["item"]) if spread_data.get("item") else defender_item
                spread_ability = _normalize_smogon_name(spread_data["ability"]) if spread_data.get("ability") else defender_ability

                # Parse the spread's nature
                try:
                    spread_nature_enum = Nature(spread_nature.lower())
                except ValueError:
                    spread_nature_enum = def_nature

                # Create defender build for this spread (SP-aware in Champions)
                bulk_evs = EVSpread(
                    hp=spread_evs.get("hp", 0),
                    defense=spread_evs.get("defense", 0),
                    special_defense=spread_evs.get("special_defense", 0),
                )
                spread_defender = build_pokemon(
                    name=defender_name,
                    base_stats=def_base,
                    types=def_types,
                    nature=spread_nature_enum,
                    champions=is_champions,
                    # Champions: prefer the threat's champions-tagged SP spread;
                    # otherwise convert its real mainline Smogon EVs to the SP
                    # grain so its bulk is preserved (NOT zeroed out).
                    spread=(
                        sps_from_smogon_spread(spread_data) or evs_to_sps_spread(bulk_evs)
                        if is_champions
                        else bulk_evs
                    ),
                    item=spread_item,
                    ability=spread_ability,
                    tera_type=defender_tera_type,
                )

                # Update modifiers with this spread's item and ability
                spread_modifiers = DamageModifiers.from_scenario(
                    multiple_targets=is_spread,
                    attacker_current_hp=current_hp,
                    attacker_max_hp=max_hp,
                    weather=weather,
                    terrain=terrain,
                    attacker_item=attacker_item,
                    defender_item=spread_item,
                    attacker_ability=attacker_ability,
                    defender_ability=spread_ability,
                    tera_type=attacker_tera_type,
                    defender_tera_type=defender_tera_type,
                    reflect_up=reflect,
                    light_screen_up=light_screen,
                    aurora_veil_up=aurora_veil,
                    helping_hand=helping_hand,
                    friend_guard=friend_guard,
                    commander_active=commander_active,
                    defender_commander_active=defender_commander_active,
                    beads_of_ruin=beads_of_ruin,
                    sword_of_ruin=sword_of_ruin,
                    tablets_of_ruin=tablets_of_ruin,
                    vessel_of_ruin=vessel_of_ruin,
                    protosynthesis_boost=attacker_proto_boost,
                    quark_drive_boost=attacker_quark_boost,
                    defender_protosynthesis_boost=defender_proto_boost,
                    defender_quark_drive_boost=defender_quark_boost,
                    attacker_booster_energy=attacker_booster_energy,
                    defender_booster_energy=defender_booster_energy,
                    attack_stage=attacker_attack_stage,
                    special_attack_stage=attacker_special_attack_stage,
                    defense_stage=defender_defense_stage,
                    special_defense_stage=defender_special_defense_stage,
                    is_critical=critical_hit,
                    fainted_party_count=fainted_allies or 0,
                )

                # Calculate damage for this spread
                spread_result = calculate_damage(attacker, spread_defender, move, spread_modifiers)

                # Format the allocation string. Champions chaos spreads carry
                # `sps` (not `evs`), so read the build's StatPointSpread.
                spread_alloc = (
                    spread_defender.sps.model_dump() if is_champions and spread_defender.sps
                    else spread_evs
                )
                ev_str = "/".join(str(spread_alloc.get(k, 0)) for k in (
                    "hp", "attack", "defense", "special_attack", "special_defense", "speed"))

                results_by_spread.append({
                    "spread_rank": spread_data["rank"],
                    "nature": spread_nature,
                    "evs" if not is_champions else "sps": spread_alloc,
                    "allocation_unit": "SP" if is_champions else "EV",
                    "ev_string": f"{spread_nature} {ev_str}" + (" SP" if is_champions else ""),
                    "usage_percent": spread_data.get("usage", 0),
                    "item": spread_item,
                    "item_usage_percent": spread_data.get("item_usage", 0),
                    "ability": spread_ability,
                    "damage_range": spread_result.damage_range,
                    "damage_min": spread_result.min_damage,
                    "damage_max": spread_result.max_damage,
                    "defender_hp": spread_result.defender_hp,
                    "ko_chance": spread_result.ko_chance,
                    "is_guaranteed_ohko": spread_result.is_guaranteed_ohko,
                    "is_possible_ohko": spread_result.is_possible_ohko,
                })

        # Calculate primary result (first spread or custom)
        result = calculate_damage(attacker, defender, move, modifiers)

        # Build calculation steps for transparent output
        calculation_steps = []
        details = result.details
        if details.get("base_power"):
            calculation_steps.append({
                "name": "Base Power",
                "value": str(details["base_power"]),
                "notes": f"{move.name} base power"
            })
        if details.get("attacker_stat"):
            calculation_steps.append({
                "name": "Attacker Stat",
                "value": str(details["attacker_stat"]),
                "notes": f"{'Atk' if move.category.value == 'physical' else 'SpA'} stat"
            })
        if details.get("defender_stat"):
            calculation_steps.append({
                "name": "Defender Stat",
                "value": str(details["defender_stat"]),
                "notes": f"{'Def' if move.category.value == 'physical' else 'SpD'} stat"
            })

        # Build attacker EV string for top-level visibility. In a Champions
        # session the attacker carries a StatPointSpread (not EVs), so read
        # the real SP allocation instead of the empty EV spread.
        stat_abbrevs = [("hp", "HP"), ("attack", "Atk"), ("defense", "Def"),
                        ("special_attack", "SpA"), ("special_defense", "SpD"),
                        ("speed", "Spe")]
        if is_champions:
            atk_sps_dict = attacker.sps.model_dump() if attacker.sps else {}
            sp_parts = [f"{atk_sps_dict.get(stat, 0)} {abbrev}"
                        for stat, abbrev in stat_abbrevs
                        if atk_sps_dict.get(stat, 0) > 0]
            attacker_ev_string = ("SPs: " + " / ".join(sp_parts)) if sp_parts else "0 SPs"
        else:
            atk_evs_for_string = attacker_spread_info.get("evs", {}) if attacker_spread_info else {
                "hp": attacker_hp_evs, "attack": attacker_atk_evs,
                "defense": attacker_def_evs, "special_attack": attacker_spa_evs,
                "special_defense": attacker_spd_evs, "speed": attacker_spe_evs
            }
            ev_parts = []
            for stat, abbrev in stat_abbrevs:
                ev_val = atk_evs_for_string.get(stat, 0)
                if ev_val > 0:
                    ev_parts.append(f"{ev_val} {abbrev}")
            attacker_ev_string = " / ".join(ev_parts) if ev_parts else "0 EVs"

        # Champions has no Terastallization — still compute, but flag it.
        champions_tera_warning = None
        if is_champions and (attacker_tera_type or defender_tera_type):
            champions_tera_warning = (
                "Pokemon Champions (Reg MA/MB) has no Terastallization — "
                "this calc applied Tera anyway because it was requested, "
                "but it cannot happen in a real Champions battle."
            )

        # Build response
        response = {
            "intimidate": intimidate,
            "attacker": attacker_name,
            # Top-level attacker info for LLM visibility
            "attacker_nature": attacker_nature.title(),
            "attacker_ev_spread": attacker_ev_string,
            "attacker_ability": attacker_ability,
            "attacker_item": attacker_item,
            "attacker_tera": attacker_tera_type,
            "attacker_tera_active": attacker_tera_type is not None,
            "defender": defender_name,
            "defender_ability": defender_ability,
            "defender_item": defender_item,
            "defender_tera": defender_tera_type,
            "defender_tera_active": defender_tera_type is not None,
            "move": move_name,
            "move_type": move.type,
            "move_category": move.category.value,
            "is_spread": spread_attack(attacker, move, modifiers),
            "blocked_reason": result.details.get("blocked_reason"),
            "base_power": move.power,
            "damage": {
                "min": result.min_damage,
                "max": result.max_damage,
                "range": result.damage_range
            },
            "defender_hp": result.defender_hp,
            "ko_chance": result.ko_chance,
            "is_guaranteed_ohko": result.is_guaranteed_ohko,
            "is_possible_ohko": result.is_possible_ohko,
            "all_rolls": result.rolls,
            "modifiers": result.details.get("modifiers_applied", []),
            "type_effectiveness": result.details.get("type_effectiveness", 1.0),
            "transparent_output": format_transparent_output(
                attacker,
                # The defender build carries no item (it travels in the
                # modifiers), so add it for the display only.
                defender.model_copy(update={"item": defender_item}),
                move,
                result,
                result.details.get("modifiers_applied", []),
                calculation_steps
            )
        }
        if result.details.get("warning"):
            response["warning"] = result.details["warning"]

        if champions_tera_warning:
            response["champions_tera_warning"] = champions_tera_warning

        # Add multi-spread results if available
        if results_by_spread:
            response["results_by_spread"] = results_by_spread
            # Add summary
            ohko_count = sum(1 for r in results_by_spread if r["is_guaranteed_ohko"])
            possible_ohko_count = sum(1 for r in results_by_spread if r["is_possible_ohko"])
            total_spreads = len(results_by_spread)
            response["spread_summary"] = {
                "total_spreads": total_spreads,
                "guaranteed_ohko_count": ohko_count,
                "possible_ohko_count": possible_ohko_count,
                "verdict": f"Guaranteed OHKO on {ohko_count}/{total_spreads} spreads" if ohko_count > 0 else f"Possible OHKO on {possible_ohko_count}/{total_spreads} spreads" if possible_ohko_count > 0 else f"0/{total_spreads} OHKO"
            }

        # Always show attacker spread info
        if attacker_spread_source == "smogon" and attacker_spread_info:
            response["attacker_spread"] = {
                "source": "smogon_usage",
                "nature": attacker_nature,
                "evs" if not is_champions else "sps": (
                    attacker.sps.model_dump() if is_champions and attacker.sps
                    else attacker_spread_info.get("evs", {})
                ),
                "allocation_unit": "SP" if is_champions else "EV",
                "item": attacker_item,
                "ability": attacker_ability,
                "tera_type": attacker_tera_type,
                "tera_active": attacker_tera_type is not None,
                "usage_percent": attacker_spread_info.get("usage", 0),
                "regulation": attacker_spread_info.get("regulation")
            }
            # Add regulation to top-level response for visibility
            if attacker_spread_info.get("regulation"):
                response["data_from"] = attacker_spread_info.get("regulation")

        # Always show defender spread info (even for custom spreads)
        response["defender_spread"] = {
            "source": defender_spread_source,
            "nature": defender_nature,
            "evs" if not is_champions else "sps": (
                defender.sps.model_dump() if is_champions and defender.sps else {
                    "hp": defender_hp_evs,
                    "attack": defender_atk_evs,
                    "defense": defender_def_evs,
                    "special_attack": defender_spa_evs,
                    "special_defense": defender_spd_evs,
                    "speed": defender_spe_evs,
                }
            ),
            "allocation_unit": "SP" if is_champions else "EV",
            "item": defender_item,
            "ability": defender_ability,
            "tera_type": defender_tera_type,
            "tera_active": defender_tera_type is not None,
            "usage_percent": defender_spread_info.get("usage", 0) if defender_spread_info else None
        }

        # Cite the chaos dataset (month / format / rating) behind any
        # Smogon-sourced spread so the user can see how current it is.
        for info in (defender_spread_info, attacker_spread_info):
            if info and info.get("meta"):
                response["data_source"] = info["meta"]
                break

        # Add ability effect notes
        ability_notes = []

        if commander_active:
            response["commander_active"] = True
            ability_notes.append("Attacker's Commander: doubles offensive stat (Atk or SpA)")

        if defender_commander_active:
            response["defender_commander_active"] = True
            ability_notes.append("Defender's Commander: doubles defensive stat (Def or SpD)")

        if beads_of_ruin:
            ability_notes.append("Beads of Ruin (Chi-Yu): Defender's SpD reduced to 0.75x")

        if sword_of_ruin:
            ability_notes.append("Sword of Ruin (Chien-Pao): Defender's Def reduced to 0.75x")

        if tablets_of_ruin:
            ability_notes.append("Tablets of Ruin (Wo-Chien): Attacker's Atk reduced to 0.75x")

        if vessel_of_ruin:
            ability_notes.append("Vessel of Ruin (Ting-Lu): Attacker's SpA reduced to 0.75x")

        if attacker_proto_boost:
            ability_notes.append(f"Protosynthesis: Attacker's {attacker_proto_boost.replace('_', ' ').title()} boosted (1.3x, 1.5x for Speed)")

        if attacker_quark_boost:
            ability_notes.append(f"Quark Drive: Attacker's {attacker_quark_boost.replace('_', ' ').title()} boosted (1.3x, 1.5x for Speed)")

        if defender_proto_boost:
            ability_notes.append(f"Protosynthesis: Defender's {defender_proto_boost.replace('_', ' ').title()} boosted (1.3x, 1.5x for Speed)")

        if defender_quark_boost:
            ability_notes.append(f"Quark Drive: Defender's {defender_quark_boost.replace('_', ' ').title()} boosted (1.3x, 1.5x for Speed)")

        if ability_notes:
            response["ability_effects"] = ability_notes

        # Build condensed summary with all key info at a glance
        def _format_evs(evs_dict: dict) -> str:
            """Format EVs as HP/Atk/Def/SpA/SpD/Spe string."""
            return f"{evs_dict.get('hp', 0)}/{evs_dict.get('attack', 0)}/{evs_dict.get('defense', 0)}/{evs_dict.get('special_attack', 0)}/{evs_dict.get('special_defense', 0)}/{evs_dict.get('speed', 0)}"

        def_evs_dict = {
            "hp": defender_hp_evs,
            "attack": defender_atk_evs,
            "defense": defender_def_evs,
            "special_attack": defender_spa_evs,
            "special_defense": defender_spd_evs,
            "speed": defender_spe_evs,
        }

        atk_tera_str = f" [Tera {attacker_tera_type.title()}]" if attacker_tera_type else ""
        def_tera_str = f" [Tera {defender_tera_type.title()}]" if defender_tera_type else ""

        # In Champions, show the SP allocation (e.g. "0/0/0/32/0/32 SP")
        # for both lines; mainline keeps the EV HP/Atk/Def/SpA/SpD/Spe form.
        if is_champions:
            atk_sp = attacker.sps.model_dump() if attacker.sps else {}
            def_sp = defender.sps.model_dump() if defender.sps else {}
            attacker_alloc_str = f"{_format_evs(atk_sp)} SP"
            defender_alloc_str = f"{_format_evs(def_sp)} SP"
        else:
            atk_evs_dict = attacker_spread_info.get("evs", {}) if attacker_spread_info else {
                "hp": attacker_hp_evs,
                "attack": attacker_atk_evs,
                "defense": attacker_def_evs,
                "special_attack": attacker_spa_evs,
                "special_defense": attacker_spd_evs,
                "speed": attacker_spe_evs,
            }
            attacker_alloc_str = _format_evs(atk_evs_dict)
            defender_alloc_str = _format_evs(def_evs_dict)

        response["condensed_summary"] = {
            "attacker_line": f"{attacker_name} ({attacker_nature.title()} {attacker_alloc_str}) @ {attacker_item or 'No item'} [{_display(attacker_ability or 'none')}]{atk_tera_str}",
            "defender_line": f"{defender_name} ({defender_nature.title()} {defender_alloc_str}) @ {defender_item or 'No item'} [{_display(defender_ability or 'none')}]{def_tera_str}",
            "move_line": f"{move_name} ({move.power} BP, {move.type.title()}, {move.category.value.title()})",
        }

        # Build summary table for clear display
        hp_remaining_min = max(0, result.defender_hp - result.max_damage)
        hp_remaining_max = max(0, result.defender_hp - result.min_damage)
        hp_remain_min_pct = round(hp_remaining_min / result.defender_hp * 100, 1)
        hp_remain_max_pct = round(hp_remaining_max / result.defender_hp * 100, 1)

        min_pct = round(result.min_damage / result.defender_hp * 100, 1)
        max_pct = round(result.max_damage / result.defender_hp * 100, 1)

        table_lines = [
            "| Metric           | Value                                      |",
            "|------------------|---------------------------------------------|",
            f"| Attacker         | {attacker_name} ({move_name})              |",
            f"| Defender         | {defender_name}                            |",
            f"| Damage Range     | {result.min_damage}-{result.max_damage} ({min_pct}-{max_pct}%) |",
            f"| HP Remaining     | {hp_remaining_min}-{hp_remaining_max} ({hp_remain_min_pct}-{hp_remain_max_pct}%) |",
            f"| KO Verdict       | {result.ko_chance}                         |",
        ]
        if attacker_item:
            table_lines.append(f"| Attacker Item    | {attacker_item}                            |")
        if defender_item:
            table_lines.append(f"| Defender Item    | {defender_item}                            |")

        response["summary_table"] = "\n".join(table_lines)

        # Build descriptive spread strings for analysis (Showdown format).
        # In Champions, read the real SP allocation (and label it "SP") so the
        # analysis text doesn't claim "0 SpA" for a Pokemon with SP invested.
        is_physical = move.category.value == "physical"
        stat_name = "Atk" if is_physical else "SpA"
        if is_champions:
            atk_sp = attacker.sps.model_dump() if attacker.sps else {}
            def_sp = defender.sps.model_dump() if defender.sps else {}
            relevant_atk_evs = atk_sp.get("attack", 0) if is_physical else atk_sp.get("special_attack", 0)
            stat_unit = " SP"
            def_hp_disp = def_sp.get("hp", 0)
            relevant_def_evs = def_sp.get("defense", 0) if is_physical else def_sp.get("special_defense", 0)
        else:
            relevant_atk_evs = attacker_atk_evs if is_physical else attacker_spa_evs
            stat_unit = ""
            def_hp_disp = defender_hp_evs
            relevant_def_evs = defender_def_evs if is_physical else defender_spd_evs

        # Get nature modifiers for attacker
        atk_nature_mod = get_nature_modifier(atk_nature, "attack")
        spa_nature_mod = get_nature_modifier(atk_nature, "special_attack")

        # Build attacker spread string (e.g., "252+ Atk Mystic Water")
        nature_boost = "+" if (is_physical and atk_nature_mod > 1.0) or (not is_physical and spa_nature_mod > 1.0) else ""
        nature_penalty = "-" if (is_physical and atk_nature_mod < 1.0) or (not is_physical and spa_nature_mod < 1.0) else ""
        nature_indicator = nature_boost or nature_penalty
        item_str = f" {attacker_item.replace('-', ' ').title()}" if attacker_item else ""
        attacker_spread_str = f"{relevant_atk_evs}{stat_unit}{nature_indicator} {stat_name}{item_str} {attacker_name}"

        # Build defender spread string (e.g., "Impish 132 HP / 196 Def")
        def_stat_name = "Def" if is_physical else "SpD"
        defender_spread_str = f"{defender_nature.title()} {def_hp_disp} HP{stat_unit} / {relevant_def_evs} {def_stat_name}{stat_unit} {defender_name}"

        response["analysis"] = f"{attacker_spread_str}'s {move_name} vs {defender_spread_str}: {min_pct}-{max_pct}% ({hp_remain_min_pct}-{hp_remain_max_pct}% remaining). {result.ko_chance}."

        # Chip-aware survival check: if defender_starting_hp_percent < 100,
        # compute survival against the reduced HP pool. Damage rolls don't
        # change — we just count how many rolls KO the chip-reduced HP.
        if 0 < defender_starting_hp_percent < 100:
            effective_hp = max(1, int(round(result.defender_hp * defender_starting_hp_percent / 100)))
            rolls = result.rolls or [result.min_damage] * 8 + [result.max_damage] * 8
            kos = sum(1 for r in rolls if r >= effective_hp)
            survives_n = len(rolls) - kos
            survival_pct = round(survives_n / len(rolls) * 100, 2) if rolls else 0.0

            if kos == 0:
                chip_verdict = (f"Survives every roll ({survival_pct}%) — defender at "
                                f"{defender_starting_hp_percent}% HP has {effective_hp} HP "
                                f"vs max {result.max_damage} damage.")
            elif kos == len(rolls):
                chip_verdict = (f"Guaranteed KO at {defender_starting_hp_percent}% starting HP — "
                                f"every roll ({result.min_damage}+) clears the {effective_hp} HP pool.")
            else:
                chip_verdict = (f"{survival_pct}% survival at {defender_starting_hp_percent}% "
                                f"starting HP ({survives_n}/{len(rolls)} rolls). "
                                f"Effective HP: {effective_hp}, damage range: "
                                f"{result.min_damage}-{result.max_damage}.")

            response["survival_after_chip"] = {
                "starting_hp_percent": defender_starting_hp_percent,
                "effective_hp": effective_hp,
                "survives_rolls": survives_n,
                "ko_rolls": kos,
                "total_rolls": len(rolls),
                "survival_percent": survival_pct,
                "verdict": chip_verdict,
            }

        # Add Showdown paste format for both Pokemon
        attacker.ability = attacker_ability
        defender.ability = defender_ability
        defender.item = defender_item
        response["attacker_showdown_paste"] = pokemon_build_to_showdown(attacker)
        response["defender_showdown_paste"] = pokemon_build_to_showdown(defender)

        response["format_system"] = "champions" if is_champions else "mainline"
        if _normalize_move(move.name or move_name) == "last-respects":
            response.update(last_respects_labels(attacker, defender, move, modifiers, result, fainted_allies))
        if champions_notices:
            response["champions_notices"] = champions_notices

        # data_source stays the full chaos _meta set above when Smogon sets were used.
        return apply_contract(
            response,
            headline=damage_headline(move.name or move_name, defender_name, result),
            spreads_used={"attacker": spread_label(attacker), "defender": spread_label(defender)},
            showdown_paste=response["attacker_showdown_paste"],
        )

    except Exception as e:
        error_str = str(e).lower()
        if "not found" in error_str or "404" in error_str:
            # Try to identify which Pokemon wasn't found
            suggestions = suggest_pokemon_name(attacker_name) or suggest_pokemon_name(defender_name)
            return pokemon_not_found_error(
                f"{attacker_name} or {defender_name}",
                suggestions if suggestions else None
            )
        return api_error("PokeAPI", str(e), is_retryable=True)


async def find_ko_evs(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    attacker_name: str,
    defender_name: str,
    move_name: str,
    attacker_nature: str = "modest",
    defender_nature: str = "calm",
    defender_hp_evs: int = 252,
    defender_def_evs: int = 0,
    target_ko_chance: float = 100.0,
    attacker_item: Optional[str] = None,
    attacker_ability: Optional[str] = None,
    defender_ability: Optional[str] = None,
    use_smogon_spreads: bool = True,
) -> dict[str, Any]:
    """Handler for the `find_ko_evs` tool. Find minimum offensive EVs needed to achieve a certain KO probability."""
    try:
        # Fetch data
        atk_base = await pokeapi.get_base_stats(attacker_name)
        def_base = await pokeapi.get_base_stats(defender_name)
        atk_types = await pokeapi.get_pokemon_types(attacker_name)
        def_types = await pokeapi.get_pokemon_types(defender_name)
        move = await pokeapi.get_move(move_name, user_name=attacker_name)

        # Resolve abilities (mega-form > Smogon > pokeapi). Stamping
        # attacker.ability lets the engine apply offensive ability
        # multipliers (Sheer Force, Tough Claws, Adaptability, Aerilate,
        # Iron Fist, Reckless, Sniper, Stakeout, Steely Spirit, Punk Rock,
        # Mega Launcher, Strong Jaw, Tinted Lens, Sand Force, Solar Power,
        # Hustle, Huge Power, Pure Power, Defeatist, etc.). Stamping
        # defender.ability lets the engine apply defensive resistances
        # (Multiscale, Ice Scales, Thick Fat, Fluffy, Filter/Solid Rock,
        # Levitate, Heatproof, type absorption, Wonder Guard, etc.).
        from vgc_mcp_core.tools.ability_helpers import resolve_ability
        attacker_ability, attacker_ability_source = await resolve_ability(
            attacker_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=attacker_ability, use_smogon=use_smogon_spreads,
        )
        defender_ability, defender_ability_source = await resolve_ability(
            defender_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=defender_ability, use_smogon=use_smogon_spreads,
        )
        atk_norm = (attacker_ability or "").lower().replace(" ", "-")
        sword_of_ruin = atk_norm == "sword-of-ruin"
        beads_of_ruin = atk_norm == "beads-of-ruin"

        # Parse natures
        atk_nature = Nature(attacker_nature.lower())
        def_nature = Nature(defender_nature.lower())

        # Champions (Reg MA) detection — when active the attacker sweeps Stat
        # Points (0-32) and calculate_ko_threshold returns 'sps_needed'.
        # Detect from the SUBJECT (the attacker being optimized), not the
        # opposing defender, so a Mega/Reg-MA opponent can't flip the format.
        is_champions = detect_champions_format(attacker_name)

        # Auto-fill signature items
        if attacker_item is None:
            from vgc_mcp_core.calc.items import get_signature_item
            sig_item = get_signature_item(attacker_name)
            if sig_item:
                attacker_item = sig_item

        # Create builds — abilities stamped so the engine auto-applies them.
        # The attacker's offensive allocation is what the threshold solver
        # sweeps, so it starts empty (EVSpread / StatPointSpread).
        if is_champions:
            attacker = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                champions=True,
                spread=StatPointSpread(),
                item=attacker_item,
                ability=attacker_ability,
            )
            defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                champions=True,
                spread=StatPointSpread(
                    hp=ev_to_sp(defender_hp_evs, round_mode="ceil"),
                    defense=ev_to_sp(defender_def_evs, round_mode="ceil") if move.category.value == "physical" else 0,
                    special_defense=ev_to_sp(defender_def_evs, round_mode="ceil") if move.category.value == "special" else 0,
                ),
                ability=defender_ability,
            )
        else:
            attacker = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                spread=EVSpread(),
                item=attacker_item,
                ability=attacker_ability,
            )

            defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                spread=EVSpread(
                    hp=defender_hp_evs,
                    defense=defender_def_evs if move.category.value == "physical" else 0,
                    special_defense=defender_def_evs if move.category.value == "special" else 0
                ),
                ability=defender_ability,
            )

        await attach_weights(pokeapi, [move.name], attacker, defender)

        # Create modifiers with Ruinous abilities + ability/item bridge
        modifiers = DamageModifiers.from_scenario(
            sword_of_ruin=sword_of_ruin,
            beads_of_ruin=beads_of_ruin,
            attacker_item=attacker_item,
            attacker_ability=attacker_ability,
        )

        result = calculate_ko_threshold(
            attacker, defender, move,
            modifiers=modifiers,
            target_ko_chance=target_ko_chance
        )

        # Unit label: Champions invests Stat Points (cap 32), mainline EVs.
        units_label = "Stat Points" if is_champions else "EVs"
        cap_text = "32 SP" if is_champions else "252 EVs"

        if result is None:
            table_lines = [
                "| Metric           | Value                                      |",
                "|------------------|---------------------------------------------|",
                f"| Attacker         | {attacker_name}                            |",
                f"| Defender         | {defender_name}                            |",
                f"| Move             | {move_name}                                |",
                f"| Target KO        | {target_ko_chance}%                        |",
                f"| Result           | Not achievable with {cap_text}             |",
            ]
            return {
                "attacker": attacker_name,
                "defender": defender_name,
                "move": move_name,
                "achievable": False,
                "message": f"Cannot achieve {target_ko_chance}% OHKO with {cap_text}. Consider items, Tera, or different move.",
                "summary_table": "\n".join(table_lines)
            }

        # Wave-1 calc returns 'sps_needed' for champions, 'evs_needed' otherwise.
        units_needed = result.get("sps_needed", result.get("evs_needed"))
        # calculate_ko_threshold's stat_name is the full canonical name.
        is_atk_stat = result["stat_name"] == "attack"
        short_stat = "Atk" if is_atk_stat else "SpA"

        # Build defender spread string
        is_physical = move.category.value == "physical"
        relevant_def_evs = defender_def_evs if is_physical else defender_def_evs
        def_stat_name = "Def" if is_physical else "SpD"
        defender_spread_str = f"{defender_nature.title()} {defender_hp_evs} HP / {relevant_def_evs} {def_stat_name} {defender_name}"

        # Build summary table
        table_lines = [
            "| Metric           | Value                                      |",
            "|------------------|---------------------------------------------|",
            f"| Attacker         | {attacker_name}                            |",
            f"| Defender         | {defender_spread_str}                      |",
            f"| Move             | {move_name}                                |",
            f"| Required {units_label:<9}| {units_needed} {short_stat} |",
            f"| Damage Range     | {result['damage_range']}                   |",
            f"| KO Chance        | {result['ko_chance']:.2f}%                 |",
        ]

        # Generate Showdown paste for attacker with the required allocation.
        if is_champions:
            ko_sps = StatPointSpread(
                attack=units_needed if is_atk_stat else 0,
                special_attack=0 if is_atk_stat else units_needed,
            )
            attacker_pokemon = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                champions=True,
                spread=ko_sps,
                ability=attacker_ability,
                item=attacker_item,
            )
        else:
            attacker_pokemon = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                spread=EVSpread(
                    attack=units_needed if is_atk_stat else 0,
                    special_attack=0 if is_atk_stat else units_needed,
                ),
                ability=attacker_ability,
                item=attacker_item,
            )
        attacker_showdown = pokemon_build_to_showdown(attacker_pokemon)

        response = {
            "attacker": attacker_name,
            "attacker_ability": attacker_ability.replace("-", " ").title() if attacker_ability else None,
            "attacker_ability_source": attacker_ability_source,
            "defender": defender_name,
            "defender_ability": defender_ability.replace("-", " ").title() if defender_ability else None,
            "defender_ability_source": defender_ability_source,
            "defender_spread": defender_spread_str,
            "move": move_name,
            "achievable": True,
            "stat": result["stat_name"],
            "units": units_label,
            "ko_chance": f"{result['ko_chance']:.2f}%",
            "damage_range": result["damage_range"],
            "attacker_showdown_paste": attacker_showdown,
            "summary_table": "\n".join(table_lines),
            "analysis": f"Need {units_needed} {short_stat} {units_label} to {result['ko_chance']:.0f}% OHKO {defender_spread_str} with {move_name}"
        }
        # Preserve the original unit-specific key (mainline) and add the SP key.
        if is_champions:
            response["sps_needed"] = units_needed
        else:
            response["evs_needed"] = units_needed
        return response

    except Exception as e:
        error_str = str(e).lower()
        if "not found" in error_str or "404" in error_str:
            suggestions = suggest_pokemon_name(attacker_name) or suggest_pokemon_name(defender_name)
            return pokemon_not_found_error(
                f"{attacker_name} or {defender_name}",
                suggestions if suggestions else None
            )
        return api_error("PokeAPI", str(e), is_retryable=True)


async def find_survival_evs(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    attacker_name: str,
    defender_name: str,
    move_name: str,
    attacker_nature: Optional[str] = None,
    attacker_evs: Optional[int | str] = None,
    attacker_item: Optional[str] = None,
    defender_nature: str = "calm",
    target_survival_chance: float = 93.75,
    use_smogon_spreads: bool = True,
    defender_ability: Optional[str] = None,
    attacker_ability: Optional[str] = None,
    apply_defender_intimidate: bool = True,
    intimidate_after_mega: bool = False,
) -> dict[str, Any]:
    """Handler for the `find_survival_evs` tool. Find minimum HP/Defense EVs needed to SURVIVE a specific attack."""
    try:
        # Fetch data
        atk_base = await pokeapi.get_base_stats(attacker_name)
        def_base = await pokeapi.get_base_stats(defender_name)
        atk_types = await pokeapi.get_pokemon_types(attacker_name)
        def_types = await pokeapi.get_pokemon_types(defender_name)
        move = await pokeapi.get_move(move_name, user_name=attacker_name)

        is_physical = move.category.value == "physical"

        # Champions (Reg MA) detection — defender invests Stat Points, and
        # calculate_bulk_threshold returns 'hp_sps'/'def_sps'. Detect from the
        # SUBJECT (the defender being optimized), not the attacking threat.
        is_champions = detect_champions_format(defender_name)
        attacker_sp_spread: Optional[StatPointSpread] = None

        # Track attacker spread info for output
        attacker_spread_info = {
            "pokemon": attacker_name,
            "source": "custom"
        }
        attacker_full_evs: dict[str, int] = {}
        # A slash string is the attacker's whole spread (SP-scale in Champions);
        # an int stays the offensive stat's investment.
        if isinstance(attacker_evs, str) and attacker_evs.strip().isdigit():
            attacker_evs = int(attacker_evs)
        explicit_spread = isinstance(attacker_evs, str)
        attacker_meta: Optional[dict[str, Any]] = None
        if isinstance(attacker_evs, str):
            try:
                if is_champions:
                    attacker_sp_spread = parse_sp_string(attacker_evs)
                    attacker_full_evs = attacker_sp_spread.model_dump()
                else:
                    attacker_full_evs = EVSpread(**parse_ev_string(attacker_evs)).model_dump()
            except ValueError as ve:
                return error_response(ErrorCodes.INVALID_PARAMETER, f"attacker_evs: {ve}")
            attacker_evs = attacker_full_evs["attack" if is_physical else "special_attack"]
        # User-supplied attacker_ability wins over Smogon auto-fetch.
        attacker_ability_name = attacker_ability

        # Auto-fetch Smogon spread if enabled and not fully specified
        if use_smogon_spreads and (attacker_nature is None or attacker_evs is None or attacker_item is None):
            atk_spread = await _shared_get_common_spread(smogon, attacker_name)
            if atk_spread:
                attacker_spread_info["source"] = "smogon"
                attacker_spread_info["usage_percent"] = atk_spread.get("usage", 0)
                attacker_meta = atk_spread.get("meta")
                # Add regulation info from Smogon data
                if smogon and smogon.current_regulation_from_data:
                    attacker_spread_info["regulation"] = f"Reg {smogon.current_regulation_from_data}"

                if attacker_nature is None:
                    attacker_nature = atk_spread["nature"]

                evs = atk_spread.get("evs", {})
                if not explicit_spread:
                    attacker_full_evs = evs
                if attacker_evs is None:
                    # Use the relevant offensive stat EVs
                    attacker_evs = evs.get("attack", 0) if is_physical else evs.get("special_attack", 0)

                # Champions: capture the attacker's Stat-Point allocation so
                # the threat's damage is computed on the real SP investment.
                if is_champions and not explicit_spread:
                    attacker_sp_spread = sps_from_smogon_spread(atk_spread)

                if attacker_item is None and atk_spread.get("item"):
                    attacker_item = _normalize_smogon_name(atk_spread["item"])
                    attacker_spread_info["item_usage_percent"] = atk_spread.get("item_usage", 0)

                if atk_spread.get("ability") and attacker_ability_name is None:
                    # Don't overwrite an explicit user override with Smogon
                    attacker_ability_name = atk_spread["ability"]
                    attacker_spread_info["ability_usage_percent"] = atk_spread.get("ability_usage", 0)

        # Set defaults if still None (use neutral nature to match "252 Atk" notation)
        attacker_nature = attacker_nature or "serious"
        attacker_evs = int(attacker_evs) if attacker_evs is not None else 252

        # Auto-detect Ruinous abilities from attacker
        sword_of_ruin = False
        beads_of_ruin = False
        atk_abilities = await pokeapi.get_pokemon_abilities(attacker_name)
        if atk_abilities:
            # Use Smogon ability if available, otherwise first ability
            ability_to_check = attacker_ability_name or atk_abilities[0]
            ability_normalized = ability_to_check.lower().replace(" ", "-")
            if attacker_ability_name is None:
                attacker_ability_name = ability_to_check
            if ability_normalized == "sword-of-ruin":
                sword_of_ruin = True
            elif ability_normalized == "beads-of-ruin":
                beads_of_ruin = True

        # Auto-fill signature items for Pokemon that require them
        if attacker_item is None:
            from vgc_mcp_core.calc.items import get_signature_item
            sig_item = get_signature_item(attacker_name)
            if sig_item:
                attacker_item = sig_item

        # Parse natures
        try:
            atk_nature = Nature(attacker_nature.lower())
        except ValueError:
            suggestions = suggest_nature(attacker_nature)
            return invalid_nature_error(attacker_nature, suggestions if suggestions else [n.value for n in Nature])

        def_nature = Nature(defender_nature.lower())

        # Build full EV spread for attacker display
        if not attacker_full_evs:
            attacker_full_evs = {
                "hp": 0,
                "attack": attacker_evs if is_physical else 0,
                "defense": 0,
                "special_attack": 0 if is_physical else attacker_evs,
                "special_defense": 0,
                "speed": 0
            }

        # Auto-detect Protosynthesis/Quark Drive from attacker ability + Booster Energy
        protosynthesis_boost = None
        quark_drive_boost = None
        if attacker_ability_name:
            ability_normalized = attacker_ability_name.lower().replace(" ", "-")
            if ability_normalized == "protosynthesis":
                if attacker_item and attacker_item.lower().replace(" ", "-") == "booster-energy":
                    # Calculate which stat gets boosted (highest non-HP stat, Speed priority when tied)
                    from vgc_mcp_core.calc.stats import calculate_speed, calculate_stat
                    stats = {
                        "attack": calculate_stat(atk_base.attack, 31, attacker_full_evs.get("attack", 0), 50, get_nature_modifier(atk_nature, "attack")),
                        "defense": calculate_stat(atk_base.defense, 31, attacker_full_evs.get("defense", 0), 50, get_nature_modifier(atk_nature, "defense")),
                        "special_attack": calculate_stat(atk_base.special_attack, 31, attacker_full_evs.get("special_attack", 0), 50, get_nature_modifier(atk_nature, "special_attack")),
                        "special_defense": calculate_stat(atk_base.special_defense, 31, attacker_full_evs.get("special_defense", 0), 50, get_nature_modifier(atk_nature, "special_defense")),
                        "speed": calculate_speed(atk_base.speed, 31, attacker_full_evs.get("speed", 0), 50, get_nature_modifier(atk_nature, "speed")),
                    }
                    # Speed takes priority when tied
                    max_value = max(stats.values())
                    tied_stats = [stat for stat, val in stats.items() if val == max_value]
                    protosynthesis_boost = "speed" if "speed" in tied_stats else tied_stats[0]
            elif ability_normalized == "quark-drive":
                if attacker_item and attacker_item.lower().replace(" ", "-") == "booster-energy":
                    from vgc_mcp_core.calc.stats import calculate_speed, calculate_stat
                    stats = {
                        "attack": calculate_stat(atk_base.attack, 31, attacker_full_evs.get("attack", 0), 50, get_nature_modifier(atk_nature, "attack")),
                        "defense": calculate_stat(atk_base.defense, 31, attacker_full_evs.get("defense", 0), 50, get_nature_modifier(atk_nature, "defense")),
                        "special_attack": calculate_stat(atk_base.special_attack, 31, attacker_full_evs.get("special_attack", 0), 50, get_nature_modifier(atk_nature, "special_attack")),
                        "special_defense": calculate_stat(atk_base.special_defense, 31, attacker_full_evs.get("special_defense", 0), 50, get_nature_modifier(atk_nature, "special_defense")),
                        "speed": calculate_speed(atk_base.speed, 31, attacker_full_evs.get("speed", 0), 50, get_nature_modifier(atk_nature, "speed")),
                    }
                    # Speed takes priority when tied
                    max_value = max(stats.values())
                    tied_stats = [stat for stat, val in stats.items() if val == max_value]
                    quark_drive_boost = "speed" if "speed" in tied_stats else tied_stats[0]

        # Auto-detect defender's ability so all defensive ability interactions
        # (Multiscale, Ice Scales, Thick Fat, Fluffy, Filter/Solid Rock, Heatproof,
        #  Levitate, Furry Coat, Prism Armor, Wonder Guard, type absorption like
        #  Flash Fire/Water Absorb/Volt Absorb/Sap Sipper/Storm Drain/Lightning
        #  Rod/Motor Drive/Dry Skin, etc.) flow through calculate_damage.
        from vgc_mcp_core.tools.ability_helpers import resolve_ability
        defender_ability, defender_ability_source = await resolve_ability(
            defender_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=defender_ability, use_smogon=use_smogon_spreads,
        )

        # Create builds — stamp abilities so the damage engine auto-applies
        # every offensive AND defensive ability interaction generically.
        # Champions builds use Stat Points; the defender starts empty so the
        # SP solver can sweep its allocation.
        if is_champions:
            if attacker_sp_spread is None:
                # No Champions Smogon spread — fall back to treating the
                # resolved offensive EV count as Stat Points (capped 32).
                attacker_sp_spread = StatPointSpread(
                    attack=ev_to_sp(attacker_evs, round_mode="floor") if is_physical else 0,
                    special_attack=0 if is_physical else ev_to_sp(attacker_evs, round_mode="floor"),
                )
            attacker = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                champions=True,
                spread=attacker_sp_spread,
                item=attacker_item,
                ability=attacker_ability_name,
            )
            defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                champions=True,
                spread=StatPointSpread(),
                ability=defender_ability,
            )
        else:
            attacker = build_pokemon(
                name=attacker_name,
                base_stats=atk_base,
                types=atk_types,
                nature=atk_nature,
                spread=EVSpread(
                    hp=attacker_full_evs.get("hp", 0),
                    attack=attacker_full_evs.get("attack", attacker_evs if is_physical else 0),
                    defense=attacker_full_evs.get("defense", 0),
                    special_attack=attacker_full_evs.get("special_attack", 0 if is_physical else attacker_evs),
                    special_defense=attacker_full_evs.get("special_defense", 0),
                    speed=attacker_full_evs.get("speed", 0)
                ),
                item=attacker_item,
                ability=attacker_ability_name,
            )

            defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                spread=EVSpread(),
                ability=defender_ability,
            )

        from vgc_mcp_core.tools.ability_helpers import compute_intimidate_attack_stage
        attack_stage, intimidate_note = compute_intimidate_attack_stage(
            defender_ability=defender_ability,
            attacker_ability=attacker_ability_name,
            attacker_item=attacker_item,
            attacker_name=attacker_name,
            is_physical=is_physical,
            apply=apply_defender_intimidate,
            after_mega=intimidate_after_mega,
        )

        await attach_weights(pokeapi, [move.name], attacker, defender)

        # Create modifiers with Ruinous abilities, item, Paradox boosts, and Intimidate
        modifiers = DamageModifiers.from_scenario(
            sword_of_ruin=sword_of_ruin,
            beads_of_ruin=beads_of_ruin,
            attacker_item=attacker_item,
            attacker_ability=attacker_ability_name,
            protosynthesis_boost=protosynthesis_boost,
            quark_drive_boost=quark_drive_boost,
            attack_stage=attack_stage,
        )

        result = calculate_bulk_threshold(
            attacker, defender, move,
            modifiers=modifiers,
            target_survival_chance=target_survival_chance
        )

        # Build attacker spread display strings
        ev_parts = []
        for stat, abbrev in [("hp", "HP"), ("attack", "Atk"), ("defense", "Def"),
                              ("special_attack", "SpA"), ("special_defense", "SpD"), ("speed", "Spe")]:
            ev_val = attacker_full_evs.get(stat, 0)
            if ev_val > 0:
                ev_parts.append(f"{ev_val} {abbrev}")
        ev_string = " / ".join(ev_parts) if ev_parts else "0 EVs"

        attacker_spread_info["nature"] = attacker_nature.title()
        attacker_spread_info["evs"] = attacker_full_evs
        attacker_spread_info["ev_string"] = ev_string
        attacker_spread_info["item"] = attacker_item.replace("-", " ").title() if attacker_item else None
        attacker_spread_info["ability"] = attacker_ability_name.replace("-", " ").title() if attacker_ability_name else None

        # Build short attacker spread string for display
        attacker_spread_str = f"{attacker_nature.title()} {ev_string}"
        if attacker_item:
            attacker_spread_str += f" @ {attacker_item.replace('-', ' ').title()}"

        if result is None:
            table_lines = [
                "| Metric           | Value                                      |",
                "|------------------|---------------------------------------------|",
                f"| Attacker         | {attacker_name}                            |",
                f"| Attacker Nature  | {attacker_nature.title()}                  |",
                f"| Attacker Spread  | {ev_string}                                |",
                f"| Attacker Item    | {attacker_item.replace('-', ' ').title() if attacker_item else 'None'} |",
                f"| Move             | {move_name}                                |",
                f"| Defender         | {defender_name}                            |",
                f"| Defender Ability | {defender_ability.replace('-', ' ').title() if defender_ability else 'Unknown'} |",
                f"| Target Survival  | {target_survival_chance}%                  |",
                "| Result           | Not achievable with max investment         |",
            ]
            if intimidate_note:
                table_lines.append(f"| Intimidate       | {intimidate_note}                          |")
            return apply_contract({
                "attacker": attacker_name,
                # Top-level attacker info for LLM visibility
                "attacker_item": attacker_item.replace("-", " ").title() if attacker_item else "None",
                "attacker_nature": attacker_nature.title(),
                "attacker_ev_spread": ev_string,
                "attacker_ability": attacker_ability_name.replace("-", " ").title() if attacker_ability_name else None,
                "attacker_spread": attacker_spread_info,
                "defender": defender_name,
                "defender_ability": defender_ability.replace("-", " ").title() if defender_ability else None,
                "intimidate_applied": intimidate_note is not None and attack_stage != 0,
                "intimidate_note": intimidate_note,
                "move": move_name,
                "achievable": False,
                "message": "Cannot survive this attack with max investment. Consider items, Tera typing, or screens.",
                "summary_table": "\n".join(table_lines)
            },
                headline=(
                    f"No, {_display(defender_name)} can't survive {_display(attacker_name)}'s "
                    f"{_display(move_name)} even with max bulk"
                ),
                spreads_used={"attacker": spread_label(attacker), "defender": spread_label(defender)},
                data_source=data_source_from_meta(attacker_meta),
            )

        # Normalize the solver result into format-agnostic locals. Wave-1's
        # calculate_bulk_threshold returns 'hp_sps'/'def_sps' for champions
        # defenders, 'hp_evs'/'def_evs' for mainline. Mainline output is kept
        # byte-for-byte: it still labels with the raw calc def_stat_name + "EVs".
        if is_champions:
            hp_units = result["hp_sps"]
            def_units = result["def_sps"]
            units_label = "Stat Points"
            units_short = "SP"
            # Champions uses the canonical short label for clarity.
            def_stat_table_label = "Def" if result["def_stat_name"] == "defense" else "SpD"
        else:
            hp_units = result["hp_evs"]
            def_units = result["def_evs"]
            units_label = "EVs"
            units_short = "EVs"
            def_stat_table_label = result["def_stat_name"]

        # Build summary table with full attacker info
        total_units = hp_units + def_units
        table_lines = [
            "| Metric           | Value                                      |",
            "|------------------|---------------------------------------------|",
            f"| Attacker         | {attacker_name}                            |",
            f"| Attacker Nature  | {attacker_nature.title()}                  |",
            f"| Attacker Spread  | {ev_string}                                |",
            f"| Attacker Item    | {attacker_item.replace('-', ' ').title() if attacker_item else 'None'} |",
            f"| Attacker Ability | {attacker_ability_name.replace('-', ' ').title() if attacker_ability_name else 'Unknown'} |",
            f"| Move             | {move_name}                                |",
            f"| Your Pokemon     | {defender_name}                            |",
            f"| HP {units_short} Needed    | {hp_units}                         |",
            f"| {def_stat_table_label} {units_short} Needed   | {def_units}                         |",
            f"| Total {units_short}        | {total_units}                                |",
            f"| Damage Range     | {result['damage_range']}                   |",
            f"| Survival Rate    | {result['survival_chance']:.2f}%           |",
        ]

        # Add source info if from Smogon
        if attacker_spread_info["source"] == "smogon":
            usage = attacker_spread_info.get("usage_percent", 0)
            reg = attacker_spread_info.get("regulation", "")
            reg_str = f" [{reg}]" if reg else ""
            table_lines.append(f"| Spread Source    | Smogon ({usage:.1f}% usage){reg_str}        |")

        # Surface defender ability + Intimidate handling
        if defender_ability:
            table_lines.append(
                f"| Defender Ability | {defender_ability.replace('-', ' ').title()}                  |"
            )
        if intimidate_note:
            table_lines.append(f"| Intimidate       | {intimidate_note}                          |")

        # Build analysis string with explicit attacker and defender info.
        item_str = f" with {attacker_item.replace('-', ' ').title()}" if attacker_item else ""

        # Recommended defender export. Champions builds emit a StatPointSpread
        # ('SPs:' paste); mainline keeps the EVSpread path byte-for-byte.
        is_def_physical = result["def_stat_name"] == "defense"
        if is_champions:
            defender_ev_str = f"{hp_units} HP / {def_units} {def_stat_table_label} SP"
            recommended_defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                champions=True,
                spread=StatPointSpread(
                    hp=hp_units,
                    defense=def_units if is_def_physical else 0,
                    special_defense=0 if is_def_physical else def_units,
                ),
                ability=defender.ability,
                item=defender.item,
                tera_type=defender.tera_type,
            )
        else:
            defender_ev_str = f"{result['hp_evs']} HP / {result['def_evs']} {result['def_stat_name']}"
            defender_evs_dict = {
                "hp": result["hp_evs"],
                "defense": result["def_evs"] if is_def_physical else 0,
                "special_defense": 0 if is_def_physical else result["def_evs"],
            }
            recommended_defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature,
                spread=EVSpread(**defender_evs_dict),
                ability=defender.ability,
                item=defender.item,
                tera_type=defender.tera_type,
            )
        defender_showdown_paste = pokemon_build_to_showdown(recommended_defender)

        response = {
            "attacker": attacker_name,
            # Top-level attacker info for LLM visibility
            "attacker_item": attacker_item.replace("-", " ").title() if attacker_item else "None",
            "attacker_nature": attacker_nature.title(),
            "attacker_ev_spread": ev_string,
            "attacker_ability": attacker_ability_name.replace("-", " ").title() if attacker_ability_name else None,
            "attacker_spread": attacker_spread_info,
            "defender": defender_name,
            # Top-level defender info for LLM visibility
            "defender_nature": defender_nature.title(),
            "defender_ability": defender_ability.replace("-", " ").title() if defender_ability else None,
            "defender_ability_source": defender_ability_source,
            "defender_recommended_spread": defender_ev_str,
            "defender_showdown_paste": defender_showdown_paste,
            "intimidate_applied": intimidate_note is not None and attack_stage != 0,
            "intimidate_note": intimidate_note,
            "move": move_name,
            "achievable": True,
            "def_stat": result["def_stat_name"],
            "units": units_label,
            "survival_chance": f"{result['survival_chance']:.2f}%",
            "damage_range": result["damage_range"],
            "summary_table": "\n".join(table_lines),
            "analysis": (
                f"{defender_name} needs {defender_ev_str} EVs ({defender_nature.title()}) to survive {move_name} from "
                f"{attacker_nature.title()} {ev_string}{item_str} {attacker_name} — takes {result['damage_range']} "
                f"({result['survival_chance']:.1f}% survival = {int(result['survival_chance'] * 16 / 100)}/16 rolls). "
                f"{'This is the MINIMUM EVs to survive max damage roll.' if result['survival_chance'] < 95 else 'Guaranteed survival against all damage rolls.'}"
            ) if not is_champions else (
                f"{defender_name} needs {defender_ev_str} ({defender_nature.title()}) to survive {move_name} from "
                f"{attacker_nature.title()} {ev_string}{item_str} {attacker_name} — takes {result['damage_range']} "
                f"({result['survival_chance']:.1f}% survival = {int(result['survival_chance'] * 16 / 100)}/16 rolls). "
                f"{'This is the MINIMUM Stat Points to survive max damage roll.' if result['survival_chance'] < 95 else 'Guaranteed survival against all damage rolls.'}"
            )
        }
        # Preserve original mainline unit-specific keys; add SP keys for champions.
        if is_champions:
            response["hp_sps_needed"] = hp_units
            response["def_sps_needed"] = def_units
        else:
            response["hp_evs_needed"] = hp_units
            response["def_evs_needed"] = def_units

        # Add regulation to top-level response for visibility
        if attacker_spread_info.get("regulation"):
            response["data_from"] = attacker_spread_info["regulation"]

        bulk_label = "Def" if is_def_physical else "SpD"
        unit = "SP" if is_champions else "EVs"
        return apply_contract(
            response,
            headline=(
                f"{_display(defender_name)} needs {hp_units} HP / {def_units} {bulk_label} {unit} "
                f"({defender_nature.title()}) to survive {_display(attacker_name)}'s "
                f"{_display(move_name)} ({result['survival_chance']:.1f}% of rolls)"
            ),
            spreads_used={"attacker": spread_label(attacker), "defender": spread_label(recommended_defender)},
            data_source=data_source_from_meta(attacker_meta),
            showdown_paste=defender_showdown_paste,
        )

    except Exception as e:
        error_str = str(e).lower()
        if "not found" in error_str or "404" in error_str:
            suggestions = suggest_pokemon_name(attacker_name) or suggest_pokemon_name(defender_name)
            return pokemon_not_found_error(
                f"{attacker_name} or {defender_name}",
                suggestions if suggestions else None
            )
        return api_error("PokeAPI", str(e), is_retryable=True)


async def survive_multiple_hits(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    attacker_name: str,
    defender_name: str,
    move_name: str,
    num_hits: int = 2,
    attacker_nature: Optional[str] = None,
    attacker_atk_evs: Optional[int] = None,
    attacker_spa_evs: Optional[int] = None,
    defender_nature: Optional[str] = None,
    defender_hp_evs: Optional[int] = None,
    defender_def_evs: Optional[int] = None,
    defender_spd_evs: Optional[int] = None,
    use_smogon_spreads: bool = True,
    attacker_attack_stage: int = 0,
    defender_defense_stage: int = 0,
    weather: Optional[str] = None,
    terrain: Optional[str] = None,
    attacker_item: Optional[str] = None,
    attacker_ability: Optional[str] = None,
    defender_ability: Optional[str] = None,
    apply_defender_intimidate: bool = True,
    intimidate_after_mega: bool = False,
    reflect: bool = False,
    light_screen: bool = False,
    aurora_veil: bool = False,
    friend_guard: bool = False,
) -> dict[str, Any]:
    """Handler for the `survive_multiple_hits` tool. Calculate if a Pokemon can survive multiple hits of an attack."""
    try:
        # Fetch Pokemon data
        atk_base = await pokeapi.get_base_stats(attacker_name)
        def_base = await pokeapi.get_base_stats(defender_name)
        atk_types = await pokeapi.get_pokemon_types(attacker_name)
        def_types = await pokeapi.get_pokemon_types(defender_name)
        move = await pokeapi.get_move(move_name, user_name=attacker_name)

        # Auto-fetch Smogon spreads if enabled
        if use_smogon_spreads:
            if attacker_nature is None or attacker_atk_evs is None or attacker_spa_evs is None:
                atk_spread = await _shared_get_common_spread(smogon, attacker_name)
                if atk_spread:
                    if attacker_nature is None:
                        attacker_nature = atk_spread["nature"]
                    evs = atk_spread.get("evs", {})
                    if attacker_atk_evs is None:
                        attacker_atk_evs = evs.get("attack", 0)
                    if attacker_spa_evs is None:
                        attacker_spa_evs = evs.get("special_attack", 0)
                    if attacker_item is None and atk_spread.get("item"):
                        attacker_item = _normalize_smogon_name(atk_spread["item"])

            if defender_nature is None or defender_hp_evs is None or defender_def_evs is None or defender_spd_evs is None:
                def_spread = await _shared_get_common_spread(smogon, defender_name)
                if def_spread:
                    if defender_nature is None:
                        defender_nature = def_spread["nature"]
                    evs = def_spread.get("evs", {})
                    if defender_hp_evs is None:
                        defender_hp_evs = evs.get("hp", 0)
                    if defender_def_evs is None:
                        defender_def_evs = evs.get("defense", 0)
                    if defender_spd_evs is None:
                        defender_spd_evs = evs.get("special_defense", 0)

        # Set defaults (use neutral nature to match "252 Atk" notation)
        attacker_nature = attacker_nature or "serious"
        attacker_atk_evs = attacker_atk_evs if attacker_atk_evs is not None else 252
        attacker_spa_evs = attacker_spa_evs if attacker_spa_evs is not None else 0
        defender_nature = defender_nature or "serious"
        defender_hp_evs = defender_hp_evs if defender_hp_evs is not None else 0
        defender_def_evs = defender_def_evs if defender_def_evs is not None else 0
        defender_spd_evs = defender_spd_evs if defender_spd_evs is not None else 0

        # Auto-fill signature items for Pokemon that require them
        if attacker_item is None:
            from vgc_mcp_core.calc.items import get_signature_item
            sig_item = get_signature_item(attacker_name)
            if sig_item:
                attacker_item = sig_item

        # Parse natures
        try:
            atk_nature = Nature(attacker_nature.lower())
        except ValueError:
            suggestions = suggest_nature(attacker_nature)
            return invalid_nature_error(attacker_nature, suggestions if suggestions else [n.value for n in Nature])

        try:
            def_nature = Nature(defender_nature.lower())
        except ValueError:
            suggestions = suggest_nature(defender_nature)
            return invalid_nature_error(defender_nature, suggestions if suggestions else [n.value for n in Nature])

        is_physical = move.category.value == "physical"

        # Resolve abilities so all offensive/defensive ability interactions
        # (Sheer Force, Tough Claws, Adaptability, Multiscale, Ice Scales,
        # Thick Fat, Filter, Levitate, Flash Fire, etc.) flow through the
        # damage engine. Intimidate is computed as a stage event below.
        from vgc_mcp_core.tools.ability_helpers import (
            compute_intimidate_attack_stage,
            resolve_ability,
        )
        attacker_ability, attacker_ability_source = await resolve_ability(
            attacker_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=attacker_ability, use_smogon=use_smogon_spreads,
        )
        defender_ability, defender_ability_source = await resolve_ability(
            defender_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=defender_ability, use_smogon=use_smogon_spreads,
        )
        intimidate_stage, intimidate_note = compute_intimidate_attack_stage(
            defender_ability=defender_ability,
            attacker_ability=attacker_ability,
            attacker_item=attacker_item,
            attacker_name=attacker_name,
            is_physical=is_physical,
            apply=apply_defender_intimidate,
            after_mega=intimidate_after_mega,
        )

        # Create builds — stamp abilities so the engine auto-applies them.
        attacker = build_pokemon(
            name=attacker_name,
            base_stats=atk_base,
            types=atk_types,
            nature=atk_nature,
            spread=EVSpread(attack=attacker_atk_evs, special_attack=attacker_spa_evs),
            item=attacker_item,
            ability=attacker_ability,
        )

        defender = build_pokemon(
            name=defender_name,
            base_stats=def_base,
            types=def_types,
            nature=def_nature,
            spread=EVSpread(hp=defender_hp_evs, defense=defender_def_evs, special_defense=defender_spd_evs),
            ability=defender_ability,
        )

        # Set up modifiers with attack stage (caller-supplied stage stacks
        # with defender Intimidate's auto-detected -1).
        effective_attack_stage = attacker_attack_stage + (intimidate_stage if is_physical else 0)
        effective_spa_stage = attacker_attack_stage if not is_physical else 0
        modifiers = DamageModifiers.from_scenario(
            weather=weather,
            terrain=terrain,
            attacker_item=attacker_item,
            attacker_ability=attacker_ability,
            reflect_up=reflect,
            light_screen_up=light_screen,
            aurora_veil_up=aurora_veil,
            friend_guard=friend_guard,
            attack_stage=effective_attack_stage if is_physical else 0,
            special_attack_stage=effective_spa_stage,
            defense_stage=defender_defense_stage if is_physical else 0,
            special_defense_stage=defender_defense_stage if not is_physical else 0,
        )

        # Calculate single hit damage
        result = calculate_damage(attacker, defender, move, modifiers)

        # Calculate multi-hit survival
        min_per_hit = result.min_damage
        max_per_hit = result.max_damage
        defender_hp = result.defender_hp

        total_min = min_per_hit * num_hits
        total_max = max_per_hit * num_hits

        min_percent_per_hit = (min_per_hit / defender_hp) * 100
        max_percent_per_hit = (max_per_hit / defender_hp) * 100
        total_min_percent = (total_min / defender_hp) * 100
        total_max_percent = (total_max / defender_hp) * 100

        survives_guaranteed = total_max < defender_hp
        survives_possible = total_min < defender_hp

        # Calculate exact survival probability
        survival_scenarios = 0
        total_scenarios = 16 ** num_hits

        if num_hits <= 3:
            from itertools import product
            for roll_combo in product(result.rolls, repeat=num_hits):
                if sum(roll_combo) < defender_hp:
                    survival_scenarios += 1
            survival_chance = (survival_scenarios / total_scenarios) * 100
        else:
            avg_damage = sum(result.rolls) / len(result.rolls)
            total_avg = avg_damage * num_hits
            survival_chance = 100.0 if total_avg < defender_hp else 0.0

        # Calculate HP remaining
        hp_remaining_min = max(0, defender_hp - total_max)
        hp_remaining_max = max(0, defender_hp - total_min)
        hp_remain_min_pct = round(hp_remaining_min / defender_hp * 100, 1)
        hp_remain_max_pct = round(hp_remaining_max / defender_hp * 100, 1)

        verdict_str = "SURVIVES" if survives_guaranteed else ("MIGHT SURVIVE" if survives_possible else "FAINTS")

        # Build summary table
        table_lines = [
            "| Metric           | Value                                      |",
            "|------------------|---------------------------------------------|",
            f"| Attacker         | {attacker_name}                            |",
            f"| Defender         | {defender_name}                            |",
            f"| Move             | {move_name} x{num_hits}                    |",
            f"| Per Hit          | {min_per_hit}-{max_per_hit} ({format_percent(min_percent_per_hit)}-{format_percent(max_percent_per_hit)}%) |",
            f"| Total Damage     | {total_min}-{total_max} ({format_percent(total_min_percent)}-{format_percent(total_max_percent)}%) |",
            f"| HP Remaining     | {hp_remaining_min}-{hp_remaining_max} ({hp_remain_min_pct}-{hp_remain_max_pct}%) |",
            f"| Survival Chance  | {survival_chance:.2f}%                     |",
            f"| Verdict          | {verdict_str}                              |",
        ]

        # Build analysis prose with spread details (Showdown format)
        survival_word = "survives" if survives_guaranteed else ("may survive" if survives_possible else "does not survive")
        is_physical = move.category.value == "physical"
        relevant_atk_evs = attacker_atk_evs if is_physical else attacker_spa_evs
        stat_name = "Atk" if is_physical else "SpA"

        # Get nature modifiers for attacker
        atk_nature_mod = get_nature_modifier(atk_nature, "attack")
        spa_nature_mod = get_nature_modifier(atk_nature, "special_attack")

        # Build attacker spread string (e.g., "252+ Atk Mystic Water")
        nature_boost = "+" if (is_physical and atk_nature_mod > 1.0) or (not is_physical and spa_nature_mod > 1.0) else ""
        nature_penalty = "-" if (is_physical and atk_nature_mod < 1.0) or (not is_physical and spa_nature_mod < 1.0) else ""
        nature_indicator = nature_boost or nature_penalty
        item_str = f" {attacker_item.replace('-', ' ').title()}" if attacker_item else ""
        attacker_spread_str = f"{relevant_atk_evs}{nature_indicator} {stat_name}{item_str} {attacker_name}"

        # Build defender spread string (e.g., "Impish 132 HP / 196 Def")
        relevant_def_evs = defender_def_evs if is_physical else defender_spd_evs
        def_stat_name = "Def" if is_physical else "SpD"
        defender_spread_str = f"{defender_nature.title()} {defender_hp_evs} HP / {relevant_def_evs} {def_stat_name} {defender_name}"

        analysis_str = f"{defender_spread_str} {survival_word} {num_hits}x {attacker_spread_str}'s {move_name} — takes {total_min_percent:.0f}-{total_max_percent:.0f}% total, left at {hp_remain_min_pct}-{hp_remain_max_pct}% HP"

        response = {
            "attacker": attacker_name,
            "defender": defender_name,
            "move": move_name,
            "num_hits": num_hits,
            "defender_hp": defender_hp,
            "per_hit": {
                "min_damage": min_per_hit,
                "max_damage": max_per_hit,
                "min_percent": f"{format_percent(min_percent_per_hit)}%",
                "max_percent": f"{format_percent(max_percent_per_hit)}%"
            },
            "total_damage": {
                "min": total_min,
                "max": total_max,
                "min_percent": f"{format_percent(total_min_percent)}%",
                "max_percent": f"{format_percent(total_max_percent)}%"
            },
            "hp_remaining": {
                "min": hp_remaining_min,
                "max": hp_remaining_max,
                "min_percent": f"{hp_remain_min_pct}%",
                "max_percent": f"{hp_remain_max_pct}%"
            },
            "survives_guaranteed": survives_guaranteed,
            "survives_possible": survives_possible,
            "survival_chance": f"{survival_chance:.2f}%",
            "verdict": verdict_str,
            "attacker_spread": {
                "nature": attacker_nature,
                "attack_evs": attacker_atk_evs,
                "spa_evs": attacker_spa_evs,
                "attack_stage": attacker_attack_stage
            },
            "attacker_ability": attacker_ability.replace("-", " ").title() if attacker_ability else None,
            "attacker_ability_source": attacker_ability_source,
            "defender_spread": {
                "nature": defender_nature,
                "hp_evs": defender_hp_evs,
                "def_evs": defender_def_evs,
                "spd_evs": defender_spd_evs
            },
            "defender_ability": defender_ability.replace("-", " ").title() if defender_ability else None,
            "defender_ability_source": defender_ability_source,
            "intimidate_applied": intimidate_note is not None and intimidate_stage != 0,
            "intimidate_note": intimidate_note,
            "summary_table": "\n".join(table_lines),
            "analysis": analysis_str
        }

        notes = []
        if attacker_attack_stage == -1:
            notes.append("Caller-supplied attacker_attack_stage=-1")
        elif attacker_attack_stage < 0:
            notes.append(f"Caller-supplied attacker_attack_stage={attacker_attack_stage}")
        if intimidate_note:
            notes.append(intimidate_note)
        if notes:
            response["notes"] = notes

        return response

    except Exception as e:
        error_str = str(e).lower()
        if "not found" in error_str or "404" in error_str:
            suggestions = suggest_pokemon_name(attacker_name) or suggest_pokemon_name(defender_name)
            return pokemon_not_found_error(
                f"{attacker_name} or {defender_name}",
                suggestions if suggestions else None
            )
        return api_error("PokeAPI", str(e), is_retryable=True)


async def find_bulk_to_survive_hits(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    attacker_name: str,
    defender_name: str,
    move_name: str,
    num_hits: int = 2,
    attacker_nature: str = "adamant",
    attacker_evs: int | str = 252,
    defender_nature: str = "impish",
    attacker_attack_stage: int = 0,
    defender_defense_stage: int = 0,
    reflect: bool = False,
    light_screen: bool = False,
    aurora_veil: bool = False,
    friend_guard: bool = False,
    attacker_item: Optional[str] = None,
    attacker_ability: Optional[str] = None,
    defender_ability: Optional[str] = None,
    apply_defender_intimidate: bool = True,
    intimidate_after_mega: bool = False,
    use_smogon_spreads: bool = True,
) -> dict[str, Any]:
    """Handler for the `find_bulk_to_survive_hits` tool. Find minimum HP/Def EVs to survive multiple hits of an attack."""
    try:
        atk_base = await pokeapi.get_base_stats(attacker_name)
        def_base = await pokeapi.get_base_stats(defender_name)
        atk_types = await pokeapi.get_pokemon_types(attacker_name)
        def_types = await pokeapi.get_pokemon_types(defender_name)
        move = await pokeapi.get_move(move_name, user_name=attacker_name)

        atk_nature = Nature(attacker_nature.lower())
        def_nature_parsed = Nature(defender_nature.lower())
        is_physical = move.category.value == "physical"

        # Resolve abilities so offensive (Sheer Force, Tough Claws,
        # Adaptability, Aerilate, etc.) AND defensive (Multiscale, Ice
        # Scales, Thick Fat, Fluffy, Filter, Levitate, type absorption)
        # interactions all flow through calculate_damage.
        from vgc_mcp_core.tools.ability_helpers import (
            compute_intimidate_attack_stage,
            resolve_ability,
        )
        attacker_ability, attacker_ability_source = await resolve_ability(
            attacker_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=attacker_ability, use_smogon=use_smogon_spreads,
        )
        defender_ability, defender_ability_source = await resolve_ability(
            defender_name, pokeapi=pokeapi, smogon_client=smogon,
            user_override=defender_ability, use_smogon=use_smogon_spreads,
        )
        intimidate_stage, intimidate_note = compute_intimidate_attack_stage(
            defender_ability=defender_ability,
            attacker_ability=attacker_ability,
            attacker_item=attacker_item,
            attacker_name=attacker_name,
            is_physical=is_physical,
            apply=apply_defender_intimidate,
            after_mega=intimidate_after_mega,
        )

        # Auto-fill signature items if needed.
        if attacker_item is None:
            from vgc_mcp_core.calc.items import get_signature_item
            sig_item = get_signature_item(attacker_name)
            if sig_item:
                attacker_item = sig_item

        # A slash string is the attacker's whole EV spread; an int is the
        # offensive stat's EVs.
        if isinstance(attacker_evs, str) and attacker_evs.strip().isdigit():
            attacker_evs = int(attacker_evs)
        if isinstance(attacker_evs, str):
            try:
                attacker_spread = EVSpread(**parse_ev_string(attacker_evs))
            except ValueError as ve:
                return error_response(ErrorCodes.INVALID_PARAMETER, f"attacker_evs: {ve}")
            attacker_evs = attacker_spread.attack if is_physical else attacker_spread.special_attack
        else:
            attacker_spread = EVSpread(
                attack=attacker_evs if is_physical else 0,
                special_attack=0 if is_physical else attacker_evs
            )
        attacker = build_pokemon(
            name=attacker_name,
            base_stats=atk_base,
            types=atk_types,
            nature=atk_nature,
            spread=attacker_spread,
            item=attacker_item,
            ability=attacker_ability,
        )

        effective_attack_stage = attacker_attack_stage + (intimidate_stage if is_physical else 0)

        best_spread = None
        min_total_evs = 999

        for hp_ev in range(0, 256, 4):
            for def_ev in range(0, 256, 4):
                if hp_ev + def_ev > 508:
                    continue

                test_evs = EVSpread(hp=hp_ev)
                if is_physical:
                    test_evs.defense = def_ev
                else:
                    test_evs.special_defense = def_ev

                defender = build_pokemon(
                    name=defender_name,
                    base_stats=def_base,
                    types=def_types,
                    nature=def_nature_parsed,
                    spread=test_evs,
                    ability=defender_ability,
                )

                modifiers = DamageModifiers.from_scenario(
                    attack_stage=effective_attack_stage if is_physical else 0,
                    special_attack_stage=attacker_attack_stage if not is_physical else 0,
                    defense_stage=defender_defense_stage if is_physical else 0,
                    special_defense_stage=defender_defense_stage if not is_physical else 0,
                    reflect_up=reflect,
                    light_screen_up=light_screen,
                    aurora_veil_up=aurora_veil,
                    friend_guard=friend_guard,
                    attacker_item=attacker_item,
                    attacker_ability=attacker_ability,
                )

                result = calculate_damage(attacker, defender, move, modifiers)
                total_max = result.max_damage * num_hits

                if total_max < result.defender_hp:
                    total_evs = hp_ev + def_ev
                    if total_evs < min_total_evs:
                        min_total_evs = total_evs
                        best_spread = {
                            "hp_evs": hp_ev,
                            "def_evs": def_ev,
                            "total_evs": total_evs,
                            "defender_hp": result.defender_hp,
                            "per_hit_max": result.max_damage,
                            "total_max": total_max,
                            "remaining_hp": result.defender_hp - total_max
                        }
                        break

        if best_spread is None:
            max_defender = build_pokemon(
                name=defender_name,
                base_stats=def_base,
                types=def_types,
                nature=def_nature_parsed,
                spread=EVSpread(hp=252, defense=252 if is_physical else 0, special_defense=0 if is_physical else 252),
                ability=defender_ability,
            )
            modifiers = DamageModifiers.from_scenario(
                attack_stage=effective_attack_stage if is_physical else 0,
                special_attack_stage=attacker_attack_stage if not is_physical else 0,
                defense_stage=defender_defense_stage if is_physical else 0,
                special_defense_stage=defender_defense_stage if not is_physical else 0,
                reflect_up=reflect,
                light_screen_up=light_screen,
                aurora_veil_up=aurora_veil,
                friend_guard=friend_guard,
                attacker_item=attacker_item,
                attacker_ability=attacker_ability,
            )
            result = calculate_damage(attacker, max_defender, move, modifiers)
            total_max = result.max_damage * num_hits

            # Build summary table for failure case
            def_stat_name = "Def" if is_physical else "SpD"
            table_lines = [
                "| Metric           | Value                                      |",
                "|------------------|---------------------------------------------|",
                f"| Threat           | {attacker_name}'s {move_name} x{num_hits}  |",
                f"| Defender         | {defender_name}                            |",
                f"| Max Investment   | 252 HP / 252 {def_stat_name} {defender_nature} |",
                f"| Per Hit (max)    | {result.max_damage} ({result.max_damage/result.defender_hp*100:.1f}%) |",
                f"| Total (max)      | {total_max} ({total_max/result.defender_hp*100:.1f}%) |",
                "| Result           | Cannot survive                             |",
            ]

            return {
                "attacker": attacker_name,
                "attacker_ability": attacker_ability.replace("-", " ").title() if attacker_ability else None,
                "attacker_ability_source": attacker_ability_source,
                "defender": defender_name,
                "defender_ability": defender_ability.replace("-", " ").title() if defender_ability else None,
                "defender_ability_source": defender_ability_source,
                "intimidate_applied": intimidate_note is not None and intimidate_stage != 0,
                "intimidate_note": intimidate_note,
                "move": move_name,
                "num_hits": num_hits,
                "achievable": False,
                "message": f"Cannot survive {num_hits} hits even with 252 HP / 252 {'Def' if is_physical else 'SpD'} {defender_nature}",
                "max_bulk_stats": {
                    "hp": result.defender_hp,
                    "per_hit": f"{result.max_damage} ({result.max_damage/result.defender_hp*100:.1f}%)",
                    "total": f"{total_max} ({total_max/result.defender_hp*100:.1f}%)"
                },
                "suggestion": "Try Intimidate (-1 Attack)" if attacker_attack_stage >= 0 else "Try Reflect/Light Screen or resistance berry",
                "summary_table": "\n".join(table_lines)
            }

        # Build attacker spread string
        stat_name = "Atk" if is_physical else "SpA"
        atk_nature_mod = get_nature_modifier(atk_nature, "attack" if is_physical else "special_attack")
        nature_boost = "+" if atk_nature_mod > 1.0 else ""
        nature_penalty = "-" if atk_nature_mod < 1.0 else ""
        nature_indicator = nature_boost or nature_penalty
        attacker_spread_str = f"{attacker_evs}{nature_indicator} {stat_name} {attacker_name}"

        # Build summary table for success case
        hp_remain_pct = round(best_spread["remaining_hp"] / best_spread["defender_hp"] * 100, 1)
        def_stat_name = "Def" if is_physical else "SpD"
        table_lines = [
            "| Metric           | Value                                      |",
            "|------------------|---------------------------------------------|",
            f"| Threat           | {attacker_spread_str}'s {move_name} x{num_hits} |",
            f"| Defender         | {defender_name}                            |",
            f"| HP EVs           | {best_spread['hp_evs']}                    |",
            f"| {def_stat_name} EVs          | {best_spread['def_evs']}                    |",
            f"| Total EVs        | {best_spread['total_evs']}                 |",
            f"| EVs Remaining    | {508 - best_spread['total_evs']}           |",
            f"| Per Hit (max)    | {best_spread['per_hit_max']}               |",
            f"| Total (max)      | {best_spread['total_max']}                 |",
            f"| HP Remaining     | {best_spread['remaining_hp']} ({hp_remain_pct}%) |",
        ]

        return {
            "attacker": attacker_name,
            "attacker_spread": attacker_spread_str,
            "defender": defender_name,
            "move": move_name,
            "num_hits": num_hits,
            "achievable": True,
            "minimum_spread": {
                "hp_evs": best_spread["hp_evs"],
                "def_evs": best_spread["def_evs"],
                "nature": defender_nature,
                "total_evs": best_spread["total_evs"],
                "evs_remaining": 508 - best_spread["total_evs"]
            },
            "calculation": {
                "defender_hp": best_spread["defender_hp"],
                "per_hit_max": best_spread["per_hit_max"],
                "total_max": best_spread["total_max"],
                "hp_remaining": best_spread["remaining_hp"]
            },
            "attacker_ability": attacker_ability.replace("-", " ").title() if attacker_ability else None,
            "attacker_ability_source": attacker_ability_source,
            "defender_ability": defender_ability.replace("-", " ").title() if defender_ability else None,
            "defender_ability_source": defender_ability_source,
            "intimidate_applied": intimidate_note is not None and intimidate_stage != 0,
            "intimidate_note": intimidate_note,
            "summary_table": "\n".join(table_lines),
            "analysis": f"Need {best_spread['hp_evs']} HP / {best_spread['def_evs']} {def_stat_name} EVs to survive {num_hits}x {move_name} from {attacker_spread_str}, left at {hp_remain_pct}% HP"
        }

    except Exception as e:
        error_str = str(e).lower()
        if "not found" in error_str or "404" in error_str:
            suggestions = suggest_pokemon_name(attacker_name) or suggest_pokemon_name(defender_name)
            return pokemon_not_found_error(
                f"{attacker_name} or {defender_name}",
                suggestions if suggestions else None
            )
        return api_error("PokeAPI", str(e), is_retryable=True)


async def survive_double_up(
    pokeapi: PokeAPIClient,
    smogon: Optional[SmogonStatsClient],
    *,
    defender_name: str,
    attacker1_name: str,
    move1_name: str,
    attacker2_name: str,
    move2_name: str,
    defender_nature: Optional[str] = None,
    defender_hp_evs: Optional[int] = None,
    defender_def_evs: Optional[int] = None,
    defender_spd_evs: Optional[int] = None,
    defender_item: Optional[str] = None,
    defender_ability: Optional[str] = None,
    defender_tera_type: Optional[str] = None,
    attacker1_nature: Optional[str] = None,
    attacker1_atk_evs: Optional[int] = None,
    attacker1_spa_evs: Optional[int] = None,
    attacker1_item: Optional[str] = None,
    attacker1_ability: Optional[str] = None,
    attacker2_nature: Optional[str] = None,
    attacker2_atk_evs: Optional[int] = None,
    attacker2_spa_evs: Optional[int] = None,
    attacker2_item: Optional[str] = None,
    attacker2_ability: Optional[str] = None,
    use_smogon_spreads: bool = True,
    weather: Optional[str] = None,
    terrain: Optional[str] = None,
    reflect: bool = False,
    light_screen: bool = False,
    aurora_veil: bool = False,
    friend_guard: bool = False,
    sword_of_ruin: bool = False,
    beads_of_ruin: bool = False,
    tablets_of_ruin: bool = False,
    vessel_of_ruin: bool = False,
    attacker1_attack_stage: int = 0,
    attacker2_attack_stage: int = 0,
    defender_defense_stage: int = 0,
    defender_special_defense_stage: int = 0,
    defender_sps: Optional[str] = None,
    attacker1_sps: Optional[str] = None,
    attacker2_sps: Optional[str] = None,
    prior_damage: int = 0,
    multiple_targets: bool = True,
) -> dict[str, Any]:
    """Check two ordered attacks against a single format-correct build."""
    from vgc_mcp_core.calc.items import get_signature_item
    from vgc_mcp_core.calc.paired import paired_survival
    from vgc_mcp_core.models.move import Move, MoveCategory
    from vgc_mcp_core.tools.ability_helpers import intimidate_effect, resolve_ability

    names = (defender_name, attacker1_name, attacker2_name)
    has_sp = any(v is not None for v in (defender_sps, attacker1_sps, attacker2_sps))
    champions = detect_champions_format(*names, sp_spread=has_sp)
    if has_sp and not champions:
        return error_response(ErrorCodes.INVALID_PARAMETER, "Stat Points require a Champions session. Use EVs for mainline.")
    if champions and defender_tera_type:
        return error_response(ErrorCodes.INVALID_PARAMETER, "Champions does not support Terastallization.")
    for nature in (defender_nature, attacker1_nature, attacker2_nature):
        if nature and nature.lower() not in {n.value for n in Nature}:
            return invalid_nature_error(nature, suggest_nature(nature) or [n.value for n in Nature])

    sources: dict[str, str] = {}
    meta: dict[str, Any] = {}
    units = "sps" if champions else "evs"

    async def resolve(
        role: str, name: str, nature: Optional[str], item: Optional[str], ability: Optional[str],
        sps: Optional[str], evs: dict[str, Optional[int]],
    ) -> PokemonBuild:
        defending = role == "defender"
        explicit = {stat: n for stat, n in evs.items() if n is not None}
        if sps is not None and explicit:
            raise ValueError(f"Use either {role}_sps or individual EV arguments for {name}.")
        complete = sps is not None or len(explicit) == len(evs)
        common: dict[str, Any] = {}
        if use_smogon_spreads and (not complete or not nature):
            common = await _shared_get_common_spread(smogon, name) or {}
            if common:
                meta.update(common.get("meta") or {})
                if item is None and common.get("item"):
                    item = _normalize_smogon_name(common["item"])
                if ability is None and common.get("ability"):
                    ability = _normalize_smogon_name(common["ability"])

        allocation: EVSpread | StatPointSpread
        if sps is not None:
            allocation = parse_sp_string(sps)
            sources[role] = "custom"
        else:
            # A complete custom allocation replaces the ladder spread. Preserve the entire
            # ladder set otherwise, including Defense for Body Press and Speed for Gyro Ball.
            native = sps_from_smogon_spread(common) if not complete else None
            if native is not None and not champions:
                raise ValueError(f"{name} has Champions usage data in a mainline session. Supply EVs explicitly.")
            if native is not None:
                points = native.model_dump()
            else:
                base = common.get("evs") if not complete else None
                points = dict(base or ({} if defending else {"attack": 252}))
                if champions:
                    points = evs_to_sps_spread(EVSpread(**points)).model_dump()
            for stat, n in explicit.items():
                points[stat] = ev_to_sp(n, round_mode="ceil" if defending else "floor") if champions else n
            allocation = StatPointSpread(**points) if champions else EVSpread(**points)
            sources[role] = "custom" if complete else "smogon" if common else "default"
            if explicit and not complete:
                sources[role] += " + custom"
        if not allocation.is_valid():
            raise ValueError(f"Invalid total for {name}. Supply a complete spread within the {66 if champions else 508} point budget.")
        if not defending and item is None:
            item = get_signature_item(name)
        if ability is None:
            ability, _ = await resolve_ability(name, pokeapi=pokeapi, smogon_client=smogon, use_smogon=use_smogon_spreads)
        alignment = nature or common.get("nature") or ("serious" if defending else "adamant")
        return build_pokemon(
            name, await pokeapi.get_base_stats(name), await pokeapi.get_pokemon_types(name),
            spread=allocation, champions=champions, nature=Nature(alignment.lower()),
            item=item, ability=ability, tera_type=defender_tera_type if defending else None,
        )

    try:
        defender = await resolve(
            "defender", defender_name, defender_nature, defender_item, defender_ability, defender_sps,
            {"hp": defender_hp_evs, "defense": defender_def_evs, "special_defense": defender_spd_evs},
        )
        attacker1 = await resolve(
            "attacker1", attacker1_name, attacker1_nature, attacker1_item, attacker1_ability, attacker1_sps,
            {"attack": attacker1_atk_evs, "special_attack": attacker1_spa_evs},
        )
        attacker2 = await resolve(
            "attacker2", attacker2_name, attacker2_nature, attacker2_item, attacker2_ability, attacker2_sps,
            {"attack": attacker2_atk_evs, "special_attack": attacker2_spa_evs},
        )
        move1 = await pokeapi.get_move(move1_name, user_name=attacker1_name)
        move2 = await pokeapi.get_move(move2_name, user_name=attacker2_name)

        def attack(attacker: PokemonBuild, move: Move, stage: int) -> tuple[PokemonBuild, Move, DamageModifiers]:
            physical = move.category == MoveCategory.PHYSICAL
            effect = intimidate_effect(
                defender_ability=defender.ability, attacker_ability=attacker.ability,
                attacker_item=attacker.item, attacker_name=attacker.name,
            )
            atk = (stage if physical else 0) + (effect["atk"] if effect else 0)
            spa = (0 if physical else stage) + (effect["spa"] if effect else 0)
            modifiers = DamageModifiers.from_scenario(
                attacker, defender, weather=weather, terrain=terrain, defender_item=defender.item,
                defender_tera_type=defender_tera_type, reflect_up=reflect, light_screen_up=light_screen,
                aurora_veil_up=aurora_veil, friend_guard=friend_guard, sword_of_ruin=sword_of_ruin,
                beads_of_ruin=beads_of_ruin, tablets_of_ruin=tablets_of_ruin, vessel_of_ruin=vessel_of_ruin,
                attack_stage=max(-6, min(6, atk)), special_attack_stage=max(-6, min(6, spa)),
                defense_stage=defender_defense_stage, special_defense_stage=defender_special_defense_stage,
                multiple_targets=multiple_targets,
            )
            return attacker, move, modifiers

        first = attack(attacker1, move1, attacker1_attack_stage)
        second = attack(attacker2, move2, attacker2_attack_stage)
        pair = paired_survival(defender, first, second, prior_damage=prior_damage)
        hp = pair["defender_hp"]
        if prior_damage >= hp:
            raise ValueError(f"Prior damage must leave at least 1 HP on {defender_name} ({hp} HP).")
        lived, total = pair["roll_pairs_survived"], pair["roll_pairs_total"]
        chance = round(100 * lived / total, 2)
        verdict = "SURVIVES" if lived == total else "MIGHT SURVIVE" if lived else "FAINTS"

        def interval(low: int, high: int) -> dict[str, Any]:
            return {
                "min": low, "max": high, "range": f"{low}-{high}",
                "percent": f"{low * 1000 // hp / 10}-{high * 1000 // hp / 10}%",
            }

        attacks = []
        for (mon, move, mods), prefix in ((first, "first"), (second, "second")):
            damage = interval(pair[f"{prefix}_min"], pair[f"{prefix}_max"])
            attacks.append({
                "attacker": mon.name, "move": move.name, "damage_min": damage["min"],
                "damage_max": damage["max"], "damage_range": damage["range"], "percent": damage["percent"],
                "priority": move.priority, "item": mon.item, "ability": mon.ability,
                "attack_stage": mods.attack_stage if move.category == MoveCategory.PHYSICAL else mods.special_attack_stage,
            })
        combined = interval(pair["damage_min"], pair["damage_max"])
        remaining = interval(max(0, pair["min_remaining_hp"]), max(0, pair["max_remaining_hp"]))
        table = [
            "| Attack | Damage |", "|---|---|",
            *(f"| {hit['attacker']} · {hit['move']} | {hit['damage_range']} ({hit['percent']}) |" for hit in attacks),
            f"| Combined HP loss | {combined['range']} ({combined['percent']}) |",
            f"| {defender_name} starting HP | {hp - prior_damage}/{hp} |",
            f"| HP remaining | {remaining['range']} ({remaining['percent']}) |",
            f"| Survival chance | {chance}% ({lived}/{total}) |",
            f"| Verdict | {verdict} |",
        ]
        stats = defender.sps if champions else defender.evs
        assert stats is not None
        headline = f"{_display(defender_name)} survives {lived}/{total} roll pairs ({chance}%) with {remaining['range']} HP left"
        if not lived:
            headline = f"{_display(defender_name)} faints on all {total} roll pairs"
        response: dict[str, Any] = {
            "defender": defender_name, "defender_hp": hp, "prior_damage": prior_damage,
            "attacks": attacks, "combined_damage": combined, "hp_remaining": remaining,
            "survives_min_roll": lived > 0, "survives_max_roll": lived == total,
            "roll_pairs_survived": lived, "roll_pairs_total": total,
            "survival_chance": f"{chance}%", "verdict": verdict,
            "format_system": defender.format_system, "spread_sources": sources,
            "defender_spread": {
                "nature": defender.nature.value, f"hp_{units}": stats.hp,
                f"def_{units}": stats.defense, f"spd_{units}": stats.special_defense,
                "item": defender.item, "ability": defender.ability, "tera_type": defender_tera_type,
            },
            "summary_table": "\n".join(table),
            "analysis": (f"{headline} against {_display(move1_name)} followed by {_display(move2_name)}. "
                         "Both moves land. No random secondary effects or end-of-turn recovery."),
        }
        priorities = [f"{m.name}: +{m.priority} priority" for m in (move1, move2) if m.priority > 0]
        if priorities:
            response["priority_notes"] = priorities
        if champions:
            notices = champions_legality_notes(*names)
            if notices:
                response["warnings"] = notices

        # Add notes for active conditions
        notes = []
        if weather:
            notes.append(f"Weather: {weather.title()}")
        if terrain:
            notes.append(f"Terrain: {terrain.title()}")
        if reflect:
            notes.append("Reflect active")
        if light_screen:
            notes.append("Light Screen active")
        if aurora_veil:
            notes.append("Aurora Veil active")
        if spread_attack(*first) or spread_attack(*second):
            notes.append("Spread reduction active")
        elif not multiple_targets:
            notes.append("Single target remaining")
        if friend_guard:
            notes.append("Friend Guard active (0.75x damage)")
        if sword_of_ruin:
            notes.append("Sword of Ruin active (0.75x Def)")
        if beads_of_ruin:
            notes.append("Beads of Ruin active (0.75x SpD)")
        if tablets_of_ruin:
            notes.append("Tablets of Ruin active (0.75x Atk)")
        if vessel_of_ruin:
            notes.append("Vessel of Ruin active (0.75x SpA)")
        if notes:
            response["active_conditions"] = notes

        return apply_contract(
            response, headline=headline, data_source=data_source_from_meta(meta),
            spreads_used={"defender": spread_label(defender), "attacker1": spread_label(attacker1),
                          "attacker2": spread_label(attacker2)},
            showdown_paste=pokemon_build_to_showdown(defender),
        )

    except ValueError as exc:
        return error_response(ErrorCodes.INVALID_PARAMETER, str(exc))
    except Exception as e:
        error_str = str(e).lower()
        if "not found" in error_str or "404" in error_str:
            suggestions = (
                suggest_pokemon_name(defender_name) or
                suggest_pokemon_name(attacker1_name) or
                suggest_pokemon_name(attacker2_name)
            )
            return pokemon_not_found_error(
                f"{defender_name}, {attacker1_name}, or {attacker2_name}",
                suggestions if suggestions else None
            )
        return api_error("PokeAPI", str(e), is_retryable=True)
