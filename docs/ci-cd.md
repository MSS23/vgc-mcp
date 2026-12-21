# CI/CD — How It Works

How code gets from your laptop to `https://vgc-mcp.onrender.com`, what checks
it passes on the way, and what to do when one fails.

---

## The short version

```
scripts/check.ps1 (your machine)   the gate; run before every merge to dev
   |  green + diff reviewed by a different model
   v
one squashed commit on dev         a push starts no workflow and no build
   |  owner's explicit yes
   v
manual Render deploy of main       render.yaml: autoDeployTrigger: off
   |
   v
scripts/verify_production.py       checks the live revision and MCP endpoint
```

Run the gate with:

```powershell
powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
```

`.githooks/pre-push` runs the same gate before every push once
`git config core.hooksPath .githooks` is set. The push is refused if the gate fails or
cannot start, so a machine without Windows PowerShell cannot push with these hooks on.

It stops at the first failure and writes to `gate-artifacts/` (git-ignored).
AGENTS.md "Local gate" has the merge rules. Every GitHub workflow is
`workflow_dispatch`; `deploy-verify.yml` (Monday 03:17 UTC) and `wake.yml`
(06:40 and 06:55 UTC) also keep their schedules.

The gate does not cover Python 3.11/3.12 or the `damage-oracle` and `docker`
jobs. Start the CI workflow by hand from the Actions tab when a change touches
those.

No workflow here holds a Render API key or runs a deploy, so `ci.yml` only needs
`permissions: contents: read`.

---

## CI — the manual workflow

`ci.yml` runs its jobs in parallel when started from the Actions tab.

### 1. `test` — the actual gate

Runs the full suite on **Python 3.11, 3.12 and 3.13** when started on `main`
(`fail-fast: false`, so one version failing still tells you about the others),
and on **3.13 only** for any other branch.

Integration tests that hit live PokeAPI/Smogon are **excluded by default** via
`addopts = "-m 'not integration'"` in `pyproject.toml`. This is deliberate: CI
must never go red because Smogon had a bad afternoon. Run them yourself with:

```bash
python -m pytest tests/ -m integration
```

The same job then runs **ruff** as a hard gate over `src/`, `tests/` and
`scripts/verify_production.py`.

### 2. `typecheck` — mypy strict, ratcheting

mypy is configured `strict = true`, which currently produces ~1301 findings —
mostly bare `dict`/`list` annotations, not bugs. Historically this ran with
`continue-on-error: true`, which meant it was *reported but unenforced*: the
count could grow forever and nobody would know.

It is now a **ratchet**:

```yaml
env:
  MYPY_BASELINE: "1301"
```

- Count goes **up** → CI fails. You added new type debt; fix it.
- Count goes **down** → CI passes and prints a notice telling you to lower the
  baseline. Do that in the same PR.
- Count hits **0** → delete the whole step body and replace it with a plain
  `python -m mypy src/vgc_mcp_core src/vgc_mcp`.

This buys enforcement today without blocking on a 1300-line annotation sweep.

> **Why not just fix all 1301?** Because ~494 are `type-arg` (a bare `dict`
> where `dict[str, Any]` was meant) with no behavioural bug behind them.
> Enforcement now beats a perfect number later.

### `docs-freshness` — the rest of the docs can't rot either

The local gate runs `scripts/hooks/check_docs.py --base origin/dev`. (The CI job of
this name only runs on pull requests, so a manual CI run skips it.) It fails
when behaviour under `src/` changed without a `CHANGELOG.md` line (skip with
`[no changelog]` in the PR title), when the tools catalog is stale, when a
Markdown link points at a missing file, or when README / CLAUDE.md / AGENTS.md /
WIKI.md state the wrong tool count. It also prints the docs that usually
describe the files the PR touched. The same script runs before each local
commit (`git config core.hooksPath .githooks`) and as Claude Code's Stop and
pre-commit hooks (`.claude/settings.json`), so problems surface early.

### 3. `catalog-drift` — docs can't rot

`docs/tools-catalog.md` is **generated from the live server**, not hand-written.
This job regenerates it and fails if the result differs from what's committed.

The local gate makes the same check. If it stops you:

```bash
python scripts/build_catalog.py   # then commit docs/tools-catalog.md
```

### 4. `validate-regulations` — data integrity

`regulations.json` drives format legality across the whole server. This job:

1. Runs `scripts/validate_regulations.py` — JSON schema check plus router-alias
   drift detection.
2. Runs the champions alias/regulation consistency tests.

Drift between `regulations.json` and the router's alias map produces *silent*
wrong answers rather than crashes, which is exactly the class of bug worth a
dedicated gate.

### 5. `docker` — the image builds *and* serves

`Dockerfile` is a documented deployment path (`docs/deploy.md` covers Docker and
Fly.io, and `fly.toml` builds from it) but nothing in CI exercised it, so a
broken Dockerfile only surfaced at deploy time.

This job does two things, and the second matters more than the first:

1. `docker build` — proves it compiles.
2. Boots the container and polls `http://localhost:8000/health` for 30s —
   **proves the image actually serves traffic**. On failure it dumps
   `docker logs` so you can see why.

