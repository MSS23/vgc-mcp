# Local gate: everything must pass before a change is merged to dev.
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts/check.ps1
# See AGENTS.md "Local gate". Output goes to gate-artifacts/ (git-ignored).
param([switch]$Locked)  # internal: set on the re-run below, so it can never loop
# One heavy check at a time on this PC: re-run under the machine-wide lock.
# Without fleet-ops the shim runs the gate directly; without node there is no lock.
if (-not $Locked -and $env:FLEET_HEAVY_LOCK_HELD -ne '1' -and (Get-Command node -ErrorAction SilentlyContinue)) {
    node "$PSScriptRoot/with-heavy-lock.mjs" powershell -NoProfile -ExecutionPolicy Bypass -File "$PSCommandPath" -Locked
    exit $LASTEXITCODE
}
$ErrorActionPreference = 'Stop'
$root = Split-Path $PSScriptRoot -Parent
Push-Location $root
$savedPythonPath = $env:PYTHONPATH
$savedCacheDir = $env:VGC_CACHE_DIR
$results = @()

function Invoke-Step([string]$Name, [scriptblock]$Body) {
    Write-Host "`n=== $Name ===" -ForegroundColor Cyan
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $global:LASTEXITCODE = 0
    & $Body | Out-Host
    if ($LASTEXITCODE -ne 0) { throw "$Name failed (exit $LASTEXITCODE)" }
    $script:results += '{0,-22} pass  {1,6:n1}s' -f $Name, $timer.Elapsed.TotalSeconds
}

try {
    $py = Join-Path $root '.venv\Scripts\python.exe'
    if (-not (Test-Path $py)) { throw 'No .venv. Run: python -m venv .venv; .venv\Scripts\python -m pip install -e ".[dev,remote]" jsonschema' }

    $artifacts = Join-Path $root 'gate-artifacts'
    # verify/ holds evidence kept by .cursor/skills/verify-vgc-mcp.
    if (Test-Path $artifacts) { Get-ChildItem $artifacts -Force -Exclude 'verify' | Remove-Item -Recurse -Force }
    New-Item -ItemType Directory -Force $artifacts | Out-Null

    Invoke-Step 'lint (ruff)' { & $py -m ruff check src/ tests/ scripts/ }

    Invoke-Step 'types (mypy ratchet)' {
        # ci.yml owns the baseline; the error count may only go down.
        $ci = Get-Content .github/workflows/ci.yml -Raw
        if ($ci -notmatch 'MYPY_BASELINE: "(\d+)"') { throw 'MYPY_BASELINE not found in ci.yml' }
        $baseline = [int]$Matches[1]
        $out = & $py -m mypy src/vgc_mcp_core src/vgc_mcp
        # Exit 1 = type errors (counted below). 2 = mypy itself failed.
        if ($LASTEXITCODE -gt 1) { $out | Out-Host; throw 'mypy crashed' }
        $count = @($out | Select-String '^.+: error: ').Count
        "mypy errors: $count (baseline $baseline)"
        if ($count -gt $baseline) { $out | Out-Host; throw "mypy errors increased: $count > $baseline" }
        $global:LASTEXITCODE = 0
    }

    Invoke-Step 'regulations + docs' {
        & $py scripts/validate_regulations.py
        if ($LASTEXITCODE -ne 0) { return }
        $before = (Get-FileHash docs/tools-catalog.md).Hash
        & $py scripts/build_catalog.py
        if ($LASTEXITCODE -ne 0) { return }
        if ((Get-FileHash docs/tools-catalog.md).Hash -ne $before) { throw 'docs/tools-catalog.md was stale and has been regenerated: review and commit it.' }
        & $py scripts/hooks/check_docs.py --base origin/dev
    }

    Invoke-Step 'tests (pytest)' { & $py -m pytest tests/ -q --tb=short }

    Invoke-Step 'build + install wheel' {
        & $py -m pip wheel . --no-deps --quiet --disable-pip-version-check -w gate-artifacts/dist
        if ($LASTEXITCODE -ne 0) { return }
        $wheel = (Get-ChildItem gate-artifacts/dist/*.whl).FullName
        & $py -m pip install $wheel --no-deps --quiet --disable-pip-version-check --target gate-artifacts/site
        if ($LASTEXITCODE -eq 0) { "built $(Split-Path $wheel -Leaf)" }
    }

    # From here on, import the built wheel instead of src/, with a throwaway API cache.
    $env:PYTHONPATH = Join-Path $artifacts 'site'
    $env:VGC_CACHE_DIR = Join-Path $artifacts 'cache'
    Invoke-Step 'smoke (HTTP + MCP)' { & $py scripts/gate_smoke.py server }
    $env:PYTHONPATH = $savedPythonPath

    # Playwright is not a project dependency: use whichever Python already has it.
    $shots = @($py, 'python') | Where-Object {
        & $_ -c "import importlib.util as u, sys; sys.exit(u.find_spec('playwright') is None)"
        $LASTEXITCODE -eq 0
    } | Select-Object -First 1
    if ($shots) { Invoke-Step 'smoke (screenshots)' { & $shots scripts/gate_smoke.py screens } }
    else { $results += 'smoke (screenshots)    SKIPPED: no Python with Playwright found' }

    Write-Host "`nLOCAL GATE PASSED" -ForegroundColor Green
    $results | Out-Host
    $code = 0
}
catch {
    $results | Out-Host
    Write-Host "`nLOCAL GATE FAILED: $_" -ForegroundColor Red
    $code = 1
}
finally {
    $env:PYTHONPATH = $savedPythonPath
    $env:VGC_CACHE_DIR = $savedCacheDir
    Pop-Location
}
exit $code
