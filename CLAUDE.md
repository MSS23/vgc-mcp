# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Project Overview

**Objective:** Give competitive Pokémon players exact answers (damage, spreads, speed, team prep) inside the AI assistant they already use, for both mainline VGC and Pokémon Champions, readable on a phone. **Success:** Calcs match Pokémon Showdown's calculator roll for roll; the format is detected without the user asking; the model picks the right tool first time; the hosted server stays free.

Product, design and threat-model rules: [docs/PRODUCT.md](docs/PRODUCT.md), [docs/DESIGN.md](docs/DESIGN.md), [docs/SECURITY.md](docs/SECURITY.md).

VGC MCP Server - A Model Context Protocol server for Pokemon VGC (Video Game Championships) team building. Provides 216 tools for damage calculations, stat analysis, team management, and competitive play optimization. Clients see a 44-tool **core profile** by default (`/mcp`); `/mcp/full` or `VGC_MCP_PROFILE=full` serves all 216. The total is pinned once, as `FULL_TOOL_COUNT` in `src/vgc_mcp/profiles.py`; tests check the registry, README and this file against it, and the local gate checks `docs/tools-catalog.md`.

Supports two parallel format systems:
- **Mainline VGC** (Reg F/G/H/I) — classic EV system, 0-252 per stat / 508 total
- **Pokemon Champions VGC** (Reg MA/MB/MC/MD; the default is whichever is live by date, MD today) — Stat Point system, 0-32 per stat / 66 total

Each `PokemonBuild` carries a `format_system` flag (`"mainline"` default or
`"champions"`); `calculate_all_stats` and damage calc dispatch on it
automatically. All existing mainline tools and tests remain unchanged.

## Keeping docs alive

Docs are part of the change, not a follow-up. `scripts/hooks/check_docs.py` runs
as the Claude Code Stop hook, before every `git commit` (Claude hook and
`.githooks/pre-commit`), and in the local gate. It blocks on: behaviour changed
under `src/` without a `CHANGELOG.md` line, a stale `docs/tools-catalog.md`, a
broken Markdown link, or a wrong tool count. It also lists the docs that usually
describe the code you touched (`DOC_MAP` in the script); update them or say why
not. When a new area of code gets its own doc, add it to `DOC_MAP`. Durable
project state (decisions, plan progress) also goes to the owner's Notion, per
the global instructions; repo docs are the shared record for everyone else.

## Safety hooks

`scripts/hooks/safety-guard.mjs` checks every shell and file tool call before it
runs, and `.githooks/pre-push` runs the local gate before a push. See AGENTS.md
"Safety hooks" for the rules; never work around a refusal.

## Commands

```bash
# Local gate: run before merging to dev (see AGENTS.md "Local gate")
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1

# Install (editable mode)
pip install -e .

# Run server
python -m vgc_mcp
# or after install:
vgc-mcp

# Run all tests
python -m pytest tests/ -v

# Run single test file
python -m pytest tests/calc/test_damage.py -v

# Run specific test
python -m pytest tests/calc/test_matchup.py::TestSingleMatchup::test_type_advantage_improves_matchup -v

# Run with coverage
python -m pytest tests/ --cov=vgc_mcp

# Linting
ruff check src/
ruff format src/

# Type checking (strict; the gate enforces the ratcheting MYPY_BASELINE in ci.yml)
mypy src/vgc_mcp_core src/vgc_mcp

# Regenerate tool catalog (the local gate fails if out of date)
python scripts/build_catalog.py

# Check live Showdown sprites for every Pokemon legal today (network)
python scripts/check_sprites.py

# Check Smogon for a VGC/Champions format regulations.json doesn't know; add a
# provisional entry (a manual GitHub Action opens a PR with the same script)
python scripts/sync_regulations.py --dry-run

# Add a Champions regulation from its official roster (superset of --parent;
# prints Mega stubs and a follow-up checklist). See docs/regulation-updates.md
python scripts/apply_regulation.py --code reg_md_champs --name "Champions Regulation MD" \
  --start <ISO UTC> --end <ISO UTC, exclusive> --parent reg_mc_champs --legal-list roster.txt --dry-run
```

## Architecture

### Repository Layout

This project is the **plain-MCP** VGC server (no MCP-UI dependency). MCP-UI
versions live in a sibling project that builds on top of this one's `core`.

```
src/
├── vgc_mcp_core/         # SHARED LIBRARY — all calc/data/IO logic lives here
│   ├── api/              # External API clients (pokeapi, smogon, pokepaste, cache)
│   ├── calc/             # Pure calculation functions (damage, stats, speed, matchup, ...)
│   ├── models/           # Pydantic data models (PokemonBuild, Move, Team)
│   ├── team/             # TeamManager, TeamAnalyzer, core_builder, validation
│   ├── rules/            # VGC format rules and legality (regulation_loader, item_clause)
│   ├── formats/          # Showdown paste import/export
│   ├── data/             # Static VGC data (glossary, sample teams, spread presets)
│   ├── diff/             # Team diff models and reasoning
│   ├── export/           # Excel/PDF damage report generators
│   ├── state/            # BuildStateManager, BattleStateManager
│   ├── tools/            # Shared tool handlers (pure functions returning dicts)
│   ├── utils/            # errors, fuzzy matching, normalize, synergies, verdicts
│   ├── validation/       # learnset validation
│   ├── presentation.py   # MCP server `instructions=` block (phone-width output rules)
│   └── config.py         # Settings (API URLs, VGC defaults, EV limits)
│
└── vgc_mcp/              # MCP server (216 tools) — entry: vgc-mcp / vgc-mcp-http
    ├── server.py         # FastMCP setup, registration, core + full servers, HTTP app
    ├── profiles.py       # CORE_TOOLS (served at /mcp) and FULL_TOOL_COUNT
    ├── ui/               # MCP Apps cards (ui://vgc-mcp/<card>/<UI_ASSET_VERSION>.html) for render_tools.py
    └── tools/            # Thin register_*_tools(mcp, deps) wrappers
                          # Auto-discovered by tools/__init__.py
```

