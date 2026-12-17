"""The spread search must preserve a double target as a single survival test."""

import pytest

from vgc_mcp_core.calc.modifiers import DamageModifiers
from vgc_mcp_core.calc.paired import paired_survival
from vgc_mcp_core.calc.verified_spreads import recommend_verified_candidates, verify_benchmarks
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats, Nature, PokemonBuild, StatPointSpread
from vgc_mcp_core.models.preparation import BenchmarkSpec, ResolvedBenchmark

FIELDS = ("hp", "attack", "defense", "special_attack", "special_defense", "speed")


def build(name, types, base, sp, nature, ability, item):
    return PokemonBuild(name=name, types=types, format_system="champions",
                        base_stats=BaseStats(**dict(zip(FIELDS, base))),
                        sps=StatPointSpread(**dict(zip(FIELDS, sp))),
                        nature=nature, ability=ability, item=item)


def incineroar(speed):
    return build("incineroar", ["Fire", "Dark"], [95, 115, 90, 80, 90, 60],
                 [132 - speed, 0, 23, 0, 1, speed - 90], "jolly", "intimidate", "chople-berry")


def goals(percentile=65, chip=0, priority="required"):
    sneasler = build("sneasler", ["Fighting", "Poison"], [80, 130, 60, 40, 80, 120],
                     [2, 32, 0, 0, 0, 32], "adamant", "unburden", "white-herb")
    rilla = build("rillaboom", ["Grass"], [100, 125, 90, 60, 70, 85],
                  [32, 32, 0, 0, 0, 2], "adamant", "grassy-surge", "miracle-seed")
    dragon = build("salamence", ["Flying", "Dragon"], [95, 135, 80, 110, 80, 100],
                   [2, 0, 1, 32, 1, 30], "modest", "intimidate", "life-orb")
    speed = BenchmarkSpec(kind="outspeed", opponent_name=rilla.name, required_percentile=percentile)
    # Reduced distribution retaining the same strict thresholds as the demo.
    dist = ((112, 64), (113, 3.62), (114, 4.42), (115, 3.63), (120, 24.33))

    def attack(mon, move, kind, power, stage=0, paired=True):
        conditions = DamageModifiers(terrain="grassy" if paired else None, attack_stage=stage)
        spec = BenchmarkSpec(kind="survive", opponent_name=mon.name, move=move, probability=100,
                             pair_id="lead" if paired else None, prior_damage=chip if paired else 0,
                             priority=priority if paired else "required")
        damage = Move(name=move, category="physical" if paired else "special", power=power, type=kind)
        return ResolvedBenchmark(spec, mon, damage, conditions, {})

    return [attack(sneasler, "close-combat", "fighting", 120),
            ResolvedBenchmark(speed, rilla, None, DamageModifiers(), {}, speed_distribution=dist),
            attack(rilla, "wood-hammer", "grass", 120, -1),
            attack(dragon, "draco-meteor", "dragon", 130, paired=False)]


@pytest.mark.parametrize("percentile,speed,hp,spe,margin", [(65, 114, 18, 24, 7), (75, 116, 16, 26, 5)])
def test_optimizing_both_checks_at_fixed_speed(percentile, speed, hp, spe, margin):
    result = recommend_verified_candidates(incineroar(114), goals(percentile))
    bulk = next(c for c in result["candidates"] if c["purpose"] == "more_bulk")
    cc, speed_goal, wh, draco = bulk["benchmarks"]
    assert all(c["verified"] and c["all_goals_met"] for c in result["candidates"])
    assert f"EVs: {hp} HP / 23 Def / 1 SpD / {spe} Spe" in bulk["showdown_paste"]
    assert speed_goal["speed"] == speed
    assert cc["min_remaining_hp"] == wh["min_remaining_hp"] == draco["min_remaining_hp"] == margin
    assert cc["roll_pairs_survived"] == wh["roll_pairs_total"] == 256
    assert cc["conditions"]["attack_stage"] == 0
    assert wh["conditions"]["attack_stage"] == -1
    assert cc["first_max"] == 121 and wh["second_max"] == 60


def test_prior_damage_and_exact_probability_threshold():
    targets = goals(75, 5)
    result = verify_benchmarks(incineroar(116), targets)
    assert [row["passed"] for row in result["benchmarks"]] == [False, True, False, True]
    cc, _, wh, _ = result["benchmarks"]
    assert cc["roll_pairs_survived"] == wh["roll_pairs_survived"] == 254
    for g in [targets[0], targets[2]]:
        g.request.probability = 99.22
    assert not verify_benchmarks(incineroar(116), targets)["verified"]
    for g in [targets[0], targets[2]]:
        g.request.probability = 99.21
    assert verify_benchmarks(incineroar(116), targets)["verified"]


