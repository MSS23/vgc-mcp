# Design: tools, output and cards

`CLAUDE.md` holds the full rules. This page is the short map.

## Tool design
- Logic lives in `src/vgc_mcp_core/`. Modules in `src/vgc_mcp/tools/` are thin wrappers, auto-discovered.
- A new tool means: bump `FULL_TOOL_COUNT` (`src/vgc_mcp/profiles.py`), rebuild `docs/tools-catalog.md`, and add to `CORE_TOOLS` only if most users need it.
- Tool descriptions are the interface the model reads. Keep them specific about units (EVs or Stat Points).
- Build Pokemon with `build_pokemon`. Detect format with `detect_champions_format` (`CLAUDE.md`).
- Stat Points always mean Champions. Never silently convert or drop them.

## Output
- Calc tools return `headline`, `spreads_used`, `data_source`, `showdown_paste` through `src/vgc_mcp_core/tools/response_contract.py`.
- Errors come from `src/vgc_mcp_core/utils/errors.py`: one `next_step`, at most three suggestions.
- Server-wide display rules: `src/vgc_mcp_core/presentation.py`. Lead with the verdict, at most 4 columns, wide grids go to `export_damage_report`.
- A new result field must not remove or rename existing ones without updating tests and `docs/api-reference.md`.

## Cards (MCP Apps)
- Concept: a battle readout. Each card leads with the one thing the user came for (the damage range and HP bar, your place in the speed order, the team sheet), then plain sections separated by hairlines. No boxes around every block, no decorative gradients.
- Badges mark exceptions only (KO, speed tie, illegal team, failed check). Neutral buttons; the one filled accent is the pressed or primary state.
- Render tools return `structuredContent` plus a Markdown text block with every displayed value, so text-only clients lose nothing.
- Static HTML in `src/vgc_mcp/ui/`. Shared tokens in `ui/base.css`, bridge in `ui/bridge.js`. Reuse both.
- Data goes in with `textContent` only. The only network fetch is Showdown sprites (`ui/sprites.py`).
- Changing any `ui/` asset means bumping `UI_ASSET_VERSION` and the hash in `tests/test_mcp_apps_v3.py`.
- Labels exist in all languages in `ui/i18n_strings.json`.

## Tokens, accessibility, motion
- Colours follow host variables, with own `*-bg` / `*-fg` pairs that pass 4.5:1 in light and dark (`ui/base.css`, `tests/test_mcp_apps_v2.py`).
- Keep `focus-visible` outlines and the one `aria-live` region per card. Announce through `A.announce`.
- Respect `prefers-reduced-motion`: static sprites first, no pulse (`ui/bridge.js`, `ui/base.css`).
- Check cards at 390px wide.
