# Changelog

## Unreleased

- Redesigned the four interactive cards (damage calc, team, speed tiers, Spread Lab). The damage card opens on the damage range, the KO verdict and the HP bar with the 16 rolls; the matchup, toggles and solvers follow as plain sections instead of boxes. The team card is a numbered team sheet whose rows open the set, with the spread drawn as bars against the format's cap. The speed card leads with your Speed and place in the order. Badges now mark only exceptions (a KO, a speed tie, an illegal team, a failed check). No tool, argument or result field changed; card URIs move to `v14`.

## 1.9.2

- When the connection's session is lost (the server restarted or slept), a tool that needs the stored team, builds or battle now answers with a `session_lost` error that tells you to reconnect and import the team again, or to use a tool that takes the paste directly such as `prepare_team`. Before, `import_showdown_team` reported success and the next call (`export_team_to_paste`) said the team was empty.
- Tools that take everything in their arguments (damage calcs, `prepare_team` with a paste) still work without a session, and so do lookups and calcs that only use the team or regulation as optional context (`get_common_sets`, `suggest_partners_with_synergy`): they answer without the stored team and with the default regulation. `set_session_regulation` and `clear_session_regulation` answer `session_lost` instead of reporting a setting that would not be kept, and `auto_detect_regulation_from_pokemon` reports `detected_not_saved`. Calls without a session no longer add to the per-session regulation store or push out a live session's choice. `/stats` counts `session_lost` per tool.

## 1.9.1

- Low Kick, Grass Knot, Heavy Slam and Heat Crash now get their power from the Pokémon's weights in more tools: `calculate_team_coverage_matrix`, `compare_build_changes`, `analyze_team_matchup`, `find_breakpoint` and `analyze_paste_bulk`. These rows used to read "N/A (weight unavailable)" or 0 damage.
- `analyze_matchup`, `find_threats_to_team` and `full_matchup_report` fetch the team's weights, so Kingambit's Low Kick counts when they work out which team members it threatens.
- `analyze_team_vs_meta`, `compare_two_teams` and `analyze_vs_specific_team` are unchanged: they score matchups with generic STAB moves and never calculate a weight-based move.
- Pastes given to `prepare_team`, `render_team_card`, `analyze_paste_bulk` and the tournament paste tools accept team-sheet Megas ("Metagross @ Metagrossite") as well as the Mega form name ("Metagross-Mega"), and calculate both as the Mega. `prepare_team` keys such a member by its Mega form (`metagross-mega`).
- `calculate_damage_output` prints abilities formatted ("No Guard") instead of the slug ("no-guard").
- When a Pokémon's weight is unavailable, `analyze_paste_bulk` leaves the weight-based move out and lists it in `warnings` and under "Not calculated" (it used to show 0-0% "Survives"), and `find_breakpoint` returns an error instead of "not achievable" or 0 investment.
- Names with an apostrophe keep it lowercase in calc text ("Dragon's Maw", not "Dragon'S Maw").
- `prepare_team` fills a team-sheet Mega that has no Stat Points from its base species' most common spread when the usage file lists only the base species.

## 1.9.0

- Low Kick, Grass Knot, Heavy Slam and Heat Crash now get their power from the Pokémon's weights (the target's weight, or the weight ratio) in the damage, bulk calc, coverage and survival/KO spread tools; `base_power` shows the worked-out value. If a weight is missing the verdict is "N/A (weight unavailable)" with a warning, never a made-up number.
- `calculate_bulk_offensive_calcs` and `export_damage_report` take each defender's spread from the same lookup as `get_common_sets` (Pikalytics same-regulation ladder, then Smogon). Each row carries `spread_source`, and `spread_warning` when no spread was found. The new `defender_spreads` parameter of `calculate_bulk_offensive_calcs` sets a custom spread per defender. A defender whose spread names no item or ability (a custom or Pikalytics spread) keeps its most used item and ability from the usage data.
- `calculate_damage_output` shows the defender's item in its breakdown instead of "Item: None".
- Mega abilities audited: all 95 entries were checked against Serebii's Pokémon Champions Mega abilities page (https://www.serebii.net/pokemonchampions/megaabilities.shtml) and Pokémon Showdown's data, and none was wrong. The summary now prints "No Guard" instead of "no-guard", and `get_common_spreads` gives the Mega's ability for a Mega form name, with the base form's as `base_ability`.
- `get_common_sets` on a Mega labels the usage abilities as the base form's, with new fields `mega_form`, `mega_ability`, `top_abilities_form`, `base_form_abilities` and `ability_note`.
- Every paste the server writes follows the tournament team-sheet format: a Mega is the base species holding its Mega Stone with the base ability ("Raichu @ Raichunite Y", "Ability: Lightning Rod"), never a Mega form name.
- Pastes always include "Level: 50".
- Champions Stat Points are labelled "EVs:" by default. `export_team_to_paste` and `export_pokemon_to_paste` take `stat_label` ("EVs" or "SPs") to choose the label.
- A Mega Stone that does not match its Pokémon is an error instead of a wrong paste.
- `export_team_to_paste` warns when a team holds two or more Mega Stones, since only one Pokémon can Mega Evolve per battle.
- Imports accept both ways of writing a Mega (the Mega form name, or the base species with its stone) and store the Mega form. A base ability typed in the paste is kept for export.
- A Mega with no Mega Stone in the data (Mega Mewtwo, Mega Diancie) still gets a paste from the calc tools, under its form name. The export tools refuse it, and write Mega Rayquaza as "Rayquaza".

## 1.8.3

- Spread recommendations and Spread Lab say why each build was offered and what it gives up: stats lost against the original, goals no longer met and optional goals still missed.
- Starter questions use Pokémon legal in the live regulation, so a first answer no longer lands in an older format.
- Mega Meowstic and Mega Tatsugiri show their sprites instead of a type icon.
- Champions spread design shows the attacker's item and ability properly ("Choice Scarf", "Rough Skin") and applies them when the set comes from usage data.
- `/stats` counts failures by error code and answers built on outdated usage data, per tool. `scripts/check_sprites.py` checks every legal Pokémon's sprite, weekly in the wake workflow.

## 1.8.2

- Corrected terrain grounding, priority blocks and doubles damage for Expanding Force. The damage editor can select a single remaining target.
- Added conditional Prankster and terrain checks to the glossary. Distinguished redirection from individual immunity.
- Opening a Spread Lab template without a host now offers a working public example.

## 1.8.1

- Shared results now show Pokémon Showdown GIFs, including on older links. Switch to still images or follow the device's reduced motion setting.
- Choose a build and its checks, preview the browser link or Discord message and keep paired attacks together. New shares hide opposing sets by default.

## 1.8.0

- Spread Lab pairs two attacks on one HP bar and can optimize for a weighted Speed percentile alongside separate matchups. Selections retain the full list of goals for follow-ups.
- Share one build as a browser snapshot or Discord text. The viewer uses a URL fragment with no server-side storage. Try the public Incineroar example at `/example`.
- Fix Champions SP handling in `survive_double_up`. Both workflows use the same ordered roll checks, including Intimidate, White Herb and Competitive.

- Champions bulk recommendations compare HP, Defense and Special Defense after nature rounding. Spread Lab shows estimated physical and special bulk changes and checks each matchup separately.
- Speed odds now count every weighted Chaos spread and separate ties from wins.

## 1.5.2

- Accept regulation aliases such as Reg MD in Spread Lab and team preparation.

## 1.5.1

- Spread Lab now shows opponent sprites alongside each goal. Cards use local icons when sprite requests fail or are blocked.

## 1.5.0