**MCP Apps (interactive cards)**: `render_damage_calc`, `render_team_card` and
`render_speed_tiers` (`tools/render_tools.py`) are the only tools with `_meta.ui`.
Never add UI meta to a data tool. Render tools reuse the data engines, return a
`CallToolResult` with `structuredContent` plus a Markdown text block holding
every displayed value, and point at static `ui/*.html` cards (bridge and CSS
inlined at load, data rendered with `textContent` only). The only network
fetch is Showdown sprites (`ui/sprites.py`: `sprite_urls` is the ani GIF ->
gen5 PNG -> dex PNG chain, `sprite_url` its first entry), allowed by
`_meta.ui.csp.resourceDomains` on each resource; `<img>` is built in JS and
walks the chain on error, ending on a monogram (PNGs first under reduced
motion). Damage percentages go through `pct_of`/`fmt_pct` (truncate
like the engine), mirrored by `pctOf`/`fmtPct` in the card.
`_build_core_server` copies resources so `/mcp` serves the cards.
Card URIs carry `UI_ASSET_VERSION` (`ui/__init__.py`) because hosts cache by
URI: bump it and the recorded hash in `tests/test_mcp_apps_v3.py` whenever any
`ui/*` asset changes. The damage card's Customize panel re-calls
`render_damage_calc` via `tools/call` (`VGCApp.callTool` in `bridge.js`) with
the payload's `inputs`; spreads go through `parse_spread`, which picks SP vs EV
with the same `detect_champions_format` the engine uses and passes SPs as
`*_sps` (never as `*_evs`, which the engine would convert). The card's
Survive button passes `solve_survival=true`; `render_tools.solve` searches HP x
Def/SpD on the same engine call with the card's resolved `inputs` (no new tool,
so no UI meta on a data tool). v4 modes on the same tool: `survival_threshold`
(staircase walk, <= `SOLVER_CALL_LIMIT` engine calls), `solve_ko` (binary
search, <= `KO_CALL_LIMIT`), `speed_target` (`resolve_speed_target`, from
`get_speed_distribution`) and `meta_check` (`run_meta_check`, `META_DEADLINE_S`);
two-hit odds live in `vgc_mcp_core/calc/roll_math.py`. v5: a language switch
relabels every `data-i18n` / `data-i18n-aria` node and rebuilds the JS-built
labels from the current form (`applyLanguage`), then re-calls the tool with the
explicit `lang`; `S.seq` tokens drop superseded responses (bumped even when an
invalid form blocks the call), `S.byLang` keeps one copy per language tagged with
every tool argument but `lang` (`sigOf`; solver flags read from the payload by
`solverArgs`; reused only on a full match, and a language switch re-runs the
solvers on screen),
and the sync pill repaints from stored state (`paintSync`). Abilities come from
`vgc_mcp_core/data/abilities.py::species_abilities` (offline
`species_abilities.json`, rebuilt only by `scripts/build_species_abilities.py`);
each editor option source has its own `OPTIONS_DEADLINE_S` bound. Languages: `ui/i18n.py`
maps localized names to canonical ids before the engine; labels live in
`ui/i18n_strings.json` (inlined into every card, every key in all 9 languages);
names in `ui/i18n_names.json`, rebuilt only by `scripts/build_i18n_names.py`.
Wrap every `A.updateModelContext(...)` in `A.trackSync(...)` (sync pill), speak
through `A.announce` (each card has exactly one `aria-live` region), and copy
server-built text (`pokepaste`, `matchup_text`, via `set_paste`) with `A.copyText`.
Intimidate: `ability_helpers.intimidate_effect` is the one rule set; the card
auto-applies it (`apply_intimidate`; an explicit `attacker_stage`, even 0, wins; `None` = auto) by passing
`apply_defender_intimidate=True` to `calculate_damage_output`, whose default
stays False so existing callers and tests are unchanged; there too an explicit stage
(even 0) is final. Card recalcs pass `canonical_inputs=true` so English ids are never re-read as localized names.

**Where to put new code:**
- New calc/data logic → `vgc_mcp_core/`
- New tool handler logic → `vgc_mcp_core/tools/<area>_handlers.py`
- New tool registration → `vgc_mcp/tools/<area>_tools.py` (thin wrapper)
  — auto-discovered, no edit to `server.py` required. Bump `FULL_TOOL_COUNT`
  in `vgc_mcp/profiles.py`, regenerate the catalog, and add the tool to
  `CORE_TOOLS` only if most users need it.

### Key Patterns

**Tool Registration**: Each `tools/*_tools.py` exports a `register_*_tools(mcp, ...)` function that decorates async functions with `@mcp.tool()`. Dependencies (pokeapi, team_manager, etc.) are passed in. The full server auto-discovers all `register_*_tools` modules in `vgc_mcp/tools/` — see `vgc_mcp/tools/__init__.py`.

**Error Handling**: Always use `vgc_mcp_core/utils/errors.py` helpers — never raw `{"error": "..."}` returns. Tools enforce this contract:
```python
from vgc_mcp_core.utils.errors import pokemon_not_found_error, api_error, error_response, ErrorCodes
from vgc_mcp_core.utils.fuzzy import suggest_pokemon_name

# Good - structured error with suggestions
suggestions = suggest_pokemon_name(pokemon_name)
return pokemon_not_found_error(pokemon_name, suggestions)

# Good - generic structured error
return error_response(ErrorCodes.INVALID_PARAMETER, "Maximum 4 moves supported")

# AVOID - raw error strings (clients can't branch on these)
return {"error": f"Pokemon not found: {name}"}  # Don't do this
```

**Name Normalization**: One canonical module — `vgc_mcp_core/utils/normalize.py`. It exposes `normalize_pokemon`, `normalize_move`, `normalize_item`, `normalize_ability`, plus the `ITEM_ALIASES` / `ABILITY_ALIASES` dicts for Smogon's concatenated format. Do not re-implement these per-file.

Errors carry one `next_step` (the first suggestion) and at most three
`suggestions`, so a retry fits on a phone screen. `api_error(str(e))` is the
catch-all form for unexpected exceptions.

**Building Pokemon**: Never call `PokemonBuild(...)` in a tool module. Use
`vgc_mcp_core/tools/build_helpers.py::build_pokemon`, which takes an
allocation as a spread object, a dict, or the `"HP/Atk/Def/SpA/SpD/Spe"`
slash string and returns a format-correct build (EVs for mainline, Stat
Points for Champions).

**Format detection**: Calc, spread and stat tools call the read-only
`vgc_mcp_core/rules/format_detect.py::detect_champions_format`. Build, team
and import flows call `auto_detect_champions_format`, which may set the
session regulation. Do not add private `_detect_champions` helpers. A tool
that takes Stat Points passes `sp_spread=True` when the caller supplied any;
SPs force Champions, and a False result then means an explicit mainline
session, so return `INVALID_PARAMETER` rather than dropping the SPs.

**Damage modifiers**: Build `DamageModifiers` with
`DamageModifiers.from_scenario(...)` (weather, terrain, screens, stages,
Intimidate, Tera, Helping Hand, crits) instead of field by field.

**Response contract**: Calc tools return `headline`, `spreads_used`,
`data_source` and `showdown_paste` via
`vgc_mcp_core/tools/response_contract.py::apply_contract`, and annotate
`-> CalcResult` so clients get a typed output schema. `CalcResult` allows
extra fields, so tools keep their full payload.

**Pydantic Models**: All data structures use Pydantic for validation. `PokemonBuild` is the central model containing base stats, nature, EVs, IVs, item, ability, and tera type.

**Calculations**: `vgc_mcp_core/calc/` modules are pure functions. `calc/damage.py` implements the Gen 9 damage formula with all modifiers (STAB, type effectiveness, weather, terrain, screens, items).

### Type Chart

Located in `vgc_mcp_core/calc/modifiers.py`. Key mechanics:
- Fire is super effective against Steel (2x), not resisted
- Fire resists Fire (0.5x)
- Type effectiveness stacks for dual types (0.25x to 4x)

### VGC Defaults

- Level 50 (standard VGC)
- Mainline: 508 max total EVs, 252 per stat
- Champions Reg MA: 66 max total Stat Points, 32 per stat
- Doubles format (spread moves get 0.75x multiplier)

