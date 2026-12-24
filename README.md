# VGC MCP

Showdown-accurate Pokémon VGC damage calcs, spreads, speed tiers and team checks, inside any AI assistant that speaks MCP.

[![CI](https://github.com/MSS23/vgc-mcp/actions/workflows/ci.yml/badge.svg)](https://github.com/MSS23/vgc-mcp/actions/workflows/ci.yml)
[![Live](https://img.shields.io/badge/live-vgc--mcp.onrender.com-brightgreen)](https://vgc-mcp.onrender.com/health)
[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)

A [Model Context Protocol](https://modelcontextprotocol.io/) server for
competitive Pokémon doubles. Ask in plain English ("does my Flutter Mane OHKO
Incineroar?") and the assistant calls the right tool and answers with the
roll, both spreads and a Showdown paste you can copy.

It covers two format systems:

- **Mainline VGC** (Regulations F, G, H, I): EVs, 252 per stat, 508 total.
- **Pokémon Champions** (Regulations M-A, M-B, M-C, M-D and later): Stat Points,
  32 per stat, 66 total, no IVs, Mega Evolution, no Tera.

The format is picked from the Pokémon you mention, so you rarely have to say
which one you mean. Stat Points you pass always mean Champions: they are
never dropped for an EV spread, and a session set to a mainline regulation
rejects them with an error.

## Try Spread Lab in Claude

Open the public example below to see a saved calculation. The HTML under
`src/vgc_mcp/ui` is a card template that expects results from an MCP host.
For interactions, try “Can Prankster Parting Shot target Incineroar?” or
“How does Expanding Force change with one target left in Psychic Terrain?”

[Open the Incineroar example](https://vgc-mcp.onrender.com/example) on a phone
or desktop without an account. The example uses the November 2026 Reg M-C
ladder sample. [Exact input for the connector](docs/spread-lab-example.json).

> Can Incineroar take Adamant Sneasler's Close Combat and Rillaboom's Wood
> Hammer in one turn, beat 65% of Rillaboom spreads and separately live
> Draco Meteor from Life Orb Salamence? Check every roll in Spread Lab.

Then ask “Keep both survival checks and raise the Speed target to 75%.
What changes if I have already lost 5 HP before the double target?”

Paste your Showdown set and your opponent's set, then ask

> Open Spread Lab. I need Rillaboom to live every roll of this Incineroar's
> Flare Blitz. Keep my existing Speed benchmark if it passes. Try for more
> damage after that. Show me what I gain and lose.

Select a cell to see the damage range or Speed margin. Compare the original,
minimum investment, offense and bulk options, then copy a Showdown set.
Paired attacks share one HP bar and resolve in the order supplied.
Independent matchups start fresh. More bulk prioritizes the worst remaining
HP across the paired and separate survival checks. Without a pair, Champions
uses balanced physical and special bulk after nature rounding.
The matrix checks up to six goals against the same opponent sets. Ask Claude
to rerun it after changing the field. Text clients get the results as well.

Open **Share result** on the build you want, choose your checks and preview
the link or Discord message. In chat, try “Share just the Speed check for
this build and hide opponent sets.” Anyone with the link can read your full
set. Opponent sets stay hidden by default, but names, tested moves, conditions
and results remain visible. Links can be edited and cannot be revoked.
The viewer loads sprites from Pokémon Showdown and offers still images.

To continue later, ask Claude to save the team and goals as a named project.
Local stdio supports projects automatically. Hosted projects require a private
connection and storage configuration. See [private projects](docs/team-projects.md)
and [benchmark priorities](docs/api-reference.md#spread-lab-and-benchmark-priorities).

---

## What it does

- **Damage calcs.** Full Gen 9 formula, checked roll for roll against
  Pokémon Showdown's calculator: Tera, weather, terrain, screens, Ruin
  abilities, spread-move reduction, multi-hit and always-crit moves, items,
  stat stages and prior chip damage. Calc one set, every common Smogon set,
  or one attacker against many defenders in many scenarios, and export the
  grid to Excel or PDF.
- **Spreads.** Minimum EVs or Stat Points to survive a hit, survive two to
  six threats at once, outspeed a target or hit a KO benchmark, with the
  nature picked for you. Every result includes a Showdown paste.
- **Speed.** Compare speeds, find the investment to outspeed, check the odds
  of outspeeding a target given its usage spreads, priority brackets,
  Tailwind and Trick Room.
- **Team legality per regulation.** Species allowlists and bans, restricted
  counts, item clause, level 50, EV or Stat Point caps and per-regulation Mega
  Stones.
- **Team import and analysis.** Paste a Showdown team or a PokePaste URL to
  get type coverage, weaknesses, synergy, speed tiers and leads, or run
  `prepare_team` for a full tournament prep report in one call (Markdown,
  JSON, Excel or PDF).
- **Usage and meta data.** Usage, common items, abilities, moves, spreads and
  teammates from Smogon's monthly stats for the active regulation, or from
  recent Limitless tournament team lists when that regulation has no Smogon
  file yet. Top tournament teams with pastes, and a Champions spread tuned
  against the live meta.
- **Battle copilot and replays.** Track a live game turn by turn and get a
  suggested next move, or analyse a public Showdown replay.
- **Learning.** VGC glossary, type matchups, beginner build checks and sample
  teams by archetype.

---

## Connect

The hosted server is free and needs no account or API key.

| Endpoint | What it serves |
|---|---|
| `https://vgc-mcp.onrender.com/mcp` | Streamable HTTP, 44 core tools (recommended) |
| `https://vgc-mcp.onrender.com/mcp/full` | Streamable HTTP, all 216 tools |
| `https://vgc-mcp.onrender.com/sse` | Legacy HTTP+SSE, for older clients |
| `https://vgc-mcp.onrender.com/health` | Up check (`started_at`, `uptime_seconds`) |
| `https://vgc-mcp.onrender.com/stats` | Per-tool call counts, errors and p50/p95 ms since the last start (in memory; no arguments or user data are kept) |

The core profile covers almost every question and keeps the tool list short,
so the model picks the right tool first time.

The server is described for the official MCP Registry in
[`server.json`](server.json) (`io.github.MSS23/vgc-mcp`, same version as the
package) and for Glama in [`glama.json`](glama.json).

> **Cold starts:** the server runs on Render's free tier. A scheduled ping
> keeps it awake, but if a request ever takes 30-60 seconds the instance was
> asleep. Retry once and it will be quick. `https://vgc-mcp.onrender.com/health`
> shows whether it is up.

### Claude (claude.ai, Claude Desktop, phone app)

1. Open **Settings → Connectors → Add custom connector**.
2. Paste `https://vgc-mcp.onrender.com/mcp` and save.
3. Start a new chat. The connector also appears in the Claude phone app
   once added.

Claude Code: `claude mcp add --transport http vgc https://vgc-mcp.onrender.com/mcp`

### ChatGPT

Custom MCP connectors need developer mode (the menu names move around
between ChatGPT releases):

1. **Settings → Apps & Connectors → Advanced settings**, turn on
   **Developer mode**.
2. Create a connector with URL `https://vgc-mcp.onrender.com/mcp` and
   authentication **None**.
3. Enable it for a chat from the composer's tools menu.

### Other MCP clients

Clients that support remote Streamable HTTP servers (Cursor, VS Code and
others) take a config like this. The exact key names vary by client:

```json
{
  "mcpServers": {
    "vgc": {
      "type": "http",
      "url": "https://vgc-mcp.onrender.com/mcp"
    }
  }
}
```

Clients that only launch local (stdio) servers can bridge with
[`mcp-remote`](https://www.npmjs.com/package/mcp-remote):

```json
{
  "mcpServers": {
    "vgc": {
      "command": "npx",
      "args": ["mcp-remote", "https://vgc-mcp.onrender.com/mcp"]
    }
  }
}
```

### Run it locally

Needs Python 3.11 or newer.

```bash
git clone https://github.com/MSS23/vgc-mcp.git
cd vgc-mcp
pip install -e .
python -m vgc_mcp.setup   # optional: adds the server to Claude Desktop's config
```

Or add it to a client config by hand (Claude Desktop:
`%APPDATA%\Claude\claude_desktop_config.json` on Windows,
`~/Library/Application Support/Claude/claude_desktop_config.json` on Mac):

```json
{
  "mcpServers": {
    "vgc": { "command": "vgc-mcp" }
  }
}
```

`vgc-mcp` serves the core tools over stdio; set `VGC_MCP_PROFILE=full` for
all of them. To run the HTTP server yourself, `pip install -e ".[remote]"`
then `vgc-mcp-http`, or `docker compose up`. See [docs/deploy.md](docs/deploy.md).

[Full setup guide and troubleshooting](docs/user-guide.md#connect-2-minutes)

---

## Example prompts

```
Does my Timid 252 SpA Flutter Mane OHKO Incineroar with Moonblast?

What does Ogerpon-Hearthflame need to survive Adamant Choice Scarf
Urshifu-Rapid-Strike's Surging Strikes?

What's the least Speed Entei needs to outspeed Choice Scarf Incineroar?

Design an Amoonguss spread that survives Flutter Mane, Chi-Yu and Urshifu.

Is this team legal for Champions? [Showdown paste]

Prep this team for a Regional: [Showdown paste]

What are the most common sets for Incineroar right now?

Analyse this replay: https://replay.pokemonshowdown.com/<id>
```

---

## Tools

Generated from the live registry. The full list, with the core tools
starred, is in [docs/tools-catalog.md](docs/tools-catalog.md) (CI fails if it
drifts from the code).

**Core profile (`/mcp`):**

| Area | Tools |
|---|---|
| Damage | `calculate_damage_output`, `calc_damage_vs_smogon_sets`, `calculate_bulk_offensive_calcs`, `calculate_move_outcomes`, `export_damage_report` |
| Spreads | `find_survival_evs`, `optimize_dual_survival_spread`, `optimize_multi_survival_spread`, `design_spread_with_benchmarks`, `verify_spread_benchmarks`, `recommend_verified_spreads` |
| Speed and stats | `compare_speed`, `find_speed_evs_to_outspeed`, `analyze_outspeed_probability`, `get_pokemon_stats` |
| Teams | `prepare_team`, `import_and_analyze`, `import_showdown_team`, `import_reference_team`, `add_pokemon_smart`, `export_team_to_paste` |
| Usage and meta | `get_usage_stats`, `get_common_sets`, `get_meta_snapshot`, `get_top_teams`, `optimise_spread_vs_meta` |
| Format and legality | `auto_detect_regulation_from_pokemon`, `set_session_regulation`, `validate_team_legality` |
| Battle copilot | `start_battle`, `record_turn`, `suggest_next_move`, `end_battle` |
| Learning | `welcome_new_user`, `show_capabilities`, `explain_vgc_term`, `analyze_replay` |
| Interactive cards | `render_damage_calc`, `render_team_card`, `render_speed_tiers` |

**Full profile (`/mcp/full`)**, grouped by module:

| Area | Count | Examples |
|---|---|---|
| Damage, chip and KO thresholds | 19 | `find_ko_evs`, `find_breakpoint`, `calculate_survival_with_chip` |
| Spreads, stats and builds | 26 | `suggest_spread`, `optimize_bulk`, `get_spread_presets`, `check_build_for_mistakes` |
| Speed and priority | 24 | speed tier lists, Tailwind and Trick Room checks, `analyze_turn_order` |
| Team building and analysis | 75 | coverage, synergy, matchups, leads, game plans, archetypes, PokePaste, sample teams |
| Usage and meta threats | 12 | `get_top_pokemon`, `suggest_teammates`, month-over-month usage |
| Regulation and legality | 19 | `list_available_regulations`, `get_format_rules`, `check_pokemon_legality` |
| Battle and replays | 6 | `get_battle_state`, `analyze_replay` |
| Learning, session and routing | 28 | glossary, stored "my Pokémon" context, `what_tool_should_i_use` |
| Private team projects | 3 | `save_team_project`, `read_team_project`, `delete_team_project` |
| Interactive cards (MCP Apps) | 4 | `render_spread_lab`, `render_damage_calc`, `render_team_card`, `render_speed_tiers` |

### Interactive cards (MCP Apps)

Four render tools draw an interactive card in the chat in clients that support
[MCP Apps](https://github.com/modelcontextprotocol/ext-apps) (Claude on web and
desktop, ChatGPT):

- `render_spread_lab` compares the original spread and proposed builds against the same goals. Select a cell to inspect the matchup and copy the set.
- `render_damage_calc`: the damage range and KO verdict first, then the HP bar with the min-max band, all 16 rolls,
  and Crit / Helping Hand / Screen toggles. All 8 combinations are computed up
  front, so the toggles work offline. A collapsible **Customize matchup** panel
  edits the move, items, abilities, natures, spreads, stat stages, Tera (not in
  Champions), weather, terrain and single/spread target; **Recalculate** runs
  the tool again through the host (`tools/call`) and tells the model the new
  matchup. Spreads follow the session regulation like `calculate_damage_output`:
  Stat Points (0-32, 66 total) in Champions, EVs in mainline, with optional
  `SP`/`EV` suffix and leading nature (`Adamant 2/32/0/0/0/32 SP`).
  **Survive this hit** (`solve_survival=true`) finds the defender's minimum
  HP + Def/SpD investment to live every roll of the shown toggle set, keeping
  its other stats; **Apply spread** puts it in the card and recalculates.
  **Ask Claude to optimize** posts the matchup to the chat (`ui/message`).
  Every edit, recalc or solve sends the full matchup to the model with
  `ui/update-model-context`. v4 adds `survival_threshold` (16/16 to 13/16
  rolls, or `avoid_2hko` with Sitrus Berry / Leftovers), freed-SP reporting,
  `solve_ko` (least Atk/SpA to OHKO or 2HKO), `speed_target` (Speed reserved
  from a Smogon usage benchmark before the bulk solve), `meta_check` (top 8
  usage attackers, 5 s limit), searchable move/item/ability pickers and `lang`
  (9 languages; localized names accepted on damage, team and Speed cards). Copy Pokepaste /
  Copy matchup buttons use the server-built `pokepaste` and `matchup_text`, a
  "Synced to Claude" pill confirms each `ui/update-model-context`, and one
  polite live region announces results for screen readers. v5 (card URIs
  `.../v5.html`) fixes the language switch (labels swap client-side at once;
  names follow through a request-token-guarded `tools/call` with an explicit
  `lang`, so a slow older answer can't land after a newer choice) and makes the
  pickers real dropdowns: moves and items open their full list on click (chevron,
  option count), abilities are a native `<select>` of the species' abilities from
  an offline table (`scripts/build_species_abilities.py`), so they never wait
  on PokeAPI or Smogon. The defender's
  Intimidate is applied to the attacker by default (`apply_intimidate`; Defiant,
  Competitive, Guard Dog, Clear Amulet, White Herb and blockers handled) with a badge and
  toggle; any explicit `attacker_stage` (0 included) overrides it.
- `render_team_card`: six slots (item, ability, Tera or Mega Stone, nature,
  EV or SP spread drawn as bars, moves) as a numbered team sheet with the regulation; an illegal team gets a badge.
- `render_speed_tiers`: a speed ladder with Normal, Tailwind and Trick Room
  views, led by your Speed and place in the order, with condition tags and speed-tie flags.

The data tools (`calculate_damage_output`, `validate_team_legality`,
`compare_speed`, ...) stay UI-free. The model does the work with them, then
calls a render tool to present the answer. Every render tool also returns the
full result as text, so other clients see the same numbers. Clicking a roll,
slot or toggle tells the model what the user is looking at. The cards are
static HTML served as versioned `ui://vgc-mcp/<card>/<version>.html` resources
(`UI_ASSET_VERSION` in `src/vgc_mcp/ui/__init__.py`; bump it whenever a card,
`bridge.js`, `base.css` or `i18n_strings.json` changes, because hosts cache by URI). Their only network
requests are Pokemon Showdown sprites (declared in each resource's CSP
`resourceDomains`): the animated GIF, then the gen5 PNG, then the dex PNG,
then a type icon. With reduced motion the PNGs come first.
Every card fills the chat width, stacks on phones (under 520px) and has
44px tap targets, in light and dark themes.

---

## Data sources

- **Smogon usage stats** (`smogon.com/stats/<month>/chaos/`): usage, common
  sets and teammates. The server finds the latest published month, uses the
  active regulation's Smogon format and rating (1630 by default, falling back
  to 1500 then 0), and reports the format, month, rating and source URL in
  every response. Chaos data ranks items, moves and spreads independently; it
  does not say which complete sets were used together.
- **Limitless tournaments** (`play.limitlesstcg.com/api`, public, no key;
  [docs](https://docs.limitlesstcg.com/developer/tournaments)): used when the
  regulation has no Smogon file yet (Reg M-D today) and always for
  `get_top_teams`. Up to 10 of the largest recent events of the regulation
  that publish team lists, cached 45 minutes. Team lists have items,
  abilities, natures and moves but no Stat Points, so `get_common_sets` and
  `get_usage_stats` take spreads from the nearest older regulation's Smogon
  file, labelled in `spreads_data_source` (`regulation_mismatch: true`) and
  `spreads_source_line`; spreads `optimise_spread_vs_meta` builds from lists
  are labelled ASSUMED. Names resolve to the listed form ("Floette" finds Mega
  Floette, reported in `resolved_from`); an ambiguous name returns
  `did_you_mean`.
- **Pikalytics** (`pikalytics.com/ai/pokedex/<format>/<species>`, the
  endpoint Pikalytics documents for AI agents): when a regulation has no
  Smogon file, its own in-game ladder spread comes first, ahead of the
  borrowed older-regulation chaos spreads. Following Pikalytics' guidelines,
  every such spread is attributed ("According to Pikalytics"), names the
  format, gives the capture date and links the Pikalytics page, in
  `spreads_source_line` and `spreads_data_sources`. The page gives the top
  nature and the top spread as separate shares, so their pairing is labelled
  as not observed (`pairing_note`). Cached 6 hours; a miss or timeout just
  falls through to the next source.
- **Which source answered.** Every usage or meta response has a
  `data_source` block and a `source_line` such as "Source: Limitless VGC, 8
  Reg M-D events (491 team lists), 2 Dec-3 Dec 2026." If only an older
  regulation's Smogon file exists, the response says so
  (`regulation_mismatch: true`).
- **PokeAPI** (`pokeapi.co`): base stats, types, abilities, moves, learnsets.
  Responses are cached on disk.
- **PokePaste** (`pokepast.es`) and **Showdown replays**
  (`replay.pokemonshowdown.com`): fetched only when you give a link.
- **Regulation data** ships in the repo:
  [`regulations.json`](src/vgc_mcp_core/data/regulations.json) holds each
  regulation's dates, rules, rosters, bans and legal Mega Stones.

## Regulation freshness

There is no hard-coded "current regulation". Each regulation in
[`regulations.json`](src/vgc_mcp_core/data/regulations.json) has a
`start_date` and `end_date`, and the default is the one whose window contains
today. For Champions, that means the server switches to the next regulation
on its official start time with no deploy. If the newest regulation's window
has ended and its successor is not in the file yet, the newest one stays the
default.

- To see which regulation is live, ask the assistant ("which regulation are
  you using?"), which calls `get_current_regulation_info`.
- Saying "Reg F", "Reg MB", "Champions" or naming a Mega switches the
  regulation for your session only.
- A weekly GitHub Action checks Smogon for formats the file does not know and
  opens a PR with a provisional entry. Maintainers then load the official
  roster: see [docs/regulation-updates.md](docs/regulation-updates.md).

---

## Correctness

Damage is checked against Pokémon Showdown's calculator (`@smogon/calc`). An
oracle suite pins 2,037 exact-roll cases from `@smogon/calc 0.11.0`, and an
integer-formula grid checks both EV and Stat Point stats. Supported mechanics
and known limits: [docs/preparation-workflows.md](docs/preparation-workflows.md#mathematical-scope).

| Source | Earth Power, Timid Life Orb Sheer Force Landorus vs Adamant Entei |
|---|---|
| Pokémon Showdown | 149-177 (78.4-93.1%), guaranteed 2HKO |
| VGC MCP | 149-177 (78.4-93.1%), guaranteed 2HKO |

---

## Project layout

```
src/
├── vgc_mcp_core/   # shared library: calc, models, API clients, rules, data
└── vgc_mcp/        # MCP server; tool modules in tools/ are auto-discovered
    └── profiles.py # which tools /mcp serves (core) vs /mcp/full
```

Python 3.11+, `mcp`, `httpx`, `pydantic`, `diskcache`, `openpyxl`, `fpdf2`.

## Documentation

| For | Doc |
|---|---|
| Using it | [User guide](docs/user-guide.md), [FAQ](docs/faq.md), [Prep workflows](docs/preparation-workflows.md) |
| Self-hosting | [Deploy](docs/deploy.md), [CI/CD](docs/ci-cd.md) |
| Contributing | [CONTRIBUTING.md](CONTRIBUTING.md), [Development](docs/development.md), [Architecture](docs/technical-guide.md), [New regulation](docs/regulation-updates.md), [Local gate](AGENTS.md#local-gate) (run before merging) |
| MCP client builders | [API reference](docs/api-reference.md), [Tool catalog](docs/tools-catalog.md) |

## License

MIT, see [LICENSE](LICENSE). Bugs and requests:
[GitHub issues](https://github.com/MSS23/vgc-mcp/issues).


### Optimizer update: 1.2.0

Ask for a spread that survives a specific attack, then verify it with the
damage calculator. Champions searches account for Stat Points and natures.
The meta optimizer compares useful natures and reserves Speed before bulk.
It reports assumptions and missed targets; 93.75% survival is not a guarantee.
See the [optimizer contract](docs/api-reference.md#optimizer-guarantees-in-120).
