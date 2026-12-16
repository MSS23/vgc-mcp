# VGC MCP verification map

The maintained recipes for proving what a user of the VGC MCP server sees. Read this page, then the feature's file.

## Baseline preconditions

- `V="python .cursor/skills/verify-vgc-mcp/verify.py"`, run from the repo root in Bash.
- `$V launch --run $ID` printed `READY`, and `$V doctor --run $ID` prints `DOCTOR OK`.
- Only the seeded species and moves exist (see Launch in [SKILL.md](../SKILL.md)).
- Never drive a server that this run did not start.

## Driving conventions

- Commands are literal. `--expect` is the assertion: the command exits 1 when the text is missing.
- Each recipe sets its regulation first, because the session keeps the last one.
- Pass `"use_smogon_spreads": false` and full spreads: there is no usage data offline.

## Proof and skip reporting

- `calls.jsonl` holds each request and reply. Name the run ID and the sub-feature IDs you drove.
- Report an entry point you did not drive as not verified, with the reason.

## Features

- [Damage calculation](./damage-calc.md): damage, KO verdict and pastes, in EVs and in Champions Stat Points.
- [Damage card](./damage-card.md): the interactive card, its toggles and its recalculation.
- [Speed comparison](./speed.md): who moves first, with Tailwind and Trick Room.
- [Survival spread](./survival.md): the least bulk that survives one hit.
- [Team import and legality](./team.md): paste in, legality verdict, paste out.