- Save private, versioned team projects with reusable benchmarks, notes, export and deletion.
- Compare builds in the interactive Spread Lab, including a matchup matrix and copyable Showdown sets.
- Require, protect or prefer optimizer goals. See the original results and gained or lost benchmarks.
- Apply in-battle Speed modifiers for Gyro Ball and Electro Ball.
- Limit replay fetching to Showdown with a bounded response and no redirects.


- Champions optimizers compare natures against the same moves, prioritize final coverage and distinguish survival odds from guaranteed survival.

- Review: bind each HTTP lifespan to its own session managers when multiple apps are constructed.

- Review: validate rescue method logging, escape untrusted log fields, and assemble chunked request bodies in linear time.

- Review: Aura Guard only reduces physical contact attacks.

All notable changes to the VGC MCP Server will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Removed
- Removed three unused internals (`starter_prompts.py` and two legacy key helpers). No tool or output changed.

## [1.2.0] - 2026-12-17

### Added
- Meta spread optimization compares useful natures when no nature is supplied,
  ranking verified benchmark coverage then minimum point investment.
  Results expose the comparison and explain that target selection is heuristic.

### Fixed
- Reserve Speed SPs before searching bulk in the meta optimizer so combined
  recommendations stay within 66 total and never allocate negative spare points.
- Preserve explicitly supplied Champions attacker spreads, including Defense
  for Body Press, instead of discarding all but Attack or Special Attack.
- Nature savings preserve both attacking stats even when moves are supplied, and
  mainline nature suggestions no longer silently sacrifice defensive stats.
- Explain 93.75% survival as at least 15 of 16 rolls, not guaranteed survival.
- Fully specified survival threats no longer wait for unnecessary meta lookups.


### Changed
- Checks run through a local gate (`scripts/check.ps1`: ruff, mypy ratchet,
  regulations and docs, pytest, wheel build, HTTP/MCP smoke, card screenshots).
  GitHub workflows no longer run on push or pull request, and Render no longer
  deploys from Git (`autoDeployTrigger: off`).
- The local gate takes a machine-wide lock when one is installed
  (`scripts/with-heavy-lock.mjs`) and keeps `gate-artifacts/verify/`. New agent
  skill `.cursor/skills/verify-vgc-mcp/` drives the server offline and keeps proof.

### Fixed
- Reg MA and MB `legal_pokemon` corrected: `patrat` -> `watchog` (Serebii lists
  only the final evolution). Species counts unchanged (186 / 208). Reg MC and
  M-D still list both names; removing `patrat` there is an open follow-up.
- White Herb on the attacker now cancels Intimidate's -1 Attack in
  `render_damage_calc`, `calculate_damage_output`, `prepare_team`, and the
  survival, spread, breakpoint, multi-calc, build-change and tournament tools.
  The last group (survival to tournament) now respects Clear Amulet too.
  Competitive keeps its +2 Sp. Atk.
- A Mega attacker now meets Intimidate with its pre-Mega ability, because
  Intimidate triggers on switch-in: Clear Body stops it for Mega Metagross, and
  Mega Lopunny no longer gets Scrappy's protection on the lead. Pass the new
  `intimidate_after_mega=true` (`render_damage_calc`, `calculate_damage_output`
  and the survival and KO tools) when the Intimidate user came in after the Mega
  Evolution. Card UI assets are now v6.
- The benchmark spread tool no longer hard-codes -1 Attack for a Mega with
  Intimidate; blockers, Defiant, White Herb and Clear Amulet apply there too.
- The Champions spread tools (`design_spread_with_benchmarks`, dual and multi
  survival, `optimise_spread_vs_meta`) now apply the defender's own Intimidate.
- With no `nature` given, `design_spread_with_benchmarks` (SPs and EVs) and the
  Champions dual and multi survival tools compare the useful natures and keep
  the one needing the fewest points, instead of assuming Careful/Calm.
  `prioritize="offense"` keeps the highest attacking stat first, then the fewest
  points. Responses add `minimum_investment` and `nature_comparison`.
- Mainline dual and multi survival rank natures by fewest total EVs; they ranked
  by fewest Speed EVs first.
- The Champions survival search solves Def and SpD separately per HP value: same
  result, far fewer damage calcs.

## [1.1.0] - 2026-12-14

### Added
- `calc/effective_speed.py`, one Speed rule set: Mega form Speed when a
  Pokemon holds its Mega Stone, Choice Scarf, Iron Ball, Tailwind, paralysis,
  stat stages, Swift Swim/Chlorophyll/Sand Rush/Slush Rush/Surge
  Surfer/Unburden/Quick Feet; Trick Room as move order. Paralysis floors like
  Showdown (`floor(spe * 50 / 100)`, 143 -> 71).
- Reg M-D (and any reg without its own Smogon chaos file) spreads now come
  first from Pikalytics' same-regulation in-game ladder (`/ai/pokedex`
  endpoint, "According to Pikalytics", capture date, page link). The borrowed
  older-reg chaos spreads follow, labelled. Each spread carries `source` and
  `regulation`, and `spreads_data_sources` lists every source used. Spreads
  with a repeated stat are dropped, links follow the client's base URL, and a
  key's lock is freed once its fetch ends. Tests never reach Pikalytics: `tests/conftest.py` installs an offline client.
- `calculate_damage_output` takes `fainted_allies` (0-5) for Last Respects
  (BP 50 + 50 each, max 300). The response says which BP was used
  (`move_note`) and, when the input is omitted, shows `last_respects_scaling`
  for 0-3 fainted allies.
- Hosted server answers the MCP 2026-07-28 `server/discover` probe (a lone
  JSON-RPC 2.0 request with a string or integer id; anything else goes to the
  SDK) with JSON-RPC -32601 and its supported protocol versions, so Claude falls back to
  `initialize` at once instead of getting a 400.
- One privacy-safe JSON log line per tool call (tool, profile, ms, ok,
  error_type, result_bytes; no arguments, results, session ids, IPs or user
  agents; `result_bytes` counts text blocks plus the structured payload;
  cancellation is not recorded and propagates untouched) and `GET /stats`
  with per-tool counts and p50/p95 since the last start.
- `Wake Render` GitHub workflow pings /health at 06:40 and 06:55 UTC so the
  free instance is up before the morning.
- MCP Registry metadata: `server.json` (`io.github.MSS23/vgc-mcp`, version
  1.1.0, the three hosted remotes), `glama.json` (maintainers), and a
  manual-only `Publish to MCP Registry` workflow (`publish-mcp.yml`, GitHub
  OIDC, no secrets, verified `mcp-publisher` download).

### Changed
- Version 1.1.0 (`pyproject.toml`, both `__version__`, `server.json`), pinned
  together by `tests/test_version_sync.py`.
- `compare_speed` takes items, abilities, Mega flags, `tailwind_side`,
  `trick_room`, paralysis, stages, weather and terrain; returns both spreads,
  final Speed, multipliers, `moves_first`, `assumptions`, and fills an
  unspecified side from the meta's most common set with Choice Scarf
  `scenarios`. Nature/Speed defaults are now "from the meta" (fallback
  Serious/0, labelled).
- `analyze_outspeed_probability` applies your Mega form, item, ability and
  Tailwind, uses the labelled meta spreads source when no chaos distribution
  exists, and reports `scenarios` with/without the target's Choice Scarf.
- `scripts/verify_production.py` accepts Pikalytics ladder spreads as a
  labelled source.

### Fixed
- Core tool descriptions stay under 700 chars on Python 3.11/3.12, which keep
  docstring indentation (3.13 strips it): `calculate_damage_output`,
  `compare_speed` and `prepare_team` were 781/730/775 there.
- Pikalytics parser handles the page's markdown bold (`**Top on ladder**:`,
  `| **Data Updated** | ... |`; also one matched `*`, `__` or `_` wrapper, a
  colon inside the wrapper, and plain labels; mixed wrappers are rejected). The
  live page never matched before, so Reg M-D spreads silently fell back to the
  borrowed Reg M-C chaos spreads.
