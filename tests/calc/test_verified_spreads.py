"""Verification must enforce actual final-build survival, including protection."""

import pytest

from vgc_mcp_core.calc.modifiers import DamageModifiers
from vgc_mcp_core.calc.verified_spreads import recommend_verified_candidates, verify_benchmarks
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats, IVSpread, Nature, PokemonBuild
from vgc_mcp_core.models.preparation import BenchmarkSpec, ResolvedBenchmark


def build(**kwargs):
    return PokemonBuild(name="Mew", types=["Psychic"], base_stats=BaseStats(
        hp=100, attack=100, defense=100, special_attack=100, special_defense=100, speed=100), **kwargs)


def test_verification_does_not_promise_ohko_through_focus_sash():
    move = Move(name="tackle", type="Normal", category="physical", power=10000)
    benchmark = ResolvedBenchmark(BenchmarkSpec(kind="ko", opponent_name="Mew", move="tackle"),
                                  build(item="focus-sash"), move, DamageModifiers(), {})
    result = verify_benchmarks(build(), [benchmark])
    assert not result["verified"]
    assert result["benchmarks"][0]["actual_probability"] == 0


def test_minimum_speed_with_zero_iv_uses_the_right_ev_grain():
    # At level 50, IV=0: 8 EVs, not 4 EVs, buy the first Speed point.
    pokemon = build(ivs=IVSpread(speed=0))
    benchmark = ResolvedBenchmark(BenchmarkSpec(kind="outspeed", opponent_name="Mew"),
                                  pokemon, None, DamageModifiers(), {})
    result = recommend_verified_candidates(pokemon, [benchmark], [Nature.SERIOUS])
    minimum = next(c for c in result["candidates"] if c["purpose"] == "minimum_investment")
    assert minimum["investment"] == 8
    assert minimum["verified"]
    assert "IVs: 0 Spe" in minimum["showdown_paste"]


