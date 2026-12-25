# Verification script for codex-limits and codex-launcher integration
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projDir = Split-Path -Parent $scriptDir
$repoRoot = Split-Path -Parent $projDir

Write-Host "[1/3] Syntax check (py_compile)..." -ForegroundColor Cyan
python -m py_compile `
    "$projDir\codex_limits_core.py" `
    "$projDir\window_tracker.py" `
    "$projDir\codex_limits.pyw" `
    "$projDir\tests\test_codex_limits.py" `
    "$repoRoot\codex-launcher\start_codex.pyw"
if ($LASTEXITCODE -ne 0) { throw "py_compile failed with exit code $LASTEXITCODE" }

Write-Host "[2/3] Isolated unit & negative tests..." -ForegroundColor Cyan
python -m unittest discover -s "$projDir\tests" -p "test_*.py" -v
if ($LASTEXITCODE -ne 0) { throw "unittest failed with exit code $LASTEXITCODE" }

Write-Host "[3/3] PySide6 offscreen UI smoke test..." -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = "offscreen"
python "$projDir\codex_limits.pyw" --smoke-test
if ($LASTEXITCODE -ne 0) { throw "UI smoke test failed with exit code $LASTEXITCODE" }

Write-Host "ALL CHECKS PASSED" -ForegroundColor Green
