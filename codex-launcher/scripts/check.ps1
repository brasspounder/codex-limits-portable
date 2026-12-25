$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $PSScriptRoot
$pyLauncher = Join-Path $scriptDir "start_codex.pyw"
$pyTest = Join-Path $scriptDir "tests\test_start_codex.py"
$psShortcuts = Join-Path $scriptDir "setup_shortcuts.ps1"

Write-Host "[1/3] Python syntax check..." -ForegroundColor Cyan
python -m py_compile $pyLauncher $pyTest
if ($LASTEXITCODE -ne 0) { throw "py_compile failed (exit=$LASTEXITCODE)" }

Write-Host "[2/3] PowerShell AST syntax check..." -ForegroundColor Cyan
foreach ($f in @($psShortcuts, (Join-Path $PSScriptRoot "check.ps1"))) {
    $tokens = $null
    $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseFile($f, [ref]$tokens, [ref]$errors)
    if ($errors -and $errors.Count -gt 0) {
        $msg = ($errors | ForEach-Object { "$($_.Extent.StartLineNumber): $($_.Message)" }) -join "; "
        throw "PowerShell parse error in ${f}: $msg"
    }
}

Write-Host "[3/3] Isolated unit & negative tests..." -ForegroundColor Cyan
python -m unittest discover -s (Join-Path $scriptDir "tests") -p "test_*.py" -v
if ($LASTEXITCODE -ne 0) { throw "unittest failed (exit=$LASTEXITCODE)" }

Write-Host "ALL_CODEX_LAUNCHER_CHECKS_PASSED" -ForegroundColor Green
