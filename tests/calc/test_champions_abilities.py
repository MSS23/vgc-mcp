"""Pokemon Champions signature abilities (Serebii game text, 2 Dec 2026) in the damage calc.

Each test compares a calc with the ability against the same calc without it,
so the expected multiplier is checked rather than a hand-computed roll.
"""

import pytest

from vgc_mcp_core.calc.damage import calculate_damage
from vgc_mcp_core.calc.modifiers import DamageModifiers
from vgc_mcp_core.models.move import Move, MoveCategory
from vgc_mcp_core.models.pokemon import BaseStats, EVSpread, Nature, PokemonBuild

STATS = BaseStats(hp=100, attack=100, defense=100, special_attack=100, special_defense=100, speed=100)


def mon(name="attacker", types=("Normal",), ability=None):
    return PokemonBuild(
        name=name, base_stats=STATS, nature=Nature.SERIOUS, evs=EVSpread(),
        types=list(types), ability=ability,
    )


def move(type_="Normal", category=MoveCategory.PHYSICAL, power=250, contact=False, name="test-move"):
    return Move(name=name, type=type_, category=category, power=power, makes_contact=contact)


def dmg(attacker, defender, mv, **mods):
    return calculate_damage(attacker, defender, mv, DamageModifiers(is_doubles=False, **mods))


def ratio(with_ability, without):
    return with_ability.max_damage / without.max_damage


def test_dragonize_turns_normal_into_boosted_dragon():
    defender = mon("defender", ("Fairy",))
    # Dragon into Fairy is immune: proves the type changed.
    assert dmg(mon(ability="dragonize"), defender, move()).max_damage == 0
    neutral = mon("defender", ("Water",))
    plain = dmg(mon(types=("Dragon",)), neutral, move(type_="Dragon"))
    dragonized = dmg(mon(types=("Dragon",), ability="dragonize"), neutral, move())
    assert ratio(dragonized, plain) == pytest.approx(1.2, abs=0.03)


def test_fire_mane_boosts_fire_only():
    target = mon("defender", ("Normal",))
    base = dmg(mon(), target, move(type_="Fire"))
    assert ratio(dmg(mon(ability="fire-mane"), target, move(type_="Fire")), base) == pytest.approx(1.5, abs=0.03)
    water = dmg(mon(), target, move(type_="Water"))
    assert dmg(mon(ability="fire-mane"), target, move(type_="Water")).max_damage == water.max_damage


def test_eelevate_is_ground_immune_unless_mold_breaker():
    eq = move(type_="Ground")
    assert dmg(mon(), mon("defender", ability="eelevate"), eq).max_damage == 0
    assert dmg(mon(ability="mold-breaker"), mon("defender", ability="eelevate"), eq).max_damage > 0


def test_aura_guard_halves_contact_only():
    target, guarded = mon("defender"), mon("defender", ability="aura-guard")
    contact = move(type_="Fighting", contact=True)
    ranged = move(type_="Fighting")
    assert ratio(dmg(mon(), guarded, contact), dmg(mon(), target, contact)) == pytest.approx(0.5, abs=0.03)
    assert dmg(mon(), guarded, ranged).max_damage == dmg(mon(), target, ranged).max_damage
    # Mold Breaker ignores it.
    assert dmg(mon(ability="mold-breaker"), guarded, contact).max_damage == dmg(
        mon(ability="mold-breaker"), target, contact).max_damage


def test_mega_sol_acts_as_sun_for_its_user_only():
    target = mon("defender")
    fire, water = move(type_="Fire", category=MoveCategory.SPECIAL), move(type_="Water", category=MoveCategory.SPECIAL)
    sol = mon(ability="mega-sol")
    assert ratio(dmg(sol, target, fire), dmg(mon(), target, fire)) == pytest.approx(1.5, abs=0.03)
    assert ratio(dmg(sol, target, water), dmg(mon(), target, water)) == pytest.approx(0.5, abs=0.03)
    # A Mega Sol defender does not change the attacker's weather.
    assert dmg(mon(), mon("defender", ability="mega-sol"), fire).max_damage == dmg(mon(), target, fire).max_damage
    # Primal weather on the field still wins: Mega Sol changes nothing in harsh sun.
    assert dmg(sol, target, water, weather="harsh_sun").max_damage == dmg(
        mon(), target, water, weather="harsh_sun").max_damage