### Pokemon Champions Reg MA/MB/MC — Stat Point System

Champions builds use `StatPointSpread` (in `models/pokemon.py`) instead of
`EVSpread`. Field names match canonical stat names; the NCP (Nimbasa City Post
damage calculator) setdex JSON abbreviations (`hp/at/df/sa/sd/sp`) round-trip
via `StatPointSpread.from_sps_dict()` / `.to_sps_dict()`.

**Stat formula** (level 50, official closed form per Bulbapedia):
`HP = Base + SP + 75`, `Stat = floor((Base + SP + 20) × Nature)`. Our
implementation substitutes `SP*2` into the `floor(EV/4)` slot of the mainline
formula with IV=31 — bit-for-bit identical. 1 SP = 8 EVs of effectiveness;
32 SP is exactly 252 EVs (Flutter Mane Timid 32 SP = 205 Speed, identical to
mainline); HOME transfer conversion is `SP = (EVs+4)/8`.

**Champions has no IVs** — every Pokemon acts as 31 IV in all stats, and they
cannot be lowered (no 0-Spe Trick Room / 0-Atk confusion tech). Natures are
called "Stat Alignments" in-game but work identically (+10%/-10%). Champions
has **Mega Evolution** (one per battle) and **no Terastallization**.

**Champions Mega abilities**: `calc/mega_evolution.py::MEGA_FORM_ABILITY` holds
every Mega's post-Mega ability (keys match `species_abilities.json`). The eight
Champions signature abilities live in `calc/damage.py`: Dragonize
(`ATE_ABILITIES`), Eelevate (`IMMUNITY_ABILITIES`), Fire Mane (1.5x Fire BP),
Aura Guard (0.5x contact taken, Mold-Breaker-suppressible), Mega Sol (user's
moves use sun unless primal weather), Special Order (+1 SpA on entry, like
Intrepid Sword), Piercing Drill (1/4 damage through Protect, only when the
caller sets `DamageModifiers.target_protected`). Spicy Spray, Water Compaction,
Thermal Exchange and the KO boost of Eelevate have no damage effect.

**Where to dispatch by format**:
- `calc/stats.py::calculate_all_stats(pokemon)` — automatic, reads `pokemon.format_system`
- `calc/damage.py::calculate_damage(...)` — automatic via `calculate_all_stats`
- Showdown paste: parser detects `SPs:` vs `EVs:`; the exporter writes
  Champions Stat Points on an `EVs:` line, as a team sheet does
  (`stat_label="SPs"` on `export_team_to_paste` / `export_pokemon_to_paste`
  switches the label). Official Showdown Champions pastes reuse the `EVs:` line
  with SP-scale numbers — `parsed_to_pokemon_build` reinterprets such a line as
  SPs when the format resolves to Champions (see `evs_line_looks_like_sps`)
- Smogon usage: `SmogonStatsClient` collects each format's declared
  `default_smogon_rating` from `regulations.json` and always falls back to rating
  1500 then 0. (Every regulation, including `reg_ma_champs`, currently declares
  1630.) Champions spreads are tagged with
  `format_system: "champions"` and stored under the `sps` key

**Champions optimization primitives** live in `calc/champions_optimization.py`
(parallel to mainline `bulk_optimization.py` / `hp_optimization.py`):
- `find_speed_sps_to_outspeed(base, target, nature, ...)` → minimum SP
- `find_optimal_hp_sps(base_hp, item)` → HP-number ranking under SP grain
- `find_bulk_sps_to_survive(base_hp, base_def, raw_dmg)` → cheapest HP+Def SP allocation
- `validate_sp_allocation(dict)` → 32/66 cap enforcement

