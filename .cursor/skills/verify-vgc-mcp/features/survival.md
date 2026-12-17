# Survival spread

A player asks "what do I need to survive this hit?" and gets the least HP and defence investment, with a paste.

## Sub-features

- `survive-find`: the cheapest spread that lives through 15 of 16 rolls.
- `survive-check`: that spread, put back into a damage calc, dies only to the top roll.

## How to get to it (user POV)

- Ask the assistant a survival question; it calls `find_survival_evs`.
- Use "Survive this hit" in the damage card. `verify.py card` does not press that button.

## Driving it with verify.py

Preconditions: the baseline in [README.md](./README.md), then
`$V call --run $ID set_session_regulation '{"regulation":"Reg F"}' --expect mainline`.

- **Find.** Amoonguss against Adamant Flare Blitz from Incineroar:

  ```bash
  $V call --run $ID find_survival_evs '{"attacker_name":"incineroar","defender_name":"amoonguss","move_name":"flare-blitz","attacker_nature":"adamant","attacker_evs":"4/252/0/0/0/252","attacker_item":"none","defender_nature":"impish","use_smogon_spreads":false}' --expect "EVs: 236 HP / 244 Def" --expect "93.75%"
  ```

- **Check.** The same spread in a damage calc: 219 HP, and only the top roll (222) is enough:

  ```bash
  $V call --run $ID calculate_damage_output '{"attacker_name":"incineroar","defender_name":"amoonguss","move_name":"flare-blitz","attacker_nature":"adamant","attacker_hp_evs":4,"attacker_atk_evs":252,"attacker_spe_evs":252,"defender_nature":"impish","defender_hp_evs":236,"defender_def_evs":244,"use_smogon_spreads":false}' --expect "186-222" --expect '"defender_hp": 219' --expect "6.25%"
  ```

## Gotchas

- In a Champions session an EV spread string is refused with `invalid_parameter`. Set Reg F first.
- 93.75% is the default on purpose. `target_survival_chance: 100` asks for every roll.


## Champions benchmark optimizer (1.2.0)

Set `set_session_regulation` to `Reg M-D` first. Call
`design_spread_with_benchmarks` with `pokemon_name=rillaboom`,
`survive_pokemon=incineroar`, `survive_move=flare-blitz`,
`survive_pokemon_nature=adamant`, `survive_pokemon_evs=32`,
`survive_pokemon_item=none`, `survive_pokemon_ability=blaze`,
`ability=overgrow`, `item=none`. Omit nature.

Expect Impish, `minimum_investment.total=44`, nature costs Careful 63,
Impish 44, Jolly 63, Adamant 63. The completed 66-SP recommendation is
`32/0/32/0/2/0`, with 207 HP and 156 Defense.

Recalculate with `render_damage_calc`, the same attacker (Adamant,
`0/32/0/0/2/32 SP`, Blaze, no item), and Impish Rillaboom,
`32/0/32/0/2/0 SP`, Overgrow, no item; `use_smogon_spreads=false`.
Expect 158-188 damage (76.3%-90.8%), 0% OHKO. Independently:
Attack=floor((115+32+20)*1.1)=183, Defense=floor((90+32+20)*1.1)=156;
level-50 base damage=floor(floor(22*120*183/156)/50)+2=63;
random rolls, STAB 1.5 and Fire weakness 2 give 158-188.
The 44-SP minimum targets 93.75%; the completed spread happens to survive
all rolls. Do not describe every minimum recommendation as guaranteed.