@pytest.mark.parametrize("priority", ["protect", "preferred"])
def test_pair_is_never_split_in_search(priority):
    result = recommend_verified_candidates(incineroar(114), goals(priority=priority), [Nature.JOLLY])
    assert result["protected_indices"] == ([1, 3] if priority == "protect" else [])
    assert {1, 3}.issubset(result["accepted_indices"])
    impossible = recommend_verified_candidates(incineroar(114), goals(chip=999, priority=priority), [Nature.JOLLY])
    assert impossible["verified"] and impossible["accepted_indices"] == [2, 4]
    assert all(not c["all_goals_met"] for c in impossible["candidates"])


def test_pair_order_consumes_resist_berry_once():
    mon = incineroar(114)
    target = goals()[0]
    hit = target.opponent, target.move, target.modifiers
    result = paired_survival(mon, hit, hit)
    assert result["first_max"] == 121
    assert result["second_max"] == 242
    assert result["roll_pairs_survived"] == 0


def test_pair_rejects_multi_hit_and_changing_defenses():
    mon = incineroar(114)
    target = goals()[0]
    hit = target.opponent, target.move, target.modifiers
    with pytest.raises(ValueError, match="stamina"):
        paired_survival(mon.model_copy(update={"ability": "stamina"}), hit, hit)
    with pytest.raises(ValueError, match="single-hit"):
        paired_survival(mon, (hit[0], hit[1].model_copy(update={"max_hits": 3}), hit[2]), hit)


@pytest.mark.parametrize("move", ["brine", "assurance"])
def test_dont_guarantee_damage_with_variable_second_attack(move):
    target = goals()[0]
    hit = target.opponent, target.move, target.modifiers
    with pytest.raises(ValueError, match="prior damage"):
        paired_survival(incineroar(114), hit, (hit[0], hit[1].model_copy(update={"name": move}), hit[2]))


@pytest.mark.parametrize("ability,kind", [("water-absorb", "water"), ("earth-eater", "ground"),
                                           ("dry-skin", "water"), ("volt-absorb", "electric")])
def test_absorption_in_first_attack_is_unsupported(ability, kind):
    target = goals()[0]
    hit = target.opponent, target.move, target.modifiers
    mon = incineroar(114).model_copy(update={"ability": ability})
    with pytest.raises(ValueError, match="heal"):
        paired_survival(mon, (hit[0], hit[1].model_copy(update={"type": kind}), hit[2]), hit)
    with pytest.raises(ValueError, match="heal"):
        paired_survival(mon, hit, (hit[0], hit[1].model_copy(update={"type": kind}), hit[2]))


def test_weather_ball_absorption_uses_effective_type():
    attack = goals()[0]
    mon = incineroar(114).model_copy(update={"ability": "water-absorb"})
    move = Move(name="weather-ball", type="normal", category="special", power=50)
    rain = DamageModifiers(weather="rain")
    with pytest.raises(ValueError, match="heal"):
        paired_survival(mon, (attack.opponent, move, rain), (attack.opponent, attack.move, rain))


def test_healing_can_require_lower_than_maximum_hp(monkeypatch):
    from types import SimpleNamespace

    from vgc_mcp_core.calc import paired

    def two_hits(attacker, defender, move, mods):
        # At 32 Def + 32 SpD only 0..2 HP SP remain, giving 99..101 HP.
        physical = move.category == "physical"
        investment = defender.sps.defense if physical else defender.sps.special_defense
        damage = (50 if physical else 51) if investment == 32 else 500
        return SimpleNamespace(rolls=[damage] * 16, max_damage=damage, details={})

    monkeypatch.setattr(paired, "calculate_damage", two_hits)
    mon = build("test", ["Fire"], [24, 100, 90, 80, 90, 60], [2, 0, 32, 0, 32, 0],
                "jolly", "intimidate", "sitrus-berry")
    targets = goals()[::2]
    targets[1].move.category = "special"
    assert not verify_benchmarks(mon, targets)["verified"]  # 101 - 50 = 51, no berry before the KO
    result = recommend_verified_candidates(mon, targets, [Nature.JOLLY])
    assert result["verified"]
    bulk = next(c for c in result["candidates"] if c["purpose"] == "more_bulk")
    assert bulk["stats"]["hp"] == 100
    assert bulk["benchmarks"][0]["min_remaining_hp"] == 24  # 100 - 50 + 25 - 51
