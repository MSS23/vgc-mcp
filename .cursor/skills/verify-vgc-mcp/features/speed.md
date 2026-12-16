# Speed comparison

A player asks "am I faster than X?" and learns who moves first, with both Speed stats.

## Sub-features

- `speed-plain`: raw Speed decides.
- `speed-tailwind`: Tailwind doubles one side.
- `speed-trick-room`: the slower Pokemon moves first.

## How to get to it (user POV)

- Ask the assistant a speed question; it calls `compare_speed`.

## Driving it with verify.py

Preconditions: the baseline in [README.md](./README.md), then
`$V call --run $ID set_session_regulation '{"regulation":"Reg F"}' --expect mainline`.

- **Plain.** Flutter Mane 205, Incineroar 80:

  ```bash
  $V call --run $ID compare_speed '{"pokemon1_name":"flutter-mane","pokemon1_nature":"timid","pokemon1_speed_evs":252,"pokemon1_item":"none","pokemon2_name":"incineroar","pokemon2_nature":"careful","pokemon2_speed_evs":0,"pokemon2_item":"none"}' --expect '"moves_first": "flutter-mane"' --expect '"final_speed": 205' --expect '"final_speed": 80'
  ```

- **Tailwind.** Koraidon (Jolly, 205) against Amoonguss (50) with Tailwind, 100. Amoonguss still moves second:

  ```bash
  $V call --run $ID compare_speed '{"pokemon1_name":"koraidon","pokemon1_nature":"jolly","pokemon1_speed_evs":252,"pokemon1_item":"none","pokemon2_name":"amoonguss","pokemon2_nature":"calm","pokemon2_speed_evs":0,"pokemon2_item":"none","tailwind_side":"pokemon2"}' --expect '"moves_first": "koraidon"' --expect '"final_speed": 100'
  ```

- **Trick Room.** The plain call plus `"trick_room":true`:

  ```bash
  $V call --run $ID compare_speed '{"pokemon1_name":"flutter-mane","pokemon1_nature":"timid","pokemon1_speed_evs":252,"pokemon1_item":"none","pokemon2_name":"incineroar","pokemon2_nature":"careful","pokemon2_speed_evs":0,"pokemon2_item":"none","trick_room":true}' --expect '"moves_first": "incineroar"' --expect "under Trick Room"
  ```

## Gotchas

- An omitted nature, Speed or item is filled from usage data, which is not there offline. Pass all three.
- `winner` is the faster Pokemon even under Trick Room. `moves_first` is the answer to check.
