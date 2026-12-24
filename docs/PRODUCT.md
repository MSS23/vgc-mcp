# Product

## Who it is for
Competitive Pokemon doubles players who ask questions inside the AI assistant they already use, often on a phone. Both mainline VGC and Pokemon Champions (`CLAUDE.md` "Project Overview", `README.md`).

## The job
Give exact answers on damage, spreads, speed and team preparation (`CLAUDE.md`).

## Success
- Calcs match Pokemon Showdown's calculator roll for roll.
- The format is detected without the user asking.
- The model picks the right tool first time.
- The hosted server stays free.

(All four from `CLAUDE.md`.)

## Principles that settle trade-offs
1. **Accuracy first.** A number that disagrees with Showdown is a bug.
2. **Never swap data silently.** Say which regulation, month and source was used (`src/vgc_mcp_core/data_source.py`, `CLAUDE.md`).
3. **Label what is assumed.** Assembled or assumed spreads are never presented as observed or verified sets (`src/vgc_mcp_core/presentation.py`).
4. **Fewer visible tools beat more.** `/mcp` serves a core set, `/mcp/full` serves all (`src/vgc_mcp/profiles.py`).
5. **Phone first.** Verdict first, narrow tables, spreads on their own lines (`src/vgc_mcp_core/presentation.py`).
6. **Hand back something usable.** Spread answers include a Showdown paste (`CLAUDE.md`).
7. **Act on teams only when asked.** Save or delete projects only on request. Never post a share link (`src/vgc_mcp_core/presentation.py`).
8. **Free hosting limits the design.** Render free plan, sleep after idle, in-memory sessions (`render.yaml`, `CLAUDE.md`).

## What it deliberately does not do
- It does not require an account for calcs. Hosted private projects are the exception and need operator-issued keys (`docs/team-projects.md`).
- It does not need a browser application or a replay upload (`src/vgc_mcp_core/presentation.py`).
- It does not put card UI on data tools. Only the render tools have it (`src/vgc_mcp/tools/render_tools.py`).
- It does not claim that "no candidate found" proves something is impossible (`src/vgc_mcp_core/presentation.py`).
- It does not deploy on push (`render.yaml`).
