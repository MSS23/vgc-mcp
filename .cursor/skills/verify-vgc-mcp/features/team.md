# Team import and legality

A player pastes a Showdown team, learns whether it is legal, and copies it back out.

## Sub-features

- `team-import`: each Pokemon in the paste is added.
- `team-legal`: a legal and an illegal verdict, with the reason.
- `team-export`: the paste that comes back has the same sets.

## How to get to it (user POV)

- Paste a team in the chat; the assistant calls `import_showdown_team`, then `validate_team_legality`.
- Ask for the team back; it calls `export_team_to_paste`.

## Driving it with verify.py

Preconditions: the baseline in [README.md](./README.md), then
`$V call --run $ID set_session_regulation '{"regulation":"Reg F"}' --expect mainline`.

- **Import.**

  ```bash
  $V call --run $ID import_showdown_team '{"clear_existing":true,"paste":"Flutter Mane @ Choice Specs\nAbility: Protosynthesis\nTera Type: Fairy\nEVs: 4 HP / 252 SpA / 252 Spe\nTimid Nature\n- Moonblast\n\nIncineroar @ Sitrus Berry\nAbility: Intimidate\nEVs: 252 HP / 4 Atk / 252 SpD\nCareful Nature\n- Flare Blitz"}' --expect 'imported_count\": 2'
  ```

- **Legal.** `$V call --run $ID validate_team_legality '{"regulation":"reg_f"}' --expect "Team is legal for Regulation F"`
- **Not legal.** `$V call --run $ID validate_team_legality '{"regulation":"reg_mc_champs"}' --expect "Not legal in Champions Regulation MC: flutter-mane"`
- **Export.** This is the second view of the stored team:

  ```bash
  $V call --run $ID export_team_to_paste --expect "Flutter Mane @ Choice Specs" --expect "EVs: 252 HP / 4 Atk / 252 SpD" --expect "Tera Type: Fairy"
  ```

## Gotchas

- These tools reply with JSON inside a text block, so quotes are escaped in the printed reply.
- The team lives in the MCP session. A new run starts with no team.