- `prepare_team` works on Reg M-D (no chaos file): opponents from Limitless
  lists with spreads from the labelled spreads source; Champions pastes
  without SPs lines are filled and listed in assumptions.
- `prepare_team` speed tiers and `faster` flags use effective Speed (Mega
  Metagross 178, Scarf Basculegion 214); each matchup has a `speed` block and
  a Choice Scarf `item_note`; Intimidate applies to physical attacks into an
  Intimidate user; Mega-stone holders are calculated as their Mega form.
- `render_speed_tiers` uses the Mega form's Speed for an entry holding its
  Mega Stone.
- `get_common_sets`, `get_usage_stats`, `suggest_teammates` and
  `get_top_teams` resolve "Floette", "Floette-Eternal" and "floette eternal"
  to Mega Floette when only the Mega is in the lists. "Raichu-Mega-Y" and
  "Mega Raichu Y" are the same entry. An ambiguous plain name returns
  `did_you_mean`. A mapped name is reported in `resolved_from`.
- Champions damage calcs label 2.0x STAB "Adaptability" (Champions has no
  Tera). The damage tool says Tera applies to non-Champions regulations only.

### Added
- Limitless tournament data (`vgc_mcp_core/api/limitless.py`), from the public
  Limitless API (https://docs.limitlesstcg.com/developer/tournaments): the
  largest (up to 10) events of the regulation in the last 7 days (`days`, max
  30), picked by name (`M-D` etc., since new-reg events are tagged `CUSTOM` or
  the previous reg's format) and kept only when they publish team lists.
  Cached in memory for 45 minutes (`VGC_LIMITLESS_TTL_SECONDS`, 30-60 min,
  at most 4 snapshots kept), one refresh shared by concurrent calls, stale
  data served (labelled) if a refresh fails or every standings request errors, and a 40-requests-per-5-minutes limiter that also obeys 429
  and the `ratelimit` header.
- Three core tools (core 40, full 212): `get_meta_snapshot` (usage %, top-cut
  %, top items/abilities/moves, standout teams), `get_top_teams` (tournament
  teams using a Pokemon, Mega-aware, each with a Level 50 Showdown paste) and
  `optimise_spread_vs_meta` (a Champions Stat Point spread that survives
  and/or outspeeds the top meta threats, counting Choice Scarf on either side;
  every opponent spread is labelled ASSUMED, because team lists carry no Stat
  Points).
- Every usage, meta and Smogon-sourced spread output carries a `data_source`
  block (`smogon_chaos` with the regulation used and requested, or
  `limitless` with the events used) and a one-line `source_line`.
- Throat Spray is banned in every Pokemon Champions regulation (M-A to M-D) via
  a new `banned_items` field in `regulations.json`; `validate_team_legality`
  reports it. Source: Bulbapedia's Champions item index (trivia: shown in a
  trailer, not available at release),
  https://bulbapedia.bulbagarden.net/wiki/List_of_items_by_index_number_in_Pok%C3%A9mon_Champions
- Pokemon Champions Regulation M-D (`reg_md_champs`, Version 1.3.0), live from
  2026-12-02T02:00Z to 2027-03-03T02:00Z and now the default Champions
  regulation. Roster is M-C plus 23 species (255): Heatran, Latias, Latios,
  Regirock, Regice, Registeel, Regigigas, Regieleki, Regidrago, Cobalion,
  Terrakion, Virizion, Grumpig, Flygon, Zangoose, Seviper, Kecleon, Porygon-Z,
  Cryogonal, Grafaiai, Flamigo, Dondozo and Tatsugiri. New Mega Stones:
  Heatranite, Tatsugirinite, Latiasite, Latiosite (85 total). "Reg MD" / "MD"
  phrasings resolve to it.
- Every Pokemon Champions Mega now has its post-Mega ability (Serebii,
  2 Dec 2026): all 41 forms, including Mega Absol / Garchomp / Lucario Z,
  both Meowstic genders and the three Mega Tatsugiri. Mega Scrafty now
  Intimidates, Mega Starmie gets Huge Power, and so on. `Mega Lucario Z`
  style names (`-z` suffix) now resolve. Mega Heatran (Water Compaction) and
  Mega Tatsugiri (Special Order) are added to the offline ability table, and
  Heatranite, Tatsugirinite, Latiasite and Latiosite are known Mega Stones.
  "Leek" resolves to PokeAPI's `stick`.
- Damage calc models the Champions signature abilities: Dragonize (Normal
  moves become Dragon, 1.2x), Fire Mane (1.5x Fire), Aura Guard (0.5x contact
  damage taken), Mega Sol (the user's moves act as in sun), Eelevate (Ground
  immunity), Special Order (+1 Sp. Atk on entry) and Piercing Drill (1/4
  damage through Protect, via the new `DamageModifiers.target_protected`).
  Also new: Fairy Aura / Dark Aura (and Aura Break), Protean / Libero STAB on
  every move, Shell Armor / Battle Armor blocking crits, and Infiltrator
  ignoring screens.

### Fixed
- Limitless-backed usage tools no longer return empty spreads. When Limitless
  answers (Reg M-D today has no Smogon file), `get_common_sets` (`top_spreads`)
  and `get_usage_stats` (`spreads`) now fill spreads from the nearest older
  Champions regulation's Smogon chaos file (Reg M-C), labelled in a separate
  `spreads_data_source` block (`regulation_mismatch: true`) and
  `spreads_source_line`, with a warning. Usage, items, abilities, moves and the
  top-level `data_source` stay Limitless. Spreads over 32 SP per stat or 66
  total are dropped; if that file lacks the species or the fetch fails,
  spreads stay empty with the old note. The borrowed lookup runs inside
  `SmogonStatsClient.preserved_session_state()`, so the session's current
  format/month stay on the requested regulation. `scripts/verify_production.py` accepts
  these labelled spreads (the weekly deploy check failed on empty spreads).
- Usage data no longer silently swaps regulations. Reg M-D has no Smogon file
  yet, so M-D sessions were quietly given Reg M-C stats. Usage tools
  (`get_usage_stats`, `get_common_sets`, `get_top_pokemon`,
  `suggest_teammates`, `compare_pokemon_month_over_month`,
  `get_current_format_info`) now use the exact regulation's Smogon file, else
  Limitless team lists, else the older regulation's file with
  `regulation_mismatch: true`, `regulation_used`, `requested_regulation` and a
  warning. Calc tools that borrow an older reg's Champions spreads say so in
  their `data_source`.
- Bare species names PokeAPI has no default entry for now resolve instead of
  returning `pokemon_not_found`: Tatsugiri, Aegislash, Gourgeist, Lycanroc,
  Mimikyu, Morpeko, Maushold, Palafin, Pyroar, Squawkabilly and Toxtricity map
  to their default form. `Mega Tatsugiri` / `tatsugiri-mega` map to
  `tatsugiri-curly-mega` (all three Mega Tatsugiri share stats), and its
  offline ability is Special Order, not base Tatsugiri's Commander.
- Hosted server: requests whose MCP session died with the process (Render
  free-plan spin-down or a redeploy) no longer get 404 "Session not found" or
  400 "Missing session ID". They are served by a stateless session manager
  and logged as `session-rescue reason=missing|unknown`; live sessions keep
  their state, and an `initialize` with a stale id opens a fresh session.
  This mitigates the "Unable to reach" MCP App card error; the host-side half
  of that error is an open Claude bug and may still occur. `/health` now
  reports `started_at` and `uptime_seconds`, the startup log names the `mcp`
  package version, and card resources carry `ttlMs` / `cacheScope` cache
  hints.
- Stat Points were silently ignored on Champions day one. With no session
  regulation and a species missing from the roster data (Heatran before M-D),
  a calc fell back to mainline Reg F: the `attacker_sps` / `defender_sps`
  strings were never read and a Reg F EV spread from April filled the build.
  Explicit Stat Points now force Champions (`detect_champions_format(...,
  sp_spread=True)`) in `calculate_damage_output`, `render_damage_calc` (an
  `SP` suffix), the multi-calc tools and the bulk calcs, and a session set to
  mainline rejects them instead of dropping them. A Champions calc never uses
  a mainline usage spread: with no Champions data yet it uses your Stat Points
  or 0 SP and says so (`champions_notices`), and the response now carries
  `format_system`. The Smogon client walks only Champions formats in a
  Champions session (the live reg, then older Champions regs), 2 months x 2
  ratings, with misses cached for 6 hours (was 12 months x 3 ratings of Reg F,
  48 requests).
- MCP Apps v5 (card URIs now `ui://vgc-mcp/<card>/v5.html`). Damage card
  language switch: going en -> es -> en no longer leaves Spanish names. The en
  `tools/call` was dropped while the es call was still running, and the late
  es answer then overwrote the card. Labels now switch client-side at once
  (English included), the explicit `lang` call supersedes any call in flight
  (request token; stale answers ignored), a failed call keeps the new labels
  with a "names update on the next recalc" note, unsaved editor values survive
  the switch, and a replayed tool result can't flip the language back. A switch
  while the form is invalid still drops the pending answer (it no longer resets
  the edit), the sync pill and "None" options re-translate locally, and names
  already fetched in a language are reused only when that copy was computed
  from exactly the card now shown (every tool argument but the language:
  form inputs, Crit / Helping Hand / Screen, Intimidate and the survival / KO /
  meta-check solvers on screen), so an edited matchup or a newer solver result
  is never rolled back; a language switch also re-runs the solvers on screen
  so the new-language card keeps them. Otherwise a
  failed call keeps the current numbers and says names and results update on
  the next recalc.
- Damage card pickers are now unmistakable dropdowns: moves and items get a
  chevron button, open the full grouped list on click or focus (no typing
  needed), show an option count and an empty state, and tint the current
  option; abilities are a native
  `<select>` of the species' own abilities. Abilities come from a new offline
  table (`species_abilities.json`, 1379 Pokémon incl. forms and Megas, built by
  `scripts/build_species_abilities.py`), so a slow Smogon or PokeAPI no longer
  empties them; each editor option source now times out on its own. The item list
  adds Kee Berry, Maranga Berry, Griseous Core,
  Adamant Crystal and Lustrous Globe.

### Added
- MCP Apps v4 (card URIs now `ui://vgc-mcp/<card>/v4.html`). Damage card:
  survival solver thresholds (`survival_threshold` = 100 / 93.75 / 87.5 /
  81.25 % of rolls, or `avoid_2hko` with exact 16x16 two-hit odds counting
  Sitrus Berry and Leftovers), the SPs/EVs a bulky spread frees up, an
  offensive KO solver (`solve_ko` = OHKO 100%, OHKO 15/16, 2HKO 100%) with
  Apply buttons, a Speed lock (`speed_target`: outspeed N% of a Pokémon's
  Smogon usage spreads, its top spread, a Speed stat, or a fixed Spe
  investment) reserved before the bulk solve, and **Check vs meta**
  (`meta_check`): the defender against the top 8 usage attackers' best move,
  5 s limit, "meta data unavailable" offline. Move / item / ability edits use
  searchable ARIA comboboxes (usage + learnset moves, legal abilities, the
  regulation's items incl. legal Mega Stones); unknown names are rejected.
  All three cards speak en, ja, es, ko, fr, de, it, zh-Hans and zh-Hant
  (`lang`, or detected from localized names, which map to canonical ids
  before the engine); official names come from PokeAPI's CSVs via
  `scripts/build_i18n_names.py`. Render tool descriptions now say when to
  re-render and when to answer in text. No new tools.
- Cards: one polite live region announces recalc, solver, meta-check, copy and
  sync results; the HP bar is a `progressbar` with value text; pills carry
  `aria-pressed` and localized labels. A "Synced to Claude HH:MM" pill appears
  only after `ui/update-model-context` succeeds (10 s timeout; "Not synced"
  otherwise). **Copy Pokepaste** (damage and team cards) and **Copy matchup**
  copy server-built `pokepaste` / `matchup_text` (also in the text fallback;
  Champions sets use the repo's `SPs:` line and round-trip through the paste
  parser), falling back to a selectable textarea when the Clipboard API is blocked.
- Defender Intimidate on the damage card (`apply_intimidate`, default on when
  `attacker_stage` is omitted; any explicit stage, 0 included, wins): -1 Atk, Defiant net +1,
  Competitive -1 Atk / +2 SpA, Guard Dog +1, Contrary +1, Clear Amulet and
  Clear Body / Inner Focus etc. block, Mirror Armor reflects. Badge + toggle in
  the card; solvers and the meta check use the same state. New
  `ability_helpers.intimidate_effect`; `calculate_damage_output` gains an
  opt-in `apply_defender_intimidate` (default off, so existing calls are
  unchanged and the card and the core give identical numbers for identical inputs).

### Fixed
- Damage card Speed lock no longer builds an over-budget spread when the
  current spread is fully allocated (the "already survives" check uses the
  original Speed).
- Localized names resolve per language: the requested `lang` first, then
  English, then other languages (French "Charge" is Tackle with `lang="fr"`).
- Team card Copy Pokepaste exports the original builds, keeping IVs.
- The ability picker lists only the species' abilities; a supplied
  off-species ability is shown in its own group and flagged in the text.
- `compute_intimidate_attack_stage`: Guard Dog now raises Attack by 1 instead
  of blocking.
- `calculate_damage_output` attacker stages default to "omitted": with
  `apply_defender_intimidate`, an explicit stage (0 included) is final instead
  of having Intimidate added on top; callers without the flag are unchanged.
- Damage card: explicit `attacker_stage=0` now overrides Intimidate (the
  editor has an "Auto" stage); card recalcs send `canonical_inputs` so a
  French "Barrage" stays Barrage instead of being re-read as Block.
- MCP Apps v3: the damage card has a collapsible **Customize matchup** panel
  (move, items with the species' legal Mega Stones, abilities, all 25 natures,
  SP or EV spread with caps checked in the card and on the server, attack and
  defense stages with a "-1 Intimidate" chip, Tera outside Champions, weather,
  terrain, single or spread target). **Recalculate** calls
  `render_damage_calc` through the host (`tools/call`, 30 s timeout), redraws
  the whole card, and sends the edited matchup to the model with
  `ui/update-model-context`. Errors show inline without clearing the card;
  hosts without `serverTools` get the exact matchup to ask for. The payload
  adds `inputs` (callable as-is), `move_options`, `item_options`,
  `ability_options`, `natures`, `spread_caps`, `spread_unit`, `regulation`
  and `tera_allowed`; option lists stay out of the text fallback.
- Damage card survival solver: **Survive this hit** calls `render_damage_calc`
  with the new `solve_survival` flag, which finds the defender's minimum
  HP + Def (physical) / SpD (special) investment to survive every roll of the
  active toggle set with the same engine call (SP 0-32 or EV 0/4/12..252 steps;
  the defender's other stats are kept, so the budget is what they leave), or
  says it can't. **Apply spread** loads it and recalculates; **Ask Claude to
  optimize** sends the matchup as a `ui/message`. Edits, recalcs and solves
  push the full matchup (both sets, move, field, stages, Tera, toggles,
  regulation, result, solver result) via `ui/update-model-context`.
  Psyshock, Psystrike and Secret Sword are solved, staged and labelled on
  Def (the engine's `targets_physical_defense` flag), tapping a roll keeps
  the full matchup in that context update, and editor suggestions (usage and
  abilities) load concurrently within 3 s so a slow Smogon fetch can't push
  the card past its timeout.
- Card sprites fall back from the Showdown animated GIF to the gen5 PNG, the
  dex PNG and the monogram (`sprite_urls` in every card payload); reduced
  motion tries the PNGs first. The ani and dex sets lack the newer Champions
  Megas, which gen5 has.
- MCP Apps cards v2 polish: Pokemon Showdown sprites on all three cards
  (`sprite_url` per Pokemon in `structuredContent`, resolved by
  `vgc_mcp/ui/sprites.py`; type-coloured monogram fallback), declared through
  `_meta.ui.csp.resourceDomains` on each `ui://` resource. Cards fill the host
  width, stack under 520px, use 44px tap targets and have WCAG AA light and
  dark themes. Damage card: item, ability and Spread (0.75x) shown once, an
  effectiveness badge, an "Applied modifiers" row separate from the
  "What-if toggles" buttons, an in-game HP bar with "HP left" / "Damage"
  labels, and 16 rolls as 8x2 (4x4 on phones). Team card slots open a detail
  panel; the speed ladder has a segmented Normal / Tailwind / Trick Room
  control. The takeaway box has a full border instead of a side bar. A
  server-written takeaway is generated per toggle set and follows the
  toggles; a model takeaway is labelled as describing the opening calc.
  Monograms have their own AA colours, and speed rows carry types (card
  monogram colour and text fallback); a failed type lookup leaves types
  empty instead of failing the ladder.
- MCP Apps interactive cards (spec 2026-01-26). Three new core tools,
  `render_damage_calc`, `render_team_card` and `render_speed_tiers`, render a
  damage card (HP bar, KO badge, 16 rolls, Crit / Helping Hand / Screen toggles
  with all 8 combinations precomputed), a team card (six slots, regulation,
  legality) and a speed ladder (Normal / Tailwind / Trick Room) in Claude and
  ChatGPT. They return `structuredContent` plus a full text fallback; the cards
  are `ui://vgc-mcp/*.html` resources served on `/mcp` and `/mcp/full`. Data
  tools are unchanged. The damage handler gained an internal `critical_hit`
  flag (default off) for the Crit variants. 209 tools; the core profile is 37.
  `render_team_card` rejects a paste with more than 6 Pokemon instead of
  truncating it, and every card's text fallback lists all displayed values
  (types, modifiers, remaining HP, per-toggle headlines, each roll's % of HP).
- `scripts/apply_regulation.py` adds a Champions regulation from its official
  roster in one command. The new entry is a superset of a parent regulation,
  the parent's end is closed at the new start, and the script prints the
  `mega_evolution.py` stubs needed for new Mega Stones. It has `--dry-run`, is
  idempotent and rejects bad input. See `docs/regulation-updates.md`.

### Changed
- README and `docs/user-guide.md` rewritten for discoverability: setup for
  Claude, ChatGPT and generic MCP clients against the hosted `/mcp` endpoint,
  cold-start note, a tool summary taken from the registry, data sources, and
  how the date-based default regulation works. The README no longer points at
  a Docker image that is not published.

### Fixed
- `render_damage_calc` read Champions Stat Point spreads as EVs: it passed
  `2/32/0/0/0/32` through the `*_evs` parameters, which the engine converts
  EV to SP, so 28 HP SP became 4 (Incineroar 174 HP instead of 198). It now
  resolves the format like `calculate_damage_output`, sends SPs as `*_sps`,
  accepts `SP`/`EV` suffixes and a leading nature, and rejects SP over 32 or
  66 total, EVs over 252 or 508 total, and SPs in a mainline regulation.
  The unit is shown on the card, in `spread_unit` and in the text fallback.
- Hosts kept showing a cached older card after an update. Card URIs are now
  versioned (`ui://vgc-mcp/damage-calc/v3.html`, from `UI_ASSET_VERSION`); a
  test fails if `ui/*` assets change without a version bump.
- Damage card percentages disagreed (headline 76.7%, badge 76.8%): the card
  re-rounded half-up while the engine truncates like Showdown. Headline, KO
  badge, HP bar, rolls and text now share one truncating helper, and the
  headline is built from the same numbers. When the model gives no takeaway,
  the server writes one from the real type effectiveness and KO result.
- `fix_team_issues` now reports Mega Stones the regulation does not allow
  (`illegal_mega_stone`, critical) with a replace-the-item fix, using the same
  `validate_team_rules` check as `full_team_check` and `import_and_analyze`.
  It takes an optional `regulation` (code or phrase such as "Reg MB") to check
  against instead of the session regulation. `validate_team_rules` now also
  returns `illegal_mega_stones`.
- `scripts/sync_regulations.py` no longer overwrites the previous
  regulation's end with a date-only "day before". An open-ended previous reg
  now ends exactly at the new start (exclusive timestamp). A previous reg with
  a later official end, such as Reg MC's 2026-12-02T02:00Z, keeps it, and the
  provisional reg starts at that instant. The provisional reg no longer
  inherits the previous reg's `end_date` either, which gave it an empty
  window (start == end); it is open-ended until the official dates are filled.
- `fix_team_issues` reads the session regulation after parsing a paste, so a
  paste that auto-detects a new regulation (an inferred Reg F session given a
  Champions team) is checked against that regulation, not the old one.

### Changed
- Adding a Champions regulation is now a data-only change.
  `regulation_uses_champions` reads `format_system` from `regulations.json`
  instead of a hardcoded list of codes. Server instructions, tool help and the
  user guide say "the Champions regulation live today" instead of naming Reg
  MC. Tests compare against the live reg from the loader, and a new test
  injects a fake Champions reg to check that every default and detection path
  follows it.
- The default regulation now follows each regulation's dates instead of a
  `current_regulation` pin in `regulations.json` (Reg MC today). End dates may
  be UTC timestamps. Reg MC uses the official window, 2026-09-09T02:00Z to
  2026-12-02T02:00Z (end exclusive); with no newer reg in the file it stays
  the default after that.
- Format auto-detect reads a held Mega Stone or a Stat Point spread as
  Champions, and a 0-restricted team whose Pokemon are all Champions-legal
  now resolves to the Champions regulation live today (Reg F becomes the
  alternative). Imports run detection before building, so an official
  Champions paste's `EVs:` line is read as Stat Points.
- Mega Stones are checked per regulation (`legal_mega_stones`): Garchompite Z,
  Absolite Z, Lucarionite Z, Salamencite, Golisopite and Baxcalibrite are Reg
  MC only, Reg MB adds 16 stones over MA, and mainline regs reject every stone.
- `export_damage_report` PDFs use the same calc-sheet layout as the Excel
  sheet: one row per target × move with the target's spread and the damage
  roll. The header row repeats when a scenario runs onto another page.
- `export_damage_report` Excel sheets are now a calc sheet: one row per
  target × move with the target's nature, per-stat EVs or SPs, item, move,
  damage roll against its HP, % HP and verdict. With no `defender_names` it
  takes the top 20 by usage (was 25).

### Fixed
- `import_and_analyze` no longer fails with `'ParsedPokemon' object has no
  attribute 'name'`. It now runs the same pre-build format detection as
  `import_showdown_team` and builds through `parsed_to_pokemon_build`, so
  `SPs:` lines, SP-scale `EVs:` lines and alias Mega Stones (`GarchompiteZ`)
  import as Champions builds. Legality uses the shared `validate_team_rules`
  (per-reg Mega Stones included), speeds come from the real stat formula, and
  the response adds `regulation_auto_detected` and `import_errors`.
- `import_and_analyze` no longer reports a failed import as a success. When
  any Pokemon in the paste cannot be built it returns a structured
  `api_error` with `import_errors`, and the loaded team is left untouched.
  The replacement is staged first, so a paste that breaks species clause
  returns `species_clause_violation` without clearing the team either.
- `full_team_check(paste=...)` reports `legality.valid: false` with a
  "legality unconfirmed" issue when any Pokemon failed to build, instead of
  calling the surviving part of the team legal.
- `full_team_check(paste=...)` and `fix_team_issues(paste=...)` no longer
  crash on `ParsedPokemon.name` / the missing `get_rules`. They build pastes
  through the same detect-then-build path as `import_and_analyze`, without
  loading the team. `full_team_check` legality now uses `validate_team_rules`
  (allowlists and per-reg Mega Stones included); `fix_team_issues` reports
  Pokemon off a Champions allowlist and failed imports. Both are now marked
  open-world, since a paste fetches species data from PokeAPI.
- Reg F allowed 2 restricted Pokemon; it allows none.
- Reg MA dates were 2026-04-01 to 2026-12-31 and Reg MB started 2026-06-01;
  they are now 2026-04-08 to 2026-06-16 and 2026-06-17 to 2026-09-08. Reg MC
  ended 2027-12-31; it now ends 2026-12-01 (Serebii: M-C runs to 2 December).
- The weekly sync-regulations workflow installs `.[dev]` so its tests run.
- Showdown's concatenated Mega Stone names (`GarchompiteZ`, `CharizarditeX`)
  skipped Mega Stone detection and per-regulation legality; they now go
  through `normalize_item` like the spaced names.
- Bulk calcs and exports showed Champions spreads as `0/0/0/0/0/0`; they now
  show Stat Points with an `SP` suffix, and calc strings use SP values.
- `export_damage_report` and `calculate_bulk_offensive_calcs` fetched the
  top-usage list before resolving the format, so with no regulation set the
  list could come from Reg MC while the spreads came from Reg F (Megas got
  empty spreads). The format is now resolved first, from the current
  regulation (session choice, else `regulations.json`, Reg MC today) rather
  than a guess from the attacker's name. Item names read
  `Assault Vest`, not `Assaultvest`.

### Removed
- The seven deprecated aliases (`outspeed_probability`,
  `outspeed_probability_stored`, `get_meta_speed_tiers`,
  `visualize_team_speed_tiers`, `find_survival_evs_meta`, `optimize_bulk_math`,
  `find_multi_threat_bulk_evs`). The full profile now has 206 tools in 50
  modules. See the table in `docs/api-reference.md` for the replacements.
- 54 internal functions nothing called, seven unused settings, dead
  `if not` checks after `get_pokemon_stats`, and the ignored `num_turns`
  parameter of `compare_item_damage_output`.

### Docs stay current
- `scripts/hooks/check_docs.py` blocks commits and PRs that change behaviour
  without a changelog line, leave the tools catalog stale, break a Markdown link
  or misstate the tool count, and lists the docs that cover the touched code.
  It runs as Claude Code Stop and pre-commit hooks, as `.githooks/pre-commit`
  (`git config core.hooksPath .githooks`) and in CI (`docs-freshness`).
- README, CLAUDE.md and WIKI.md open with the project's objective; stale
  numbers in `docs/ci-cd.md` replaced; the README test badge is the live CI badge.

### Fixed
- `calculate_grassy_terrain_healing` now honours `is_flying` (Tera Flying,
  Air Balloon) instead of ignoring it.

### Backlog fixes
- A misspelled Pokemon, move, item or ability now returns `pokemon_not_found`
  (or `move_not_found`, ...) with a "Did you mean" suggestion instead of
  `internal_error: Not found: pokemon/x`. Handled once in `error_response`.
- Item and chip tools (Assault Vest, Eviolite, Choice items, berries, Focus
  Sash, Life Orb, weather, status, Grassy Terrain, Leftovers, chip
  simulation) read Champions Stat Points (0-32) in a Champions format, via
  the new `calculate_stat_for_format`.
- Gen 9: only Snow boosts Ice-type Defense; the old Hail weather does not.
- Docker image runs as a non-root user, has no curl (Python health check),
  installs non-editable, and caches under `VGC_CACHE_DIR`.
- The production verifier also runs nightly (03:17 UTC) and checks the live
  PokeAPI paths (`quick_damage_check`, `calculate_weather_damage`,
  `get_usage_stats`) plus the typo error. PokeAPI test mocks use
  `spec=PokeAPIClient`, so a call to a method that does not exist fails.
- Shorter, outcome-first descriptions for the longest core tools (core
  descriptions 27% smaller); `set_session_regulation` no longer calls Reg MB
  the default.

### Focused by default
- `/mcp` now serves a 34-tool core profile (damage, survival, speed, spreads,
  team prep, usage, legality, battle copilot, onboarding, export). All 213
  tools stay available at `/mcp/full`, or as the default with
  `VGC_MCP_PROFILE=full`. `/health` reports `profile`, `tools` and
  `tools_total`. The tool count is pinned once in `vgc_mcp/profiles.py`.
- Seven duplicate tools now delegate to one implementation and are marked as
  deprecated aliases, to be removed in the next release:

  | Deprecated | Use instead |
  |---|---|
  | `outspeed_probability`, `outspeed_probability_stored` | `analyze_outspeed_probability` |
  | `get_meta_speed_tiers` | `get_speed_tiers` |
  | `visualize_team_speed_tiers` | `visualize_speed_tiers` |
  | `find_survival_evs_meta` | `find_survival_evs` |
  | `optimize_bulk_math` | `optimize_bulk` |
  | `find_multi_threat_bulk_evs` | `optimize_multi_survival_spread` |

  Their numbers can differ slightly from before because they now run the
  more complete canonical calculation.

### Phone-first output
- Server instructions lead with a one-line verdict, cap tables at 4 columns,
  show one short block per opponent set and send wide grids to the export.
- Fourteen core calc tools return the same contract fields (`headline`,
  `spreads_used`, `data_source`, `showdown_paste`) and publish a typed
  output schema. `analyze_outspeed_probability` moved its old string
  `data_source` to `speed_data_source`.
- Errors carry one `next_step` and at most three suggestions.
- Onboarding is generated from the tool registry and no longer mentions
  `/help`; two new prompts cover tournament prep and replay explanations.
- Spread parameters across the spread, damage and speed tools also accept
  the `HP/Atk/Def/SpA/SpD/Spe` slash string.

### Reliability and security
- The free Render instance stays awake around the clock: each keep-alive
  run pings every 10 minutes for ~5h50m and the next run queues behind it.
- The rate limiter keys on the proxy-appended client address
  (`VGC_MCP_TRUSTED_PROXY_HOPS`) instead of the spoofable leftmost
  `X-Forwarded-For` entry.
- Fixed: with no regulation chosen, a calc that inferred mainline (e.g.
  Flutter Mane vs Incineroar) still pulled Champions usage sets and showed
  them as `0/0/0/0/0/0`. Usage data now follows the inferred format for that
  call only, without changing the session.
- Fixed: 15 tools raised `TypeError` inside their own error handler;
  `find_survival_evs` dropped Def/SpD EVs from its mainline paste;
  `analyze_outspeed_probability` echoed the wrong nature and EVs after its
  meta fallback; four hints named tools that do not exist.

### Internals
- One build factory (`build_pokemon`), one read-only and one session-setting
  format detector, and `DamageModifiers.from_scenario` replace 117
  hand-built builds, 13 private detectors and 45 hand-built modifier sets.
- `spread_tools.py`, `workflow_tools.py` and `damage_tools.py` (11,662 lines)
  are now thin wrappers (1,547 lines) over handler modules in
  `vgc_mcp_core/tools/`.
- `vgc_mcp_core/api` and `vgc_mcp_core/calc` pass strict mypy; the CI
  baseline dropped from 1,149 to 908.
- Docs: seven stale files removed, one docs index, AGENTS.md points to
  CLAUDE.md; tests fail if docs state a tool count other than the pin, or if
  any hint names a missing or deprecated tool.

### Fixed
- ~24 tools failed in production with `internal_error`/`calculation_error`:
  workflow tools (`quick_damage_check`, `analyze_speed_matchup`,
  `compare_pokemon_options`, `find_counter_for`, `check_team_vs_threat`,
  `evaluate_core`, `design_pokemon_for_role`, `optimize_spread`,
  `import_and_analyze`), all six chip-damage tools, all seven item tools
  (Booster Energy, Assault Vest, Eviolite, Choice, Life Orb, Focus Sash,
  berry thresholds), `check_coverage_vs_target` and part of
  `find_speed_benchmark`. Root cause: `PokeAPIClient.get_pokemon`
  returned the raw PokeAPI payload while callers indexed `base_stats` and flat
  `types`, and `get_pokemon_stats` / `get_nature` were called but never
  existed. Tool tests mocked the shape callers wanted, hiding it.
  `get_pokemon` now returns normalized `base_stats` + `types`, the two
  missing client methods exist (`get_nature` uses the local nature table, no
  network), and `tests/api/test_pokeapi_contract.py` runs tools against the
  real client with raw payloads.
- Gen 9 Snow no longer deals 6.25% chip (only legacy Hail does); Ice Body
  now heals in Hail/Snow instead of being reported as "immune"; `"sand"` is
  accepted as Sandstorm instead of silently returning 0 damage.
- MCP `initialize` reported the mcp SDK version (`1.30.0`) as
  `serverInfo.version`; it now reports the package version.

### Changed
- Smogon 404s (unpublished month, retired format) are cached for 1 hour, so
  usage lookups stop re-requesting the same missing chaos files every call.
- Bearer auth compares tokens in constant time; the per-IP rate limiter
  prunes expired buckets instead of growing without bound.
- Docs: tool count 208 -> 213 in CLAUDE.md, WIKI.md, smithery.yaml and
  package READMEs; removed links to the disabled GitHub Discussions and the
  non-existent Smithery icon. CI mypy baseline lowered to 1134.
- Added `docs/REVIEW-2026-10-10.md`.

## [1.0.1] - 2026-09-18

### Champions SP corrections
- Speed analysis uses native SP inputs. Bold Farigiraf reaches 90 Speed at
  10 SP and 95 at 15 SP; benchmark searches account for both sides' Tailwind.
- Completed role, benchmark, and survival recommendations spend all 66 SP
  without exceeding 32 per stat. Item HP adjustments redistribute freed SP
  without changing the chosen HP number or Speed benchmark. Partial analysis
  results explicitly report remaining SP.
- Survival attackers use Champions SPs, preserve sourced spreads, and expose
  SP Showdown pastes. Explicit offensive investment is now respected.
- Champions stat calculations ignore legacy IVs. Nature optimization no longer
  silently sacrifices defensive stats to claim an investment saving.
- Failed benchmark lookups return structured errors instead of a misleading
  recommendation. Impossible Speed benchmarks are marked unverified, final
  survival percentages are recalculated, and Champions tools reject Tera input.
- Fixed invalid-input error codes, hardened allocation completion against unknown
  stat names and fractional inputs, and synchronized package version constants.
- Production verification now exercises Farigiraf's native SP stats, the
  Tailwind Speed benchmark, and the 66-SP recommendation budget over live MCP.

### Changed
- Render deploys are now pinned to `main` and begin only after GitHub CI passes.
  A post-deployment workflow waits for the exact commit SHA, initializes a live
  MCP session, checks all 208 tools, validates the Protosynthesis/Booster Energy
  input schema, and executes a real tool call before marking production verified.
- Health and root responses now expose Render's deployed Git revision and branch
  so releases can be verified end to end instead of relying on deployment timing.
- Smogon chaos data now defaults to the 1630 standard competitive weighting;
  callers can explicitly select 0, 1500, 1630, or 1760 and a `YYYY-MM` month.
  Usage results expose the resolved format, month, rating, and exact source URL.
- Tool discovery is now fail-fast: import failures, misnamed registration
  functions, unresolved required dependencies, empty tool modules, and
  duplicate tool names abort startup instead of exposing a silently partial
  service. `/health` and `/` now report both the 51 discovered modules and 208
  registered tools.
- Added an MCP-UI/MCP Apps architecture decision. Interactive views are a good
  fit for damage, speed, team, spread, and battle workflows, but will live in
  an optional sibling server so the public plain-MCP endpoint remains compatible
  with every client.
- Render and self-host deployment documentation now uses the real
  `vgc-mcp-http` entrypoint and matches the live health response.
- CI now uses the current Node 24 GitHub Action generations
  (`actions/checkout@v7` and `actions/setup-python@v6`).
- Package version bumped to **1.0.0** (the root endpoint previously hardcoded
  "1.0.0" while the package said 0.1.0; both now agree, and the endpoint
  reads the real installed version).
- **All 208 MCP tools modernized to professional MCP Python SDK style.** Every
  tool now declares `Annotated[type, Field(...)]` parameters (descriptions plus
  `ge`/`le`/`min_length` constraints surfaced in the JSON schema), a
  human-readable `title`, and `ToolAnnotations` hints (`readOnlyHint`,
  `destructiveHint`, `idempotentHint`, `openWorldHint`) so MCP clients can
  reason about side effects. Docstring `Args:` blocks were folded into the
  Field descriptions. No tool names, parameter names, defaults, or behavior
  changed.
- Champions documentation corrected against primary sources (Bulbapedia,
  Serebii, Game8): the official closed-form SP formula
  (`HP = Base + SP + 75`, `Stat = floor((Base + SP + 20) x Nature)`) is
  documented and verified bit-for-bit identical to the implementation;
  32 SP == 252 EVs exactly; HOME conversion `SP = (EVs + 4) / 8`.

### Fixed
- `calculate_damage_output` now accepts complete attacker and defender EV
  spreads, including Speed, so Protosynthesis and Quark Drive select the true
  highest non-HP stat. Booster Energy activation is now tri-state: omitted
  infers from the held item, `true` activates it, and explicit `false` is
  authoritative without suppressing sun or Electric Terrain activation.
- The shared Smogon HTTP/cache client now resolves regulation and freshness
  metadata per MCP session instead of retaining the first caller's config.
  Automatic usage lookups search only the active regulation's formats, so
  Reg I, Champions MA, and Champions MB sets cannot silently cross-contaminate.
- Regulation overrides are now isolated per MCP session, alongside team,
  build, and battle state, so one hosted user cannot change another user's
  active format. Auto-detected session formats are also retained by later
  calculations instead of being re-inferred from one ambiguous Pokemon.
- Champions multi-threat bulk optimization now solves physical and special
  defenses independently for each shared HP breakpoint instead of sweeping
  every HP/Defense/SpD combination. The representative regression case drops
  from roughly 85 seconds to under a tenth of a second without changing the
  minimum-allocation objective; a damage-call budget guards the fast path.
- **Connection reliability (claude.ai connectors):** `POST /sse` no longer
  returns a bare 405 — it forwards to the Streamable HTTP handler, so a
  streamable client configured with the legacy `/sse` URL completes its
  handshake anyway (`DELETE /sse` forwards too). Docs and `smithery.yaml`
  now present `/mcp` as the primary connector URL with `/sse` marked
  legacy-only. The keep-alive workflow pings in a 24-minute loop per run to
  survive GitHub cron drift (an external 5-min uptime monitor is still the
  recommended primary pinger). The root
  endpoint reports the real package version instead of a hardcoded "1.0.0".
- Champions has no IVs (every Pokemon acts as 31 IV): `get_pokemon_speed` in a
  Champions session no longer reports an impossible "Brave 0 IV" minimum speed
  and now pins the SP formula to IV 31; presentation instructions now warn
  against recommending 0-Spe/0-Atk IV tech in Champions.
- Showdown import: official Showdown Champions pastes reuse the `EVs:` line
  with SP-scale values (0-32, total <= 66). `parsed_to_pokemon_build` now
  reinterprets such a line as Stat Points when the format resolves to
  Champions (explicit `format_hint`, session regulation, or Mega-name
  inference), instead of misreading it as a mainline EV spread.
- `optimize_dual_survival_spread`: the HP-item-optimization branch crashed with
  `NameError` (undefined `mods1`/`mods2`) whenever a defender item triggered an
  HP EV adjustment. Damage modifiers are now rebuilt for the re-verification
  pass, and regression tests cover the path.
- `compare_speed` / team-template speed benchmarks in workflow tools crashed with
  `NameError: EV_BREAKPOINTS_LV50` when the slower Pokemon needed EV suggestions
  (missing module-level import).
- Restored Python 3.11 compatibility: `check_build_for_mistakes` used 3.12-only
  nested f-string quoting; the full test suite now passes on 3.11, 3.12 and 3.13,
  matching `requires-python >= 3.11`.
- `calculate_damage`: removed a local `dataclasses.replace` import that shadowed
  the module-level import.
- Pydantic v2 deprecation: `BaseStats` now uses `ConfigDict` instead of
  class-based `Config`.

### Added
- Streamable HTTP transport at `/mcp` (what Claude.ai custom connectors and
  current MCP clients expect), served alongside the legacy HTTP+SSE
  transport at `/sse`. Root and `/health` endpoints advertise both.
- Champions EV->SP auto-conversion at tool entry points: `add_to_team`,
  `swap_team_pokemon`, `create_build` and `modify_build` now detect EV-scale
  input (any stat > 32) in a Champions (Reg MA/MB) session and convert it to
  Stat Points (1 SP = 8 EVs, rounded up, trimmed to the 66 budget) instead of
  rejecting it with "exceeds per-stat max (32)". Responses include an
  `sp_conversion` note showing the translation. Native SP input (all stats
  0-32) passes through unchanged; mainline sessions are unaffected.
  (`coerce_champions_allocation` in `vgc_mcp_core.calc.conversion`.)

### Changed
- Lint: cleaned up the entire historical ruff backlog (~1,900 findings — unused
  imports, unsorted imports, dead assignments, misplaced module-level imports,
  one-line `if` statements, ambiguous names). `ruff check src/ tests/` is now
  clean and CI enforces it as a hard gate.
- CI matrix now tests Python 3.11, 3.12 and 3.13.
- README/smithery badges updated to the real counts (208 tools, 1,417 tests).
- Deduplicated setup documentation (SETUP_GUIDE.md, LOCAL_SETUP.md)
- Simplified README.md with focus on quick start
- Updated USER_GUIDE.md to focus on usage rather than setup
- Improved documentation cross-linking
- Prioritized free Claude Desktop local setup in all docs

### Added
- Comprehensive production documentation:
  - `docs/technical-guide.md` - MCP architecture explained for beginners
  - `docs/development.md` - Developer workflow and contribution guide
  - `docs/deploy.md` - Deployment options (Docker, Fly.io, Render, self-hosted)
  - `docs/api-reference.md` - Complete tool catalog with examples
  - `docs/faq.md` - Frequently asked questions and troubleshooting
  - `CONTRIBUTING.md` - Contribution guidelines and code of conduct
  - `LICENSE` - MIT License
- Beginner-friendly MCP protocol explanations with analogies
- Complete API reference documenting all 157+ tools
- Deployment guides for multiple platforms

### Removed
- Build artifacts (`dist/` directory) from repository
- Redundant setup instructions across multiple docs

## [0.1.0] - 2026-01-28

### Fixed
- **Critical**: Fixed 3 damage calculation bugs - all calculations now match Pokemon Showdown exactly ([6019acb](https://github.com/MSS23/vgc-mcp/commit/6019acb))
  - Corrected damage formula rounding behavior
  - Fixed type effectiveness multiplier stacking
  - Fixed critical hit damage calculation
- **Critical**: Fixed Life Orb + Sheer Force interaction in damage calculations ([4f29388](https://github.com/MSS23/vgc-mcp/commit/4f29388))
  - Life Orb recoil is correctly negated when Sheer Force activates
  - Life Orb boost is properly applied to moves with secondary effects
- Fixed speed stage and HP EV calculation bugs ([014645f](https://github.com/MSS23/vgc-mcp/commit/014645f))
  - Speed stages now correctly apply in speed comparisons
  - HP EV calculations now account for rounding properly
- Fixed Surging Strikes calculation for Ogerpon ([78bbd2d](https://github.com/MSS23/vgc-mcp/commit/78bbd2d))
  - Removed incorrect Tera type assumption in damage calculations
- Fixed Ogerpon Tera type display in spread optimization tools ([e2e9816](https://github.com/MSS23/vgc-mcp/commit/e2e9816))

### Added
- Multi-survival spread optimization (`optimize_multi_survival_spread`) for 3-6 threats
- Dual survival spread optimization (`optimize_dual_survival_spread`)
- Prominent Showdown paste output in all spread tools ([f4f2697](https://github.com/MSS23/vgc-mcp/commit/f4f2697))
- `pokemon_build_to_showdown` utility function ([6e510e9](https://github.com/MSS23/vgc-mcp/commit/6e510e9))
- Comprehensive spread optimization with damage caching (7x speedup)

### Changed
- **Documentation**: Prioritized free Claude Desktop local setup ([3c1093a](https://github.com/MSS23/vgc-mcp/commit/3c1093a))
  - Updated all setup guides to emphasize local = free
  - Clarified remote setup requires premium subscription
  - Improved verification steps
- Improved Smogon auto-fetch behavior ([1dd5d78](https://github.com/MSS23/vgc-mcp/commit/1dd5d78))
  - Auto-fetch is prevented when user manually specifies EVs
  - Respects explicit EV configurations
- Enhanced survival EV calculations with better error messages
- Optimized bulk optimization performance with caching

### Technical
- All damage calculations verified against Pokemon Showdown
- Extensive test coverage for Gen 9 mechanics
- Support for Gen 9 abilities: Protosynthesis, Quark Drive, Embody Aspect, Mind's Eye, Scrappy
- Support for Gen 9 moves: Ivy Cudgel, Psyblade, Collision Course, Electro Drift, Salt Cure
- Full Tera type mechanics including Stellar type
- Multi-hit move support (Surging Strikes, Population Bomb, etc.)
- Complete VGC Regulation H legality checking

## [0.0.1] - 2025-12-15

### Added
- Initial release of VGC MCP Server
- 157+ tools for competitive Pokemon team building
- Full Gen 9 damage formula implementation
- Smogon usage statistics integration
- Speed tier analysis
- EV/IV optimization
- Team import/export (Showdown paste format)
- VGC format legality checking
- Coverage analysis and threat identification
- MCP-UI support for interactive displays
- Three server variants: full, lite, micro
- Local (stdio) and remote (HTTP/SSE) deployment options
- Docker, Fly.io, and Render deployment configs
- Comprehensive test suite (337+ tests)
- API response caching (7-day TTL)

---

## Version History

- **0.1.0** (2026-01-28): Critical bug fixes, multi-survival optimization, documentation improvements
- **0.0.1** (2025-12-15): Initial release

[Unreleased]: https://github.com/MSS23/vgc-mcp/compare/v0.1.0...HEAD
[0.1.0]: https://github.com/MSS23/vgc-mcp/compare/v0.0.1...v0.1.0
[0.0.1]: https://github.com/MSS23/vgc-mcp/releases/tag/v0.0.1
