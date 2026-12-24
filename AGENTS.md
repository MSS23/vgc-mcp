# AGENTS.md

Instructions for coding agents (Codex, Claude Code and others) working in this
repository live in [CLAUDE.md](CLAUDE.md). Read it first; it is the single
source of truth for commands, architecture, the mainline vs Champions format
split, the response contract and output-format rules.

Quick facts:

- Install: `pip install -e ".[dev,remote]"`; run tests with `python -m pytest tests/ -q`.
- The server registers 216 tools; `/mcp` serves the 44-tool core profile and
  `/mcp/full` serves everything (`src/vgc_mcp/profiles.py`).
- Logic goes in `src/vgc_mcp_core/`; tool modules in `src/vgc_mcp/tools/` are
  thin wrappers. Build Pokemon with `build_pokemon`, detect the format with
  `detect_champions_format`, and return errors through
  `vgc_mcp_core/utils/errors.py`.
- Docs stay current: `scripts/hooks/check_docs.py` runs before commits and in the local gate
  (see "Keeping docs alive" in CLAUDE.md).
- Agent tooling (caveman, ponytail, graphify) is described in
  [docs/agents/tooling.md](docs/agents/tooling.md).

## Safety hooks

`scripts/hooks/safety-guard.mjs` runs before Claude Code's shell and file tools
(`.claude/settings.json`). It refuses force pushes, skipped git hooks,
`git reset --hard`, secret files (`.env`, keys, credentials), recursive deletes and
file edits outside the repo, downloads piped into a shell, and `format`, `diskpart`
and `shutdown`. File edits are also allowed in `~/.t3/grokbot-briefs` and the temp
folder. If it refuses a call, use another approach or ask the user; do not work
around it. Change a rule together with its cases in `tests/test_safety_guard.py`.

Codex does not run this hook. `.codex/config.toml` sets
`sandbox_mode = "workspace-write"` instead, so Codex writes only inside the repo and
the temp folder.

## Local gate

GitHub Actions and Render never run on a push. Checks run on your machine:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
```

It stops at the first failure: ruff, mypy ratchet, regulations and docs checks,
pytest, wheel build and install, then a smoke test of `vgc-mcp-http` from that
wheel plus card screenshots in `gate-artifacts/screenshots/`. It needs `.venv`
with `.[dev,remote]` and `jsonschema`. Screenshots are skipped, with a notice, if
no Python on the machine has Playwright.

One heavy check runs at a time on Manraj's PC: the gate re-runs itself through
`scripts/with-heavy-lock.mjs` and prints `[heavy-lock] waiting` while another repo's
check is running. Elsewhere the gate just runs.

To prove a feature the way a user sees it, use the [verify-vgc-mcp](.cursor/skills/verify-vgc-mcp/SKILL.md) skill.
Claude Code loads it as the `verify` skill. Read [PRODUCT](docs/PRODUCT.md), [DESIGN](docs/DESIGN.md) or [SECURITY](docs/SECURITY.md) before a product, output or security decision.

`.githooks/pre-push` runs the gate before every push (once per clone:
`git config core.hooksPath .githooks`). Never skip it. If it fails, fix the cause.

1. Run the gate until it is green.
2. Have a different model review the diff.
3. Squash to one commit, then merge and push to `dev`.

Production changes only on Manraj's explicit yes: start a manual deploy of `main`
in the Render dashboard, then verify the live URL with
`python scripts/verify_production.py --expected-sha <sha>`. This repo has no Vercel
project. Repos that do use `vercel pull --yes --environment=production`,
`vercel build --prod`, then `vercel deploy --prebuilt --prod`.
