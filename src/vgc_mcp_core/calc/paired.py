"""Same-turn damage from two ordered, single-hit attacks, conditional on both landing."""

from bisect import bisect_left
from dataclasses import dataclass, replace

from ..models.move import Move, get_multi_hit_info
from ..models.pokemon import PokemonBuild
from ..utils.normalize import normalize_ability, normalize_item, normalize_move
from .damage import MOLD_BREAKER_ABILITIES, RESISTANCE_BERRIES, DamageResult, calculate_damage
from .modifiers import DamageModifiers
from .stats import calculate_all_stats

Attack = tuple[PokemonBuild, Move, DamageModifiers]
HEALING = {"sitrus-berry", "oran-berry", "figy-berry", "wiki-berry", "mago-berry", "aguav-berry", "iapapa-berry"}
_UNNERVE = {"unnerve", "as-one-glastrier", "as-one-spectrier"}


@dataclass(frozen=True)
class PairRolls:
    """Store roll multiplicities. HP may vary during the allocation search."""

    first: tuple[int, ...]
    second: tuple[int, ...]
    prior: int
    protect_first: bool
    protect_second: bool
    heal_at: int
    heal_amount: int
    ripen: bool

    def survived(self, hp: int) -> int:
        """Count without enumerating all pairs. Healing after the last hit never saves a KO."""
        start = hp - self.prior
        if not (self.heal_at or self.protect_first or self.protect_second):
            return sum(bisect_left(self.second, start - a) for a in self.first)
        threshold = hp // self.heal_at if self.heal_at else 0
        recovery = (hp // self.heal_amount if self.heal_amount else 10) * (2 if self.ripen else 1)
        count = 0
        for a in self.first:
            after = max(1, start - a) if self.protect_first else start - a
            if 0 < after <= threshold:
                after = min(hp, after + recovery)
            count += len(self.second) if after == hp and self.protect_second else bisect_left(self.second, after)
        return count

    def evaluate(self, hp: int) -> tuple[int, int, int]:
        """Return the number of surviving roll pairs and the net loss range."""
        start = hp - self.prior
        if not self.heal_at and not self.protect_first and not self.protect_second:
            count = self.survived(hp)
            return count, self.first[0] + self.second[0], self.first[-1] + self.second[-1]

        threshold = hp // self.heal_at if self.heal_at else 0
        recovery = (hp // self.heal_amount if self.heal_amount else 10) * (2 if self.ripen else 1)
        survived = 0
        low, high = self.first[-1] + self.second[-1], -hp
        for a in self.first:
            after = max(1, start - a) if self.protect_first else start - a
            healed = 0 < after <= threshold
            if healed:
                after = min(hp, after + recovery)
            for b in self.second:
                final = after - b
                if after == hp and self.protect_second:
                    final = max(1, final)
                if not healed and 0 < final <= threshold:
                    final = min(hp, final + recovery)
                survived += final > 0
                low, high = min(low, start - final), max(high, start - final)
        return survived, low, high


def pair_rolls(defender: PokemonBuild, first: Attack, second: Attack, prior_damage: int = 0) -> PairRolls:
    """Carry consumed berries and full-HP effects across attacks. No end-of-turn healing."""
    if prior_damage < 0:
        raise ValueError("Prior damage cannot be negative.")
    item = normalize_item(defender.item or "")
    ability = normalize_ability(defender.ability or "")
    if ability in {"disguise", "ice-face", "stamina", "weak-armor", "water-compaction", "color-change",
                   "emergency-exit", "wimp-out", "sand-spit", "seed-sower", "cotton-down", "wind-rider"}:
        raise ValueError(f"Paired attacks cannot model {ability} changing the battle after the first hit.")
    if item in {"kee-berry", "maranga-berry", "eject-button", "air-balloon"}:
        raise ValueError(f"Paired attacks cannot model {item} changing the battle after the first hit.")
    if normalize_move(first[1].name) in {"knock-off", "thief", "covet", "bug-bite", "pluck", "incinerate",
                                         "brick-break", "psychic-fangs", "raging-bull", "ice-spinner",
                                         "steel-roller", "fire-lash", "grav-apple", "thunderous-kick",
                                         "lumina-crash", "acid-spray", "apple-acid", "dragon-tail", "circle-throw"}:
        raise ValueError("A first hit that changes the target or field is not supported in a pair.")
    if normalize_move(second[1].name) in {"brine", "assurance", "crush-grip", "wring-out", "hard-press"}:
        raise ValueError("A second hit whose power changes with prior damage is not supported in a pair.")
    attackers = [normalize_ability(mods.attacker_ability if mods.attacker_ability is not None else (mon.ability or ""))
                 for mon, _, mods in (first, second)]
    blocked = any(a in _UNNERVE for a in attackers)
    healing = not blocked and item in HEALING
    if healing and ability in {"multiscale", "shadow-shield", "tera-shell"}:
        raise ValueError("Paired attacks cannot combine a healing berry with a full-HP damage modifier.")
    if healing and normalize_move(second[1].name) in {"knock-off", "poltergeist"}:
        raise ValueError("Second-hit item checks with a healing berry are not supported.")
    for (_, move, mods), atk_ability in zip((first, second), attackers):
        if (not move.is_damaging or move.is_multi_hit or get_multi_hit_info(move.name)
                or mods.move_hits > 1 or atk_ability == "parental-bond"):
            raise ValueError("Each paired attack must be a single-hit damaging move.")
        if ((mods.defender_item is not None and normalize_item(mods.defender_item) != item)
                or (mods.defender_ability is not None and normalize_ability(mods.defender_ability) != ability)):
            raise ValueError("Set the paired defender's item and ability on the build.")
    full = not prior_damage and first[2].defender_at_full_hp
    first_item = "" if blocked and item in RESISTANCE_BERRIES else item

    def hit(attack: Attack, full_hp: bool, held: str) -> DamageResult:
        mon, move, mods = attack
        # Both attackers are present for each hit, including the partner's Ruin ability.
        field = replace(
            mods, defender_at_full_hp=full_hp, defender_item=held,
            sword_of_ruin=mods.sword_of_ruin or "sword-of-ruin" in attackers,
            beads_of_ruin=mods.beads_of_ruin or "beads-of-ruin" in attackers,
            tablets_of_ruin=mods.tablets_of_ruin or "tablets-of-ruin" in attackers,
            vessel_of_ruin=mods.vessel_of_ruin or "vessel-of-ruin" in attackers,
        )
        result = calculate_damage(mon, defender, move, field)
        # Use the engine's actual immunity, including converted move types,
        # weather and Mold Breaker. Either hit could restore HP.
        immunity = result.details.get("immunity_ability")
        if immunity in {"water-absorb", "dry-skin", "earth-eater", "volt-absorb"}:
            raise ValueError("A hit that heals the target via its ability is not supported in a pair.")
        if immunity == "well-baked-body":
            raise ValueError("Defense changes from Well-Baked Body are not supported in a pair.")
        return result

    a = hit(first, full, first_item)
    consumed = (a.max_damage > 0 and first_item in RESISTANCE_BERRIES
                and RESISTANCE_BERRIES[first_item] == a.details.get("effective_move_type", first[1].type.capitalize())
                and (a.details.get("type_effectiveness", 0) >= 2 or first_item == "chilan-berry"))
    b = hit(second, full and not a.max_damage, "" if consumed else first_item)

    def protection(attacker: str) -> bool:
        return full and (item == "focus-sash" or (ability == "sturdy" and (
            attacker not in MOLD_BREAKER_ABILITIES or item == "ability-shield")))

    threshold = 2 if item in ("sitrus-berry", "oran-berry") or ability == "gluttony" else 4
    divisor = 0 if item == "oran-berry" else 4 if item == "sitrus-berry" else 3
    return PairRolls(tuple(sorted(a.rolls)), tuple(sorted(b.rolls)), prior_damage,
                     protection(attackers[0]), protection(attackers[1]),
                     threshold if healing else 0, divisor, ability == "ripen")


def paired_survival(defender: PokemonBuild, first: Attack, second: Attack, prior_damage: int = 0) -> dict[str, int]:
    """Exact integer counts and ordered hit ranges shared by Spread Lab and survive_double_up."""
    hp = calculate_all_stats(defender)["hp"]
    rolls = pair_rolls(defender, first, second, prior_damage)
    lived, low, high = rolls.evaluate(hp)
    return {
        "defender_hp": hp, "prior_damage": prior_damage,
        "first_min": rolls.first[0], "first_max": rolls.first[-1],
        "second_min": rolls.second[0], "second_max": rolls.second[-1],
        "damage_min": low, "damage_max": high,
        "min_remaining_hp": max(0, hp - prior_damage - high),
        "max_remaining_hp": max(0, hp - prior_damage - low),
        "roll_pairs_survived": lived, "roll_pairs_total": len(rolls.first) * len(rolls.second),
    }
