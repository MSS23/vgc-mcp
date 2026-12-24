# Security threat model

## What is protected
- Private team projects saved by a player (`docs/team-projects.md`).
- Separation of one session's team, build and regulation state from another's.
- Availability of the free hosted instance.
- Correctness of answers and the integrity of what is published (`server.json`, `.github/workflows/publish-mcp.yml`).
- The developer PC when agents run here.

## Trust boundaries
- MCP client to server: every tool argument is untrusted.
- The hosted HTTP server is public and anonymous by design (`src/vgc_mcp/server.py`).
- Local stdio trusts the OS account (`src/vgc_mcp/tools/project_tools.py`).
- Outside data: PokeAPI, Smogon, Limitless, Pikalytics, PokePaste (`src/vgc_mcp_core/api/`).
- Share links: the URL fragment is user-controlled input (`src/vgc_mcp/share.py`).

## Realistic attackers
- Someone flooding the public endpoint.
- Someone trying to read another player's projects or session state.
- A crafted team paste, name or share link meant to inject into a card or page.

## Controls that exist
- Optional bearer token and per-IP rate limit, set by environment variables (`src/vgc_mcp/http_middleware.py`). The limiter does not trust the client-supplied forwarded address.
- CORS allows any origin but no credentials (`src/vgc_mcp/server.py`).
- Projects need a private directory and a per-player key, stored as a digest and compared in constant time. A session ID never grants access (`src/vgc_mcp/tools/project_tools.py`). Size and count limits apply (`docs/team-projects.md`).
- Per-session state. A lost session gets `session_lost`, never someone else's team (`src/vgc_mcp/http_middleware.py`).
- Cards render data with `textContent`, sprites only from Showdown (`src/vgc_mcp/ui/`).
- Telemetry keeps tool name, timing and outcome, no arguments or IPs (`src/vgc_mcp/telemetry.py`).
- The container runs as an unprivileged user (`Dockerfile`). Workflows use narrow permissions (`.github/workflows/ci.yml`).
- Agent guard rails: `scripts/hooks/safety-guard.mjs`, tested in `tests/test_safety_guard.py`.

## Accepted risks
- No authentication by default, so anyone can call public tools.
- `/stats` and `/health` are public and hold no user content.
- DNS-rebinding protection is off for the HTTP app because it targets a public TLS host (`src/vgc_mcp/server.py`).
- Share links can be edited and cannot be revoked. Anyone with the link sees the shared set (`README.md`).
- Project data is plaintext SQLite inside a protected directory (`docs/team-projects.md`).

## Not worth defending against
- Copying public game data or calculator results.
- A user sending odd but harmless stats to get an odd answer. Return a clear error where cheap.
- A user tampering with their own share link or local cache.
- Adding accounts or auth to read-only calculations.

## Rules for agents
- Never log or persist share fragments or private teams (`CLAUDE.md`).
- Never ask for keys or passwords in chat (`src/vgc_mcp_core/presentation.py`).
- Validate new inputs at the tool boundary and bound sizes and outbound requests.
- Never work around a safety-guard refusal (`AGENTS.md`).