def test_protect_and_preferred_speed_goals_use_exact_minimum_in_champions():
    from vgc_mcp_core.models.pokemon import StatPointSpread

    def champions(speed):
        return build(format_system="champions", sps=StatPointSpread(speed=speed), nature=Nature.SERIOUS)

    def goal(speed, priority):
        return ResolvedBenchmark(BenchmarkSpec(kind="outspeed", opponent_name="Mew", priority=priority),
                                 champions(speed), None, DamageModifiers(), {})

    goals = [goal(15, "protect"), goal(32, "preferred"), goal(23, "preferred"), goal(0, "required")]
    result = recommend_verified_candidates(champions(16), goals, [Nature.SERIOUS, Nature.TIMID])
    assert result["protected_indices"] == [1]
    # Level 50, base Speed 100. Timid must reach 153 to beat a neutral 32 SP opponent.
    minimum = next(sp for sp in range(33) if (120 + sp) * 11 // 10 > 152)
    assert result["candidates"][0]["investment"] == minimum
    for candidate in result["candidates"]:
        assert candidate["gained_indices"] == [2, 3]
        assert candidate["all_goals_met"]
        assert not candidate["lost_indices"]

    first = result["candidates"][0]
    assert "fewest SP" in first["why"] and "Nature changes from Serious to Timid." in first["why"]
    assert "Newly passes goal 2: outspeed Mew." in first["why"]

    result = recommend_verified_candidates(champions(16), goals, [Nature.SERIOUS])
    assert result["candidates"][0]["investment"] == 24
    for candidate in result["candidates"]:
        assert candidate["verified"] and not candidate["all_goals_met"]
        assert candidate["gained_indices"] == [3]
        assert candidate["preferred_passed"] == 1
        assert not candidate["lost_indices"]
        assert candidate["sacrifices"] == ["Still misses optional goal 2: outspeed Mew"]
    assert not recommend_verified_candidates(champions(16), [goal(32, "required")], [Nature.SERIOUS])["verified"]


def test_champions_combines_damage_and_speed_and_rejects_unreachable_preference():
    from vgc_mcp_core.models.pokemon import StatPointSpread

    pokemon = build(format_system="champions", sps=StatPointSpread(), nature=Nature.SERIOUS)
    move = Move(name="tackle", type="Normal", category="physical", power=400)
    opponent = pokemon.model_copy(update={"item": "focus-sash"})
    damage = ResolvedBenchmark(BenchmarkSpec(kind="survive", opponent_name="Mew", move="tackle", probability=100),
                               opponent, move, DamageModifiers(), {})
    speed = ResolvedBenchmark(BenchmarkSpec(kind="outspeed", opponent_name="Mew"),
                              opponent, None, DamageModifiers(), {})
    ko = ResolvedBenchmark(BenchmarkSpec(kind="ko", opponent_name="Mew", move="tackle", priority="preferred"),
                           opponent, move, DamageModifiers(), {})
    result = recommend_verified_candidates(pokemon, [damage, speed, ko], [Nature.SERIOUS])
    for candidate in result["candidates"]:
        assert candidate["investment"] <= 66
        assert [row["passed"] for row in candidate["benchmarks"]] == [True, True, False]
        assert candidate["benchmarks"][0]["actual_probability"] == 100


@pytest.mark.parametrize("kind,priority", [("ko", "required"), ("outspeed", "required"), ("outspeed", "preferred")])
def test_recommend_without_defensive_targets(kind, priority):
    pokemon = build(format_system="champions")
    move = Move(name="tackle", type="Normal", category="physical", power=10000) if kind == "ko" else None
    spec = BenchmarkSpec(kind=kind, opponent_name="Mew", priority=priority, move=move.name if move else None)
    goal = ResolvedBenchmark(spec, pokemon, move, DamageModifiers(), {})
    result = recommend_verified_candidates(pokemon, [goal], [Nature.SERIOUS])
    assert result["verified"] and len(result["candidates"]) == 3
    assert all(c["all_goals_met"] for c in result["candidates"])


@pytest.mark.parametrize("name,hp,defense,expected", [
    ("Incineroar", 95, 90, (32, 17, 17)),
    ("Hariyama", 144, 60, (4, 31, 31)),
])
def test_more_bulk_after_speed_goal_accounts_for_base_hp(name, hp, defense, expected):
    from vgc_mcp_core.models.pokemon import StatPointSpread

    subject = PokemonBuild(
        name=name, types=["Fighting"] if name == "Hariyama" else ["Fire", "Dark"],
        base_stats=BaseStats(hp=hp, attack=120, defense=defense, special_attack=40,
                             special_defense=defense, speed=50),
        format_system="champions", sps=StatPointSpread(), nature=Nature.SERIOUS,
    )
    slower = subject.model_copy(update={"nature": Nature.BRAVE})
    goal = ResolvedBenchmark(BenchmarkSpec(kind="outspeed", opponent_name=name),
                             slower, None, DamageModifiers(), {})
    result = recommend_verified_candidates(subject, [goal], [Nature.SERIOUS])
    bulk = next(c for c in result["candidates"] if c["purpose"] == "more_bulk")
    assert bulk["verified"] and bulk["investment"] == 66
    assert bulk["benchmarks"][0]["margin"] > 0
    delta = bulk["stat_changes"]
    assert (delta["hp"], delta["defense"], delta["special_defense"]) == expected


def test_explanation_names_the_stats_a_candidate_gives_up():
    from vgc_mcp_core.models.pokemon import StatPointSpread

    original = build(format_system="champions", sps=StatPointSpread(attack=32), nature=Nature.SERIOUS)
    goal = ResolvedBenchmark(BenchmarkSpec(kind="outspeed", opponent_name="Mew"),
                             original, None, DamageModifiers(), {})
    result = recommend_verified_candidates(original, [goal], [Nature.SERIOUS])
    minimum = next(c for c in result["candidates"] if c["purpose"] == "minimum_investment")
    assert minimum["why"] == ("Meets the accepted goals with the fewest SP (1), leaving 65 unspent. "
                              "Newly passes goal 1: outspeed Mew.")
    assert minimum["sacrifices"] == ["-32 Atk (now 120)"]
