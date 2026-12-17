---
name: verify-vgc-mcp
description: Drive the real VGC MCP server over HTTP (tools/call on /mcp, plus the interactive damage card in Chromium) with offline seed data, and keep replies and screenshots as proof. Use after changing a tool, calc, speed, survival, team import, legality, the HTTP app or a ui:// card, or when asked to show that a VGC MCP feature works for a user.
---

# Verify VGC MCP

A user touches this app through an AI client: the client calls MCP tools at `/mcp` and shows the reply, or opens a
`ui://` card. So the surface is `tools/call` over HTTP, and the card in a browser. `verify.py` in this folder does
both against this checkout's `src/`. Run it from the repo root in Bash (Git Bash on Windows):

```bash
V="python .cursor/skills/verify-vgc-mcp/verify.py"
$V <command> --run <ID>
```

`<ID>` names one run, for example `speed-1`. It is also the evidence folder, so pick a new one each time.
In PowerShell 5.1 the quotes inside JSON arguments get lost: put the JSON in a file and pass `@file` instead.

Not covered here: the stdio entry point (`vgc-mcp`), the built wheel and the other three cards (the local gate smokes the
wheel and all four cards), and live data (`scripts/verify_production.py`, against a deployed server).

## Launch

`$V launch --run <ID>`

Needs `.venv` (see "Local gate" in AGENTS.md). It seeds an empty API cache with five species and two moves, starts the
real HTTP entry point on a free 127.0.0.1 port and opens an MCP session. Ready is the line
`READY http://127.0.0.1:<port>/mcp  44 tools`, usually within 20 seconds.

- **Seed:** incineroar, flutter-mane, amoonguss, koraidon, rillaboom; moonblast, flare-blitz. The numbers come from
  `tests/test_mcp_apps.py`, the abilities from `verify.py`. To test another species or move, add it there.
- **Offline:** the server's outbound proxy points at a closed port, so PokeAPI, Smogon, Limitless and Pikalytics cannot
  be reached. An unseeded name gives `api_error` after about 10 seconds, and usage tools have no data. That is the
  harness, not a bug.
- Runs with different IDs can be up at the same time: each has its own port, cache and session.

## Doctor

`$V doctor --run <ID>`

Read-only. Prints `DOCTOR OK` when `/health` carries this run's own marker (so the port is ours), `src/` has not changed
since launch, `/mcp` and `/mcp/full` list as many tools as `/health` reports, and the server log has no traceback. Run
it first, when anything looks off, and before you claim a pass.

## Drive

| Command | Does |
| --- | --- |
| `$V call --run <ID> TOOL 'JSON' --expect TEXT` | Calls a core-profile tool like a client would and prints the reply. Exits 1 if a `TEXT` is missing (repeat `--expect` for more). |
| `$V card --run <ID> --width 390` | Opens the damage card, clicks Helping Hand, then Customize matchup, Defender SpD stage -1, Recalculate (a real `tools/call`), with a screenshot after each. Needs Playwright with Chromium. |

All calls in one run share one MCP session, so the regulation and the team carry over, as they do for a user. A new
session starts in the Champions regulation that is live today: set the regulation first when you use EVs.
Recipes per feature are in [features/README.md](features/README.md).

## Evidence

`gate-artifacts/verify/<ID>/` (git-ignored; the local gate keeps this folder):

- `calls.jsonl`: every request with its full reply, in order;
- `card-<width>-1-open.png`, `-2-helping-hand.png`, `-3-recalculated-minus-1-spd.png`;
- `server.log`.

A proof:

- uses the tools and the card as a client does, never imports from `src/`;
- checks numbers you worked out or took from Pokemon Showdown's calculator, not numbers copied from this server;
- for state (team, regulation), reads it back with a second tool;
- has screenshots you opened;
- ends with `DOCTOR OK`.

## Cleanup

`$V cleanup --run <ID>`

Asks this run's server to stop (it watches for a stop file; nothing is killed by name or PID), waits until the port is
closed, deletes the scratch cache and lists the evidence, which stays. Run it after failed attempts too.

## Maintenance

When a tool, card control or reply field in the map changes, update its file in `features/` in the same change. Run
`/maintain-verification-skill` to check the whole map against the app.