**Reg MA/MB/MC/MD legality**: `regulations.json::reg_ma_champs` uses an explicit
`legal_pokemon` allowlist (186 species from Serebii); `reg_mb_champs` is a
standalone 208-species list (a superset of MA's — 22 MB-only additions);
`reg_mc_champs` (live 2026-09-09T02:00Z to 2026-12-02T02:00Z exclusive, Smogon format
`gen9championsvgc2026regmc`) is a 232-species list (MB + 24, incl. Rillaboom,
Cinderace, Inteleon, Indeedee, Baxcalibur, Salamence, Golisopod) with six new
Megas (Salamence, Baxcalibur, Golisopod, Absol Z, Garchomp Z, Lucario Z — all
present in PokeAPI). `reg_md_champs` (current default, live
2026-12-02T02:00Z to 2027-03-03T02:00Z exclusive, Smogon format
`gen9championsvgc2026regmd`, Version 1.3.0) is MC + 23 = 255 species, the first
Sub Legendaries (Heatran, Latias, Latios, the Regis, the Swords of Justice) plus
Tatsugiri, Dondozo, Flygon and others, with four new stones (Heatranite,
Tatsugirinite, Latiasite, Latiosite) for 85. Sub Legendaries are not restricted
(`restricted_limit` 0). Dates: M-A 2026-04-08 to 06-16, M-B 06-17 to 09-08.
`regulations.json` has no `current_regulation` pin: the default is the reg whose
`start_date`/`end_date` window contains now (`RegulationConfig.active_regulation`;
an end bound may be a UTC timestamp; after the last reg ends the newest
started one stays the default, so M-D stays live until M-E is added). Each Champions reg lists its
`legal_mega_stones`; mainline regs allow none (`is_mega_stone_legal`, checked by
`validate_team_rules`). Reg F allows 0 restricteds. Generic "Champions" wording,
Megas, held Mega Stones and Stat Point spreads resolve to the Champions reg live
today (`regulation_router._champions_code`),
and "Reg MX" / "MX" phrasings resolve by pattern, so a regulation added only to
`regulations.json` works end to end. Code and copy never name the current
reg: `regulation_uses_champions` reads `format_system`, and tests about "the
reg live today" compare against the `live_champions_code` fixture
(`tests/conftest.py`), not a literal. `tests/champions/test_regulation_agnostic.py`
injects a fake live Champions reg to keep it that way. `scripts/sync_regulations.py` (run by hand through
`.github/workflows/sync-regulations.yml`, which opens a PR) appends such entries
flagged `"provisional": true` with a usage-derived roster; verify against the
official list before dropping the flag. Older regs stay reachable via explicit
"Reg MB" / "Reg MA". Use
`RegulationConfig.is_pokemon_legal(name, "reg_md_champs")`
rather than `is_pokemon_banned`, since banlist mode doesn't apply to allowlist
regulations. All four enforce item clause, level 50, and the 32/66 SP
caps (`sp_per_stat_max` / `sp_total_max`), and ban Throat Spray via
`banned_items` (`RegulationConfig.is_item_banned`, checked by
`validate_team_rules`).

### Speed and other mechanics notes

- Use `calc/effective_speed.py::effective_speed` for any speed comparison
  (Mega form Speed for a held Mega Stone, Choice Scarf, Iron Ball, Tailwind,
  paralysis, stages, weather/terrain abilities; `move_order` handles Trick
  Room). Never compare raw stats. `compare_speed`,
  `analyze_outspeed_probability`, `prepare_team` and `render_speed_tiers` use it.
- `prepare_team` on a reg with no chaos file (Reg M-D) takes opponents from
  Limitless lists and spreads from the labelled spreads source; a Champions
  paste with no SPs lines is filled from the most common spread and listed in
  `assumptions`.
- Last Respects: `calculate_damage_output(fainted_allies=0-5)` sets
  `DamageModifiers.fainted_party_count` (BP 50 + 50 each, max 300) and returns
  a `move_note`; omitted, it adds `last_respects_scaling` for 0-3.
- Champions has no Tera, so a 2.0x STAB there is labelled "Adaptability"; the
  mainline label stays "Tera/Adaptability".

### Critical Hits and Ruin Abilities

**IMPORTANT**: Ruin abilities (Sword of Ruin, Beads of Ruin, Tablets of Ruin, Vessel of Ruin) are **ability-based field effects**, NOT stat stage changes. They **always apply**, even on critical hits.

- **Critical hits ignore stat stage changes** (e.g., Intimidate's -1 Atk, Calm Mind's +1 SpD)
- **Critical hits do NOT ignore Ruin abilities** — Sword of Ruin's 0.75x Defense reduction still applies on crits
- This means moves like Surging Strikes (always crits) still benefit from Chien-Pao's Sword of Ruin
- The damage calc auto-detects Ruin abilities from attacker/defender ability names

**Do NOT tell users that Ruin abilities are bypassed by critical hits. This is incorrect.**

## Testing

Tests use pytest with `asyncio_mode = "auto"`. Common fixtures in `tests/conftest.py`:
- `team_manager` - Fresh TeamManager instance
- Sample stats fixtures: `flutter_mane_stats`, `dragapult_stats`, etc.

Test files mirror the module structure. Many tests create Pokemon inline:
```python
def make_pokemon(name, types, base_hp=80, ...):
    return PokemonBuild(
        name=name,
        base_stats=BaseStats(hp=base_hp, ...),
        nature=Nature.SERIOUS,
        evs=EVSpread(),
        types=types
    )
```

## Dependencies

- `mcp` - Model Context Protocol framework
- `httpx` - Async HTTP client for APIs
- `pydantic` - Data validation
- `diskcache` - Persistent API caching

## Deployment

Production runs on Render's free plan (`render.yaml`): `vgc-mcp-http` on the
`main` branch, deployed by hand only (`autoDeployTrigger: off`; GitHub
workflows do not run on pushes either, see AGENTS.md "Local gate"). The free instance sleeps after 15 minutes
idle (the keep-alive workflow was removed; an external `/health` pinger is the
zero-cost fix, see docs/deploy.md). Sessions are in-memory, so
`http_middleware.SessionTolerantMCP` serves requests with a missing or dead
`Mcp-Session-Id` statelessly instead of 400/404. On such a rescued request any
tool that reaches `team_manager`/`build_manager`/`battle_manager` answers
`session_lost` ("reconnect and import the team again") instead of using a fresh
empty team (`SessionRegistry.current()` refuses, `guard_session_lost` shapes the
error); tools that take everything in their arguments still work, and a tool that
uses the team only as optional context must guard it with `session_rescued()`.
`get_regulation_config()` gives a rescued call a per-request default config (never
stored); explicit setters call `refuse_if_rescued()`. Never flip the app to
`stateless_http=True` (that drops team/build/regulation state on every call).
`scripts/verify_production.py --expected-sha <sha>` waits for that revision and
smoke-tests `/mcp` (core profile) and `/mcp/full` (every tool).
`http_middleware.LegacyDiscoverMiddleware` answers a lone MCP 2026-07-28
`server/discover` request with JSON-RPC -32601 and the SDK's supported
versions, so clients fall back to `initialize`; do not advertise 2026-07-28
until the SDK supports it. `telemetry.py` logs one JSON `tool_call` line per
call (no arguments, results, ids, IPs or user agents) and backs `GET /stats`
(in-memory, resets on spin-down; per tool it counts `error_types` by code and
`stale_data`, answers built on an older regulation's Smogon file or a stale
Limitless snapshot); it is wired in `create_http_app` only, never
stdio, whose stdout is the protocol. `.github/workflows/wake.yml` pings
`/health` at 06:40/06:55 UTC and, on Mondays, runs `scripts/check_sprites.py`
(every species and Mega legal today must resolve to a Showdown sprite; fix a
failure with an alias in `ui/sprites.py::_ID_ALIASES`). Registry listing: `server.json` (its `version`
must equal `pyproject.toml`'s) and `glama.json`; `publish-mcp.yml` publishes
to the MCP Registry, manual dispatch only.

## Limitless Data Source and Source Priority

Usage and meta answers follow one priority
(`vgc_mcp_core/tools/meta_handlers.py::resolve_meta_source`): the requested
regulation's own Smogon file (`get_usage_stats(..., exact_only=True)`), else
Limitless team lists (`vgc_mcp_core/api/limitless.py`), else an older reg's
Smogon file labelled `regulation_mismatch: true`. Never a silent swap: Smogon
`_meta` always carries `regulation_used`, `requested_regulation`,
`regulation_mismatch`, `data_source` and `source_line`
(`vgc_mcp_core/data_source.py`). Limitless uses only `GET
/tournaments?game=VGC&limit=100` and `GET /tournaments/{id}/standings`
(https://docs.limitlesstcg.com/developer/tournaments); events are picked by
name (`name_pattern`, NFKC-folded), cached per (reg, days) in a 4-entry in-process LRU (a refresh whose
standings requests all fail keeps the old snapshot, marked stale),
rate limited to 40 requests per 5 minutes. Team lists have no Stat Points, so
`optimise_spread_vs_meta` labels every opponent spread ASSUMED, and
`get_common_sets` / `get_usage_stats` fill spreads first from Pikalytics' same-reg
in-game ladder (`vgc_mcp_core/api/pikalytics.py`: only the documented
`/ai/pokedex/{format}/{species}` endpoint, 5 s timeout, 6 h hit / 1 h miss
cache, one request in flight per key, never raises; the top nature and top
spread are separate shares, so the pairing is labelled `pairing_note`), then
from the nearest older reg's
chaos file (`meta_handlers.fill_spreads_from_chaos`, inside
`SmogonStatsClient.preserved_session_state()` so the session format/month never
move to the older reg), labelled
`spreads_data_source` + `spreads_source_line` (every source used in
`spreads_data_sources`), top-level source still Limitless. Pikalytics
attribution follows their guidelines: "According to Pikalytics", the format,
the capture date and the `page_url` link. Name lookups in the Limitless tools
resolve forms (`meta_handlers.resolve_name`: "Floette" -> Mega Floette when
only the Mega is listed) and report `resolved_from`; an ambiguous name returns
`did_you_mean`. Tests never reach Limitless or Pikalytics: `tests/conftest.py`
installs offline clients (503); install your own with
`limitless.set_limitless_client` / `pikalytics.set_pikalytics_client`.
Production code never detects pytest.

## Smogon Data Source

Spread Lab uses one selected regulation snapshot for percentile goals.
Resolve ground contact separately for user and target with `calc/terrain.py`.
Keep a lone target distinct from automatic spread damage for Expanding Force.
Keep status checks and end-of-turn healing separate from hit calculations.
Keep paired survival goals together throughout search and final verification.
Entry effects use the selected defender, including comparisons. Recheck
the [example](docs/spread-lab-example.json) after changing this workflow.
User snapshots travel in the URL fragment. Never log the fragment or persist
private teams when serving the public viewer. Keep opponent sets hidden
by default for new shares and restrict viewer image requests to Showdown
sprites for known species. Verify legacy links with `scripts/check_sharing.py`.

For Speed odds, aggregate every positive Chaos spread weight by final Speed.
Keep ties separate and use the unrounded weights until display. Never use the
short top-spreads list as a distribution. Champions bulk comparisons use
rounded SP stats in `calc/mixed_bulk.py` before final benchmark verification.

Usage stats are pulled from Smogon's chaos JSON files:
- **URL**: `https://www.smogon.com/stats/{YYYY-MM}/chaos/{format}-{rating}.json`
- **Rating**: routed by the active regulation's `default_smogon_rating` in
  `regulations.json` (currently 1630 for every regulation), with fallback
  1500 → 0 if that rating has no data
- **Available ratings**: 0, 1500, 1630, 1760
- **Auto-detection**: Finds latest available month automatically
- **Regulation state is per-MCP-session** — switching regulation in one
  session does not affect others

## Damage Calculation Output Format

Most users read results in the Claude phone app, where the chat column is
about 40 characters wide. Follow the same rules as the server instructions in
`presentation.py`: lead with a one-line verdict, keep tables to at most 4
columns, put spreads on their own lines, and send wide grids to
`export_damage_report`.

**Single calc:**
```
Yes, Earth Power 2HKOs Entei (78-93%).

**Attacker:** Timid 0/0/0/252/4/252 Landorus @ Life Orb (Sheer Force)
**Defender:** Adamant 0/252/0/0/4/252 Entei @ Choice Band (Inner Focus)

| Move | Damage | % HP | Verdict |
|------|--------|------|---------|
| Earth Power | 149-177 | 78.4-93.1% | 2HKO |
```

**Against several opponent sets:** one short block per set, top 3 in chat:
```
**1. Adamant 252/116/4/0/60/76 Rillaboom @ Assault Vest (28%)**
- Your Flare Blitz: 130-154% (OHKO)
- Their Wood Hammer → you: 62-74%
```

**Result values:** OHKO, X% OHKO, 2HKO, 3HKO, or "Resists" below 30%.

**Key Takeaways** (≤5 bullets: biggest threats, reliable KOs, resistances,
weather/terrain) go right under the headline when there are more than 3 rows,
otherwise at the end.

## Showdown Paste Export

All tools that return Pokemon spreads now include Showdown paste format for easy copy-paste into Pokemon Showdown.

### Field Names

Tools use consistent field naming for Showdown paste output:

- **`showdown_paste`** - Single recommended spread
- **`attacker_showdown_paste`** - Attacker's spread in damage calculations
- **`defender_showdown_paste`** - Defender's spread in damage calculations
- **`current_showdown_paste`** - Before optimization
- **`optimized_showdown_paste`** - After optimization

### Tools with Showdown Output

**Spread Optimization Tools** (spread_tools.py):
- `suggest_nature_optimization` - Returns `current_showdown_paste` and `optimized_showdown_paste`
- `suggest_spread` - Returns `showdown_paste`
- `optimize_bulk` - Returns `showdown_paste`
- `check_spread_efficiency` - Returns `showdown_paste` for analyzed spread
- `design_spread_with_benchmarks` - Returns `showdown_paste`
- `optimize_dual_survival_spread` - Returns `showdown_paste`

**Damage Calculation Tools** (damage_tools.py):
- `calculate_damage_output` - Returns `attacker_showdown_paste` and `defender_showdown_paste`
- `find_survival_evs` - Returns `defender_showdown_paste`
- `find_ko_threshold` - Returns `attacker_showdown_paste`

### Usage for LLM - CRITICAL INSTRUCTIONS

**PRIMARY OUTPUT FORMAT**: When any tool returns a `*_showdown_paste` field, you MUST display it prominently in a code block as the main output. Showdown paste is not a secondary detail - it's what users came for.

**Response Structure Template:**
1. Brief context (1-2 sentences about what the spread does)
2. **Showdown Paste in code block** ← THE MAIN EVENT
3. Copy-paste instruction
4. Optional: Technical details (stats, analysis) if relevant

**Formatting Rules:**
- ✅ ALWAYS put Showdown paste in triple-backtick code blocks
- ✅ ALWAYS include the copy-paste instruction
- ✅ Make Showdown paste the focal point - it should be immediately visible
- ❌ DON'T bury Showdown paste after paragraphs of text
- ❌ DON'T show raw EV dicts (like `{"hp": 252, "attack": 4, ...}`) when Showdown paste exists
- ❌ DON'T make users dig through JSON to find the paste

**Copy-Paste Instruction (use this exact phrasing):**
> "Copy this and paste it directly into Pokemon Showdown's teambuilder."

### Showdown Format Details

The Showdown paste format includes:
- **Species name** (with form if applicable, e.g., "Urshifu-Rapid-Strike"). A
  Mega is never written by its form name: it is the base species holding its
  Mega Stone with the base ability ("Raichu @ Raichunite Y" / "Ability:
  Lightning Rod"), as on a tournament team sheet. One writer does this for
  every tool: `formats/showdown.py::export_pokemon_to_showdown`
  (`tournament_identity`). A stone on the wrong species raises `PasteFormatError`
- **Item** after @ symbol (omitted if none)
- **Ability** line (omitted if none)
- **Level** line, always written ("Level: 50")
- **EVs** line showing non-zero values only (e.g., "EVs: 252 HP / 4 Def / 252 Spe");
  Champions Stat Points use the same "EVs:" label (e.g., "EVs: 2 HP / 32 SpA / 32 Spe")
- **Nature** line (e.g., "Adamant Nature")
- **IVs** line only if non-31 values exist (e.g., "IVs: 0 Atk" for special attackers)
- **Moves** with - prefix (omitted if none)
- **Tera Type** line (omitted if none)

Missing data is handled gracefully - tools will include whatever information is available. If a spread doesn't have an ability, item, or moves specified, those lines are simply omitted from the paste.

### Response Templates by Tool Type

#### Template 1: Single Spread Recommendation (suggest_spread, optimize_bulk, etc.)

User: "What's a good offensive spread for Landorus?"

**Response Format:**
```
Here's a max Attack & Speed offensive Landorus spread:

```
Landorus
EVs: 4 HP / 252 Atk / 252 Spe
Jolly Nature
```

Copy this and paste it directly into Pokemon Showdown's teambuilder.

**Why this spread:**
- Maximizes Attack and Speed for sweeping
- Jolly nature outspeeds most threats
- 4 HP EVs for slight bulk
- Final stats: 166 HP / 197 Atk / 110 Def / 115 SpD / 169 Spe
```

#### Template 2: Nature Optimization (suggest_nature_optimization)

User: "Can I use a different nature to save EVs?"

**Response Format:**
```
Yes! You can save 8 EVs by switching to Jolly nature.

**Current Spread:**
```
Landorus
EVs: 4 HP / 252 Atk / 252 Spe
Serious Nature
```

**Optimized Spread (saves 8 EVs):**
```
Landorus
EVs: 4 HP / 244 Atk / 252 Spe
Jolly Nature
```

Copy the optimized spread above and paste it into Pokemon Showdown's teambuilder.

**What changed:**
- Jolly's +Spe boost lets you reach the same Speed with fewer EVs
- Same final stats, but you save 8 EVs to invest elsewhere
- Could add those 8 EVs to Def or SpD for extra bulk
```

#### Template 3: Damage Calculations (calculate_damage_output, find_survival_evs)

User: "Does Urshifu OHKO Ogerpon?"

**Response Format:**
```
No, Urshifu does NOT OHKO Ogerpon.

**Attacker:**
```
Urshifu-Rapid-Strike @ Choice Scarf
Ability: Unseen Fist
EVs: 4 HP / 252 Atk / 252 Spe
Adamant Nature
```

**Defender:**
```
Ogerpon-Hearthflame @ Hearthflame Mask
EVs: 252 HP / 4 Def / 252 Spe
Jolly Nature
```

**Damage:** Surging Strikes deals 67.4-78.6% (126-147 damage to 187 HP)
**Result:** Ogerpon survives with 21-33% HP remaining

Copy either spread above to paste into Pokemon Showdown's teambuilder.
```

#### Template 4: Survival Spread (find_survival_evs)

User: "What EVs does Ogerpon need to survive Urshifu?"

**Response Format:**
```
Ogerpon needs **252 HP / 4 Def** to survive Adamant Choice Scarf Urshifu's Surging Strikes.

**Recommended Spread:**
```
Ogerpon-Hearthflame @ Hearthflame Mask
EVs: 252 HP / 4 Def / 252 Spe
Jolly Nature
```

Copy this and paste it directly into Pokemon Showdown's teambuilder.

**Matchup Details:**
- **Attacker:** Adamant 4/252/0/0/0/252 Urshifu-Rapid-Strike @ Choice Scarf
- **Damage:** 67.4-78.6% (126-147 to 187 HP)
- **Survival:** You live with 21-33% HP remaining
```

#### Template 5: Offensive Threshold (find_ko_threshold)

User: "How much Attack do I need to OHKO Rillaboom?"

**Response Format:**
```
You need **196 SpA EVs** to guarantee OHKO Rillaboom with Moonblast.

**Recommended Spread:**
```
Flutter Mane
Ability: Protosynthesis
EVs: 196 SpA / 60 Def / 252 Spe
Timid Nature
```

Copy this and paste it directly into Pokemon Showdown's teambuilder.

**Matchup:**
- Target: Adamant 252/116/4/0/60/76 Rillaboom @ Assault Vest
- Damage: 101.2-119.8% (guaranteed OHKO)
- You have 56 EVs left over to invest in bulk or other stats
```

## Bulk Offensive Damage Calculations

### When to Use `calculate_bulk_offensive_calcs`

Use this tool when the user wants damage calcs for **one attacker vs multiple defenders with multiple moves and/or scenarios**. This replaces running dozens of individual `calculate_damage_output` calls.

**Examples:**
- "Show me Urshifu's damage against the top 20 meta threats"
- "Calculate all 4 moves against these defenders in rain and sun"
- "How does my Flutter Mane do against the meta with and without Tera?"

**Parameters:**
```python
await calculate_bulk_offensive_calcs(
    attacker_name="urshifu-rapid-strike",
    move_names=["surging-strikes", "close-combat", "aqua-jet", "u-turn"],
    defender_names=["incineroar", "rillaboom", "flutter-mane", ...],
    scenarios=["normal", "rain", "rain_tera", "intimidate", "helping_hand"],
    attacker_item="choice-scarf",         # Optional, auto-fetched
    attacker_nature="adamant",            # Optional, auto-fetched
    attacker_evs="4/252/0/0/0/252",       # HP/Atk/Def/SpA/SpD/Spe
    attacker_tera_type="water",           # Required for tera scenarios
    defender_spreads={"incineroar": {...}},  # Optional custom spread per defender (else usage spread; see `spread_source`)
)
```

**Available Scenarios:**
- `"normal"` — No modifiers (default)
- `"tera"` — Attacker Terastallized
- `"rain"` / `"sun"` — Weather active
- `"rain_tera"` / `"sun_tera"` — Weather + Tera combined
- `"intimidate"` — Attacker at -1 Atk (stat stage ignored for always-crit moves, but Ruin abilities still apply)
- `"helping_hand"` — Helping Hand boost active

**Output:** Returns markdown tables per scenario, Showdown-style calc strings, OHKO/2HKO counts, and structured results grouped by defender.

### Exporting Results: `export_damage_report`

Generates a color-coded Excel (.xlsx) or PDF file from bulk damage calcs.

```python
await export_damage_report(
    attacker_name="urshifu-rapid-strike",
    move_names=["surging-strikes", "close-combat"],
    defender_names=["incineroar", "rillaboom", "flutter-mane"],
    format="excel",  # or "pdf"
    scenarios=["normal", "rain", "intimidate"],
)
```

Each row (Excel or PDF) is one target × move: Target | Nature | HP..Spe (EVs, or SPs in
Champions) | Item | Move | Damage (roll / HP) | % HP | Result. With no
`defender_names` it uses the top 20 by usage for the session's format.

**Color coding:** Green = OHKO, Yellow = 2HKO, Orange = 3HKO, Red = 4HKO+

### CRITICAL: Always Offer Export After Bulk Calcs

**After completing bulk damage calculations, ALWAYS offer the user:**

> "Would you like me to export these results as an Excel spreadsheet or PDF?"

This applies whenever you:
- Run `calculate_bulk_offensive_calcs`
- Run multiple individual damage calcs that form a bulk analysis
- Complete a comprehensive offensive coverage review

The export tool generates professional color-coded reports the user can share or reference later.

## Tool Selection Guide

### For Survival Questions ("Can X survive Y?", "What EVs to survive?")

Use the RIGHT tool for survival calculations:

1. **find_survival_evs** - Find minimum HP/Def EVs to survive an attack
   - Auto-fetches attacker's Smogon spread (nature, EVs, item)
   - Returns required defensive EVs + damage calculation
   - Use when: "What EVs does Ogerpon need to survive Urshifu?"
   - **ALWAYS show the `attacker_spread` in your response**

2. **calculate_damage_output** - Check exact damage with specific spreads
   - Use when verifying a specific spread survives
   - Shows damage percentage against multiple common defender spreads
   - **ALWAYS show the attacker_spread field so user knows what was assumed**

3. **design_spread_with_benchmarks** - Complex spread with speed + survival
   - Use when: "Design a spread that outspeeds X AND survives Y"
   - Handles Tera, Tailwind, Booster Energy, speed stages

4. **optimize_multi_survival_spread** - Optimize spread to survive 3-6 different threats
   - Use when: "Design a spread that survives Urshifu, Flutter Mane, AND Chi-Yu"
   - Handles multiple attackers simultaneously (3-6 Pokemon)
   - Auto-fetches Smogon spreads for all attackers
   - Reports impossibility with suggestions if no spread can survive all threats
   - **Performance:** 3 threats ~5s, 6 threats ~20s
   - **For 2 threats only**, use `optimize_dual_survival_spread` instead (faster)

### Multi-Threat Survival Optimization

The `optimize_multi_survival_spread` tool extends dual survival optimization to handle 3-6 threats.

**When to Use:**
- User wants to survive THREE OR MORE different attacks
- Examples: "survive Urshifu, Flutter Mane, AND Chi-Yu", "live through the top 4 meta threats"
- For only 2 threats, use `optimize_dual_survival_spread` instead

**Threat List Format:**
```python
threats = [
    {
        "attacker": "urshifu-rapid-strike",
        "move": "surging-strikes",
        # Optional overrides (auto-fetched if not specified):
        "nature": "adamant",
        "evs": 252,
        "item": "choice-scarf",
        "ability": "unseen-fist",
        "tera_type": "dark"  # If Tera active
    },
    {
        "attacker": "flutter-mane",
        "move": "moonblast"
        # Auto-fetches Smogon spread, item, ability
    },
    {
        "attacker": "chi-yu",
        "move": "heat-wave",
        "tera_type": "fire"
    }
]
```

**Example Usage:**
```
User: "Design a spread for Ogerpon-Hearthflame that survives Urshifu, Flutter Mane, and Chi-Yu"

LLM Response:
```python
result = await optimize_multi_survival_spread(
    pokemon_name="ogerpon-hearthflame",
    defender_tera_type="fire",
    threats=[
        {"attacker": "urshifu-rapid-strike", "move": "surging-strikes"},
        {"attacker": "flutter-mane", "move": "moonblast"},
        {"attacker": "chi-yu", "move": "heat-wave", "tera_type": "fire"}
    ],
    outspeed_pokemon="tornadus",  # Optional speed benchmark
    target_survival=93.75  # Default: survive all but the highest roll
)
```

**Output Format (Success):**
```
Here's an optimized spread that survives all 3 threats:

```
Ogerpon-Hearthflame @ Hearthflame Mask
EVs: 180 HP / 116 Def / 60 SpD / 152 Spe
Impish Nature
```

Copy this and paste it directly into Pokemon Showdown's teambuilder.

**Threat Survival Breakdown:**
| Threat | Spread | Damage | Survival |
|--------|--------|--------|----------|
| Urshifu Surging Strikes | Adamant 252 Atk Choice Scarf | 67-79% | 100% |
| Flutter Mane Moonblast | Timid 252 SpA Choice Specs | 81-96% | 93.75% |
| Chi-Yu Heat Wave (Tera Fire) | Timid 252 SpA Choice Specs | 72-85% | 100% |

**Final Stats:** 186 HP / 142 Def / 110 SpD / 143 Spe
```

**Output Format (Impossible):**
```
Unfortunately, no EV spread can survive all 4 threats simultaneously.

**Individual Requirements:**
- Urshifu Surging Strikes: 280 EVs (HP+Def) minimum
- Flutter Mane Moonblast: 224 EVs (HP+SpD) minimum
- Chi-Yu Heat Wave: 312 EVs (HP+SpD) minimum
- Tornadus Bleakwind Storm: 196 EVs (HP+SpD) minimum

**Suggestions:**
1. Drop Chi-Yu (hardest single threat - requires 312 EVs alone)
2. Use Tera Fairy to resist Dark/Fighting and survive all 4
3. Best 3-threat combo: Urshifu + Flutter Mane + Tornadus (140 EVs spare)
```

**Performance Notes:**
- 3 threats: 3-8 seconds typical
- 4 threats: 8-15 seconds typical
- 5-6 threats: 15-30 seconds typical
- Uses damage caching for efficiency (7x speedup)

## Intelligent Nature Selection

### Automatic Nature Optimization

When calling spread tools with benchmark requirements, you can omit the `nature`
parameter to enable intelligent auto-selection:

```python
# Auto-selects optimal nature (Adamant for this case)
result = await design_spread_with_benchmarks(
    pokemon_name="entei",
    outspeed_pokemon="chien-pao",
    prioritize="offense",
    offensive_evs=252
)
# Result: Adamant nature, 132 Speed EVs, 132 Attack EVs → 167 Attack
```

The benchmark, dual and multi survival tools compare the useful natures
(`spread_common.useful_natures` or `NATURE_CANDIDATES_*`), in EVs and SPs, and
choose the one that:

1. **Meets all benchmarks** (speed targets, survival requirements)
2. **Needs the fewest total points** (`minimum_investment`, before the leftover
   points are spent); with `prioritize="offense"` the highest attacking stat
   comes first

A mainline offense request with no survival benchmark (the example below) and
`suggest_spread` still use the stat score in `calc/nature_optimization.py`.

**Example - Entei Optimization:**

**Goal:** 137 Speed (outspeed -1 Chien-Pao), maximize Attack

**Bad (Timid nature):**
- Timid (+Spe/-Atk): 36 Speed EVs, 228 Attack EVs → 147 Attack
- Suffers -10% Attack penalty, wastes 20 stat points

**Optimal (Adamant nature):**
- Adamant (+Atk/-SpA): 132 Speed EVs, 132 Attack EVs → 167 Attack
- Gains +10% Attack boost, maximizes Attack while hitting speed benchmark

**Result:** 20 stat points saved by choosing the right nature!

### When to Specify Nature Explicitly

Specify `nature` parameter when:

- **User has strong preference** for a specific nature
- **Building for specific format rules** (e.g., Nature Clause in some formats)
- **Testing "what-if" scenarios** with different natures
- **Trick Room teams** (user wants minimum speed, not maximum)

### Tools with Auto-Selection

These tools support intelligent nature selection when `nature=None`:

1. **design_spread_with_benchmarks** - Speed + survival benchmarks
2. **suggest_spread** - Role-based spread suggestions (offensive role)
3. **optimize_dual_survival_spread** - Dual survival optimization
4. **optimize_multi_survival_spread** - Multi-threat survival (3-6 threats)

All tools return `nature_selection_reasoning` field when nature is auto-selected,
explaining why the chosen nature is optimal.

### Optimizer audit (1.2.0)

`recommend_verified_spreads` and Spread Lab candidates carry `why` and
`sacrifices` (`calc/verified_spreads.py::_explain`): the purpose, a nature
change, goals gained, then stats lost against the original, goals lost and
optional goals still missed.

`optimise_spread_vs_meta` compares the four useful natures when omitted;
explicit nature wins. It ranks verified benchmark coverage first, minimum
investment second, and reserves Speed SPs before bulk. Target selection is
heuristic, not a claim of global optimality. Limitless threat spreads are
assumed. Champions survival tools preserve full attacker SP spreads and
legacy EV-scale spreads; Body Press invests in Defense. Nature-savings tools
preserve all six stats and never trade defensive stats
for nominal savings.

### Survival Rate Interpretation

When users ask about survival, interpret their intent correctly:

**Default (no qualifier specified):**
- "Can X survive Y?" → 93.75% survival (survive all but the highest roll)
- "What EVs to survive Z?" → 93.75% survival (minimal EV investment)
- This is OPTIMAL - leaves more EVs for offense, speed, or other stats

**User Specifies Guaranteed Survival:**
- "Guarantee survival" → 100% (all 16 rolls)
- "Always survive" → 100%
- "Never die to X" → 100%
- "100% survival" → 100%

**User Specifies Partial Survival:**
- "Survive sometimes" → 75% (12/16 rolls)
- "Survive most of the time" → 87.5% (14/16 rolls)
- "Live through it usually" → 87.5%
- "50/50 chance" → 50% (8/16 rolls)

**User Specifies Exact Percentage:**
- "37.5% of the time" → 37.5%
- "At least 80%" → 81.25% (next valid tier: 13/16 rolls)

**Understanding Survival Percentages:**

Pokemon damage has **16 possible rolls** based on RNG (85% to 100% of base damage):

| Survival % | Rolls Survived | Meaning |
|------------|----------------|---------|
| **93.75%** | 15/16 | Survive all but the highest roll - **DEFAULT & RECOMMENDED** |
| 87.5% | 14/16 | Can die to 2 highest rolls |
| 81.25% | 13/16 | Can die to 3 highest rolls |
| 75% | 12/16 | Can die to 4 highest rolls |
| 100% | 16/16 | Guaranteed survival (wastes EVs) |

**When calling `find_survival_evs`:**
- Use the `target_survival_chance` parameter with the appropriate value
- Default 93.75% is optimal for competitive play
- Only use 100% when user explicitly requests guaranteed survival

### Common Mistakes to Avoid

- **DON'T give offensive spreads when asked about survival** - If user asks "what spread survives X?", return defensive EVs (HP/Def), not offensive (Atk/Spe)
- **ALWAYS show the FULL attacker spread with EVs** - Don't just say "Adamant Choice Scarf Urshifu", say "Adamant 4 HP / 252 Atk / 252 Spe Choice Scarf Urshifu"
- **Understand damage calc notation**: "252 Atk" = neutral nature, "252+ Atk" = boosting nature (Adamant)
- **Don't hallucinate numbers** - If the tool returns 81.8-96.2%, don't say 81.2-98.7%
- **DON'T hide Showdown paste** - If a tool returns `showdown_paste` or `*_showdown_paste` fields, display them prominently. Don't just mention "the spread is X EVs" - SHOW the paste.
- **DON'T show raw EV dictionaries** - Users don't want `{"hp": 252, "attack": 4, ...}`. They want the Showdown format they can copy.
- **DON'T make users ask twice** - If they ask for a spread, give them the Showdown paste immediately, not just stats.

### CRITICAL: Always Show Full Spreads for BOTH Pokemon

When reporting damage calculations, ALWAYS include the full EV spread for BOTH the attacker AND the defender. The tool response includes `attacker_ev_spread` and defender spread info - USE THEM.

**Every damage calculation response MUST include:**

```
**Attacker:** [Nature] [HP]/[Atk]/[Def]/[SpA]/[SpD]/[Spe] [Pokemon] @ [Item]
**Defender:** [Nature] [HP]/[Atk]/[Def]/[SpA]/[SpD]/[Spe] [Pokemon] @ [Item]
**Result:** [damage range]% ([verdict])
```

**Example - Correct Format:**
```
**Attacker:** Adamant 4/252/0/0/0/252 Urshifu-Rapid-Strike @ Choice Scarf
**Defender:** Jolly 252/0/4/0/0/252 Ogerpon-Hearthflame @ Hearthflame Mask
**Result:** 67.4-78.6% (survives with 21-33% HP remaining)
```

**Bad - Missing Information (DON'T DO THIS):**
```
You survive Adamant Choice Scarf Urshifu with 252 HP.
[Missing: Urshifu's EVs, Ogerpon's full spread, item info]
```

The user needs the EXACT spreads for both Pokemon to verify calculations themselves.

### Example: Correct Survival Response

User: "What EVs does Ogerpon need to survive Urshifu Surging Strikes?"

Good response:
```
**Attacker:** Adamant 4/252/0/0/0/252 Urshifu-Rapid-Strike @ Choice Scarf
**Defender:** Jolly 252/0/4/0/0/252 Ogerpon-Hearthflame @ Hearthflame Mask

Surging Strikes deals 67.4-78.6% (126-147 damage to 187 HP).
You survive with 21-33% HP remaining.
```

Bad response (DON'T DO THIS):
```
You survive Adamant Choice Scarf Urshifu with 252 HP / 4 Def.
[Missing the attacker's EVs! User can't verify the calculation.]
```

## User Onboarding

### When Users Say "Hi" or Greet
**IMPORTANT:** When a user greets you (Hi, Hello, Hey, etc.) or asks what you can do,
you MUST call the `welcome_new_user()` tool to show them the welcome message and
starter prompts. Do NOT manually type the welcome message - always use the tool.

This ensures consistent onboarding and shows users the available capabilities.

### Example Prompts to Share

**Damage Calculations:**
- "Does my Flutter Mane OHKO Incineroar with Moonblast?"
- "Can Amoonguss survive Flutter Mane's Moonblast?"
- "What's the damage range for Landorus EQ vs Rillaboom?"
- "Check damage with Tera active"

**Team Building:**
- "Help me build a Rain team"
- "What Pokemon pair well with Flutter Mane?"
- "Analyze my team: [Showdown paste]"
- "What are my team's weaknesses?"

**EV Optimization:**
- "What EVs does Incineroar need to survive Flutter Mane?"
- "Is my spread efficient? Suggest a better nature"
- "Find bulk EVs to survive multiple threats"
- "Optimize my Dragonite's EVs"

**Speed Analysis:**
- "Is my Landorus faster than Tornadus?"
- "What speed tier is 252 Spe Timid Flutter Mane?"
- "Show speed tiers under Tailwind"
- "Compare speeds with different natures"

**Learning VGC:**
- "Explain what EVs are"
- "What makes Flutter Mane good?"
- "Explain Fire type matchups"
- "What does STAB mean?"
- "Explain Trick Room"

**Nature Optimization:**
- "Can I save EVs with a different nature?"
- "Suggest nature optimization for my spread"
- "Is Serious nature optimal?"

### Common User Flows

1. **New User**: "I'm new to VGC" → Show capabilities → Suggest beginner team
2. **Team Building**: "Build a team around [Pokemon]" → Suggest core → Add support → Check weaknesses
3. **Damage Check**: "Does X OHKO Y?" → Calculate → Show transparent breakdown
4. **EV Optimization**: "What EVs to survive X?" → Calculate bulk → Suggest spread
5. **Learning**: "Explain [term]" → Show glossary entry → Provide examples

## Agent skills

### Issue tracker

Issues are tracked in this repo's GitHub Issues via the `gh` CLI. See `docs/agents/issue-tracker.md`.

### Triage labels

Default vocabulary: `needs-triage`, `needs-info`, `ready-for-agent`, `ready-for-human`, `wontfix`. See `docs/agents/triage-labels.md`.

### Tooling

Use caveman (prose), ponytail (code) and graphify (codebase graph). Links and install in `docs/agents/tooling.md`.

### Domain docs

Single-context: `GLOSSARY.md` and `docs/adr/` at the repo root. See `docs/agents/domain.md`.
