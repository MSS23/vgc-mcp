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
