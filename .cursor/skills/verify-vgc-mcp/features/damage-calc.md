# Damage calculation

A player asks "does X KO Y with this move?" and gets a one-line verdict, the damage range and both spreads.

## Sub-features

- `damage-ev`: mainline calc with EVs.
- `damage-sp`: the same calc in Champions Stat Points; 252 EVs and 32 SP must give the same damage.
- `damage-paste`: both spreads come back as Showdown pastes.

## How to get to it (user POV)

- Ask the assistant a damage question; it calls `calculate_damage_output`.
- Open the interactive card, see [Damage card](./damage-card.md).

## Driving it with verify.py

Preconditions: the baseline in [README.md](./README.md).

- **Mainline.** Set the regulation, then calculate:

  ```bash
  $V call --run $ID set_session_regulation '{"regulation":"Reg F"}' --expect mainline
  $V call --run $ID calculate_damage_output '{"attacker_name":"flutter-mane","defender_name":"incineroar","move_name":"moonblast","attacker_nature":"timid","attacker_spa_evs":252,"attacker_spd_evs":4,"attacker_spe_evs":252,"defender_nature":"careful","defender_hp_evs":252,"defender_def_evs":4,"defender_spd_evs":252,"use_smogon_spreads":false}' --expect "66-78 (32.6%-38.6%)" --expect "chance to 3HKO" --expect "EVs: 252 SpA / 4 SpD / 252 Spe"
  ```

  By hand: SpA 187 into SpD 156 at 95 BP gives 52 before rolls, 44 to 52 with rolls, 66 to 78 with STAB, out of 202 HP.
- **Stat Points.** Same matchup in Champions:

  ```bash
  $V call --run $ID set_session_regulation '{"regulation":"Champions"}' --expect champions
  $V call --run $ID calculate_damage_output '{"attacker_name":"flutter-mane","defender_name":"incineroar","move_name":"moonblast","attacker_nature":"timid","attacker_sps":"0/0/0/32/2/32","defender_nature":"careful","defender_sps":"32/0/2/0/32/0","use_smogon_spreads":false}' --expect "66-78 (32.6%-38.6%)" --expect "SPs: 32 SpA / 2 SpD / 32 Spe"
  ```

## Gotchas

- The percentage is cut, not rounded: 66 / 202 is 32.67% and shows as 32.6%.
- Without `defender_ability` the first listed ability is used, so Incineroar shows Blaze, not Intimidate.