A build that succeeds and then crashes on startup is the failure mode worth
catching, and only step 2 catches it.

---

## CD — how the deploy actually happens

### `render.yaml`

```yaml
branch: main
buildCommand: python -m pip install -e ".[remote]"
startCommand: vgc-mcp-http
healthCheckPath: /health
autoDeployTrigger: off
```

`autoDeployTrigger: off` means no Git push deploys. Deploys start by hand from the
Render dashboard. (Note: `autoDeployTrigger` replaced Render's deprecated
`autoDeploy` field — don't reintroduce the old one.)

### `deploy-verify.yml` — trust but verify

Started by hand after a deploy, it checks out the dispatched revision and runs:

```bash
python scripts/verify_production.py --expected-sha "$EXPECTED_SHA" --timeout 900
```

This polls the live service until the revision it reports matches that commit,
then smoke-tests the real MCP endpoint. **A green gate tells you nothing about
what Render is currently serving** — this is the job that closes that gap.

It also runs weekly (Mondays 03:17 UTC) against whatever is live, so an upstream
change (PokeAPI, Smogon) that breaks real tool calls shows up even when nobody
pushes. You can also run it locally:

```bash
python scripts/verify_production.py
# Production verified: revision=<sha> profile=core tools=<core> tools_total=<full> url=https://vgc-mcp.onrender.com
```

### `sync-regulations.yml` — manual only

Checks Smogon's stats listing for a format `regulations.json` does not know and
opens a PR with a provisional entry. It no longer runs on a schedule: start it
from the Actions tab (`workflow_dispatch`) after Smogon posts a month's stats.

### `wake.yml` — morning wake-up

Two scheduled runs (`40 6 * * *` and `55 6 * * *` UTC, plus manual dispatch)
GET `/health` with retries and then require a 200, so the free Render instance
is awake before the morning. No checkout, `permissions: {}`, 4-minute timeout.
On Mondays at 06:50 UTC a second job, `sprites`, checks out the repo and runs
`scripts/check_sprites.py` instead (read-only; fails when a Pokemon legal today
has no Showdown sprite).

### `publish-mcp.yml` — MCP Registry, manual only

Publishes `server.json` to the official MCP Registry with GitHub OIDC (no
secrets). It downloads `mcp-publisher` at a pinned version and verifies its
signature with cosign before use. Run it from the Actions tab only after
bumping the version: a published version cannot be reused, and
`server.json`'s `version` must equal `pyproject.toml`'s.

### Keep-alive (removed)

`keep-alive.yml` pinged `/health` around the clock with chained ~6-hour runs.
It was the largest Actions cost, so it was removed. Render's free tier now
sleeps after 15 minutes idle, and the 20-60s wake-up can break the first Claude
connector handshake. To keep it awake, point an external 5-minute pinger (any
free uptime monitor) at `https://vgc-mcp.onrender.com/health`. Render's
Starter plan never sleeps.

---

## Dependabot

`.github/dependabot.yml` was added because CI had **no CVE signal at all** —
nothing told you when `httpx` or `pydantic` shipped a security patch.

- **pip**, weekly — dev toolchain (`pytest*`, `ruff`, `mypy`) is grouped into a
  single PR, since reviewing five low-risk tooling bumps separately is noise.
  Runtime deps get individual PRs, because those deserve real review.
- **github-actions**, monthly — pinned action versions go stale silently and
  eventually break when GitHub retires a runner image.

Dependabot PRs start no CI. Check out the branch and run the local gate before
merging one.

---

## Running the Docker check locally

```bash
docker build -t vgc-mcp:ci .                    # requires Docker
```

---

## When something fails

| Symptom | Cause | Fix |
|---|---|---|
| `docs/tools-catalog.md is stale` | Added a tool, didn't regenerate | `python scripts/build_catalog.py`, commit |
| `mypy errors increased: N > baseline` | New type debt | Fix the new findings, or justify raising the baseline |
| mypy notice: count dropped | You cleaned some up | Lower `MYPY_BASELINE` in `ci.yml` |
| `container failed /health within 30s` | Image builds but won't serve | Read the dumped `docker logs`; check `[remote]` extra installs |
| `validate_regulations` fails | `regulations.json` ↔ router alias drift | Re-sync the alias map |
| `Docs are stale` / `CHANGELOG.md not updated` | Code changed without its docs | Do what the message lists, or `[no changelog]` in the PR title for a pure refactor |
| `deploy-verify` fails on the revision | Nobody started the Render deploy, or it deployed a different SHA | Check the Render dashboard |
| Tests fail only on 3.11 | Version-specific syntax | Check f-string nesting — this has bitten before |
| Connector handshake times out | Free dyno slept | Expected on free tier; retry, or add an external pinger (see Keep-alive above) |

---

## Adding a new gate

Add an `Invoke-Step` to `scripts/check.ps1`. Keep the whole gate under five minutes.

Two rules worth keeping:

1. **Never let a gate depend on a third-party service.** That's what the
   `integration` marker is for. A gate that goes red when Smogon is down trains
   people to ignore red.
2. **Prefer a gate that proves behaviour over one that proves shape.** The
   docker job builds *and* boots for exactly this reason.
