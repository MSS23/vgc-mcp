"""Gen 9 fixtures from @smogon/calc 0.11.0 calculate(gen, user, target, new Move(gen, move)).

Level 50 Mew (Timid, 4 HP / 252 SpA / 252 Spe) into Mew (Serious,
252 HP / 252 Def / 4 Spe). Champions equivalents give the same six stats.
"""

import pytest

from vgc_mcp_core.calc.damage import calculate_damage
from vgc_mcp_core.models.move import Move
from vgc_mcp_core.models.pokemon import BaseStats, EVSpread, Nature, PokemonBuild, StatPointSpread

FAST = [39, 39, 40, 40, 40, 41, 41, 42, 42, 43, 43, 44, 44, 45, 45, 46]
SLOW = [20, 20, 20, 21, 21, 21, 21, 22, 22, 22, 22, 23, 23, 23, 23, 24]


@pytest.mark.parametrize("champions", [False, True])
@pytest.mark.parametrize("user_item,target_item,gyro,electro", [
    ("Choice Scarf", None, [5] * 15 + [6], FAST),
    (None, "Choice Scarf", [8] * 5 + [9] * 10 + [10], SLOW),
    ("Iron Ball", None, [11] * 8 + [12] * 7 + [13], SLOW),
    (None, "Iron Ball", [3] * 15 + [4], FAST),
])
def test_speed_item_rolls(champions, user_item, target_item, gyro, electro):
    common = dict(name="Mew", types=["Psychic"], level=50, base_stats=BaseStats(
        hp=100, attack=100, defense=100, special_attack=100, special_defense=100, speed=100))
    if champions:
        common["format_system"] = "champions"
        user = {"sps": StatPointSpread(hp=1, special_attack=32, speed=32)}
        target = {"sps": StatPointSpread(hp=32, defense=32, speed=1)}
    else:
        user = {"evs": EVSpread(hp=4, special_attack=252, speed=252)}
        target = {"evs": EVSpread(hp=252, defense=252, speed=4)}
    attacker = PokemonBuild(**common, **user, nature=Nature.TIMID, item=user_item)
    defender = PokemonBuild(**common, **target, nature=Nature.SERIOUS, item=target_item)
    for name, element, category, expected in [
        ("gyro-ball", "Steel", "physical", gyro), ("electro-ball", "Electric", "special", electro)
    ]:
        move = Move(name=name, type=element, category=category, power=1)
        assert calculate_damage(attacker, defender, move).rolls == expected