def test_special_order_adds_one_spa_stage():
    target = mon("defender")
    special = move(type_="Water", category=MoveCategory.SPECIAL)
    plus_one = dmg(mon(), target, special, special_attack_stage=1)
    assert dmg(mon(ability="special-order"), target, special).max_damage == plus_one.max_damage
    # Stacks with a caller stage.
    plus_two = dmg(mon(), target, special, special_attack_stage=2)
    assert dmg(mon(ability="special-order"), target, special, special_attack_stage=1).max_damage == plus_two.max_damage


def test_piercing_drill_hits_through_protect_for_a_quarter():
    target = mon("defender")
    contact = move(type_="Ground", contact=True)
    full = dmg(mon(ability="piercing-drill"), target, contact)
    through = dmg(mon(ability="piercing-drill"), target, contact, target_protected=True)
    assert ratio(through, full) == pytest.approx(0.25, abs=0.03)
    # No Piercing Drill, or a non-contact move: Protect blocks it.
    assert dmg(mon(), target, contact, target_protected=True).max_damage == 0
    assert dmg(mon(ability="piercing-drill"), target, move(type_="Ground"), target_protected=True).max_damage == 0


def test_fairy_aura_boosts_fairy_moves_on_either_side():
    target = mon("defender")
    fairy = move(type_="Fairy", category=MoveCategory.SPECIAL)
    base = dmg(mon(), target, fairy)
    assert ratio(dmg(mon(ability="fairy-aura"), target, fairy), base) == pytest.approx(4 / 3, abs=0.03)
    assert ratio(dmg(mon(), mon("defender", ability="fairy-aura"), fairy), base) == pytest.approx(4 / 3, abs=0.03)
    broken = dmg(mon(ability="fairy-aura"), mon("defender", ability="aura-break"), fairy)
    assert ratio(broken, dmg(mon(), mon("defender", ability="aura-break"), fairy)) == pytest.approx(0.75, abs=0.03)
    # Non-Fairy moves are untouched.
    water = move(type_="Water", category=MoveCategory.SPECIAL)
    assert dmg(mon(ability="fairy-aura"), target, water).max_damage == dmg(mon(), target, water).max_damage


def test_protean_gives_stab_on_every_move():
    target = mon("defender")
    ice = move(type_="Ice", category=MoveCategory.SPECIAL)
    assert ratio(dmg(mon(ability="protean"), target, ice), dmg(mon(), target, ice)) == pytest.approx(1.5, abs=0.03)
    # Already-STAB moves are not boosted twice.
    normal = move(category=MoveCategory.SPECIAL)
    assert dmg(mon(ability="protean"), target, normal).max_damage == dmg(mon(), target, normal).max_damage


def test_shell_armor_blocks_crits():
    hit = move(type_="Fighting")
    armored = mon("defender", ability="shell-armor")
    assert dmg(mon(), armored, hit, is_critical=True).max_damage == dmg(mon(), armored, hit).max_damage
    assert dmg(mon(), mon("defender"), hit, is_critical=True).max_damage > dmg(mon(), mon("defender"), hit).max_damage
    # Mold Breaker crits through it.
    assert dmg(mon(ability="mold-breaker"), armored, hit, is_critical=True).max_damage > dmg(
        mon(ability="mold-breaker"), armored, hit).max_damage


def test_infiltrator_ignores_screens():
    target = mon("defender")
    hit = move(type_="Psychic", category=MoveCategory.SPECIAL)
    no_screen = dmg(mon(ability="infiltrator"), target, hit)
    assert dmg(mon(ability="infiltrator"), target, hit, light_screen_up=True).max_damage == no_screen.max_damage
    assert dmg(mon(), target, hit, light_screen_up=True).max_damage < dmg(mon(), target, hit).max_damage


def test_mega_forms_feed_their_ability_into_the_calc():
    from vgc_mcp_core.calc.mega_evolution import get_mega_ability

    pyroar = mon("pyroar-mega", ("Fire", "Normal"), ability=get_mega_ability("pyroar-mega"))
    target = mon("defender")
    fire = move(type_="Fire", category=MoveCategory.SPECIAL)
    plain = mon("pyroar", ("Fire", "Normal"))
    assert ratio(dmg(pyroar, target, fire), dmg(plain, target, fire)) == pytest.approx(1.5, abs=0.03)


def test_aura_guard_does_not_reduce_special_contact_moves():
    hit = move(type_="Grass", category=MoveCategory.SPECIAL, contact=True, name="grass-knot")
    assert dmg(mon(), mon("defender", ability="aura-guard"), hit).rolls == dmg(
        mon(), mon("defender"), hit).rolls
