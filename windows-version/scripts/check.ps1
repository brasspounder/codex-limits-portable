# Verification script for windows-version portable package
param(
    [switch]$RequireExe
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$projDir = Split-Path -Parent $scriptDir
$exePath = Join-Path $projDir "dist\CodexLimits-Portable\CodexFullExit.exe"
$portableDir = Join-Path $projDir "dist\CodexLimits-Portable"

Write-Host "[1/4] Syntax check (py_compile)..." -ForegroundColor Cyan
python -m py_compile "$projDir\app_entry.py" "$projDir\tests\test_portable.py"
if ($LASTEXITCODE -ne 0) { throw "py_compile failed with exit code $LASTEXITCODE" }

Write-Host "[2/4] Isolated unit & negative tests..." -ForegroundColor Cyan
python -m unittest discover -s "$projDir\tests" -p "test_*.py" -v
if ($LASTEXITCODE -ne 0) { throw "unittest failed with exit code $LASTEXITCODE" }

Write-Host "[3/4] Offscreen smoke test via source entrypoint..." -ForegroundColor Cyan
$env:QT_QPA_PLATFORM = "offscreen"
$srcSmoke = & python "$projDir\app_entry.py" --overlay --smoke-test
if ($LASTEXITCODE -ne 0 -or ($srcSmoke -notmatch "SMOKE_OK")) {
    throw "Source overlay smoke test failed (exit=$LASTEXITCODE, out=$srcSmoke)"
}
Write-Host "Source smoke: $srcSmoke" -ForegroundColor Green

Write-Host "[4/4] Built portable executable verification..." -ForegroundColor Cyan
if (-not (Test-Path -LiteralPath $exePath)) {
    if ($RequireExe) {
        throw "Required built executable missing: $exePath"
    }
    Write-Host "SKIP: $exePath not built yet (run build_portable.ps1 first)." -ForegroundColor Yellow
    exit 0
}

# Verify clean empty data\ folder (no leaked dev tokens/logs)
$dataDir = Join-Path $portableDir "data"
if (-not (Test-Path -LiteralPath $dataDir -PathType Container)) {
    throw "Portable data\\ directory missing: $dataDir"
}
$dataItems = @(Get-ChildItem -LiteralPath $dataDir -Force)
if ($dataItems.Count -ne 0) {
    throw "Portable data\\ directory must be empty in clean build, found $($dataItems.Count) items"
}

# Helper to run a Windows GUI-subsystem exe synchronously with concurrent stream capture & bounded timeout
function Invoke-GuiExe {
    param(
        [string]$FilePath,
        [string[]]$Arguments = @(),
        [int]$TimeoutSec = 30
    )
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $FilePath
    $psi.UseShellExecute = $false
    $psi.CreateNoWindow = $true
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    if ($Arguments.Count -gt 0) {
        $quoted = foreach ($a in $Arguments) {
            if ($a -match '[\s"]') {
                '"' + ($a -replace '(\\*)"', '$1$1\"' -replace '(\\+)$', '$1$1') + '"'
            } else {
                $a
            }
        }
        $psi.Arguments = $quoted -join ' '
    }
    $proc = [System.Diagnostics.Process]::Start($psi)
    if ($null -eq $proc) {
        throw "Failed to start process: $FilePath"
    }
    try {
        # Drain stdout and stderr concurrently to avoid pipe deadlocks
        $outTask = $proc.StandardOutput.ReadToEndAsync()
        $errTask = $proc.StandardError.ReadToEndAsync()
        $timeoutMs = [Math]::Max(1, $TimeoutSec) * 1000
        if (-not $proc.WaitForExit($timeoutMs)) {
            try { $proc.Kill() } catch {}
            [void]$proc.WaitForExit(3000)
            throw "TIMEOUT after ${TimeoutSec}s waiting for: $FilePath $($psi.Arguments)"
        }
        # Ensure async readers flush completely after exit
        [System.Threading.Tasks.Task[]]$readTasks = @($outTask, $errTask)
        [void][System.Threading.Tasks.Task]::WaitAll($readTasks, 3000)
        return [pscustomobject]@{
            ExitCode = $proc.ExitCode
            StdOut   = if ($outTask.IsCompleted) { $outTask.Result.Trim() } else { "" }
            StdErr   = if ($errTask.IsCompleted) { $errTask.Result.Trim() } else { "" }
        }
    } finally {
        $proc.Dispose()
    }
}

# Verify --print-paths in portable mode using redirected stdout
$pathsRes = Invoke-GuiExe -FilePath $exePath -Arguments @("--print-paths")
if ($pathsRes.ExitCode -ne 0) { throw "Exe --print-paths failed (exit=$($pathsRes.ExitCode), err=$($pathsRes.StdErr))" }
$paths = $pathsRes.StdOut | ConvertFrom-Json
if (-not $paths.frozen) { throw "Expected frozen=true from built exe" }
if (-not $paths.is_portable) { throw "Expected is_portable=true from built exe with data\\" }
if ($paths.data_dir -ne $dataDir) { throw "Unexpected data_dir: $($paths.data_dir)" }
if ($paths.limits_log -ne (Join-Path $dataDir "limits.log")) { throw "Unexpected limits_log: $($paths.limits_log)" }

# Verify frozen PySide6 overlay smoke test
$env:QT_QPA_PLATFORM = "offscreen"
$smokeRes = Invoke-GuiExe -FilePath $exePath -Arguments @("--smoke-test")
if ($smokeRes.ExitCode -ne 0 -or ($smokeRes.StdOut -notmatch "SMOKE_OK")) {
    throw "Built exe --smoke-test failed (exit=$($smokeRes.ExitCode), out=$($smokeRes.StdOut), err=$($smokeRes.StdErr))"
}
Write-Host "Exe smoke: $($smokeRes.StdOut)" -ForegroundColor Green

# Verify --create-shortcut in an isolated temp directory (never pollutes user's real Desktop)
$tmpRoot = Join-Path ([System.IO.Path]::GetTempPath()) ("codex-portable-test-" + [Guid]::NewGuid().ToString("N"))
$tmpDesktop = Join-Path $tmpRoot "Desktop"
try {
    New-Item -ItemType Directory -Path $tmpDesktop -Force | Out-Null
    $scRes = Invoke-GuiExe -FilePath $exePath -Arguments @("--create-shortcut", "--desktop-dir", $tmpDesktop)
    if ($scRes.ExitCode -ne 0 -or ($scRes.StdOut -notmatch "SHORTCUT_OK")) {
        throw "Exe --create-shortcut failed (exit=$($scRes.ExitCode), out=$($scRes.StdOut), err=$($scRes.StdErr))"
    }
    $lnkPath = Join-Path $tmpDesktop "Codex (Full Exit).lnk"
    if (-not (Test-Path -LiteralPath $lnkPath)) {
        throw "Shortcut file was not created: $lnkPath"
    }
    # Verify negative case: missing desktop directory returns non-zero
    $scFailRes = Invoke-GuiExe -FilePath $exePath -Arguments @("--create-shortcut", "--desktop-dir", (Join-Path $tmpRoot "MissingDesktop"))
    if ($scFailRes.ExitCode -eq 0) {
        throw "Expected non-zero exit when --desktop-dir does not exist"
    }
} finally {
    $stateFile = Join-Path $dataDir "shortcut_state.json"
    if (Test-Path -LiteralPath $stateFile) { Remove-Item -LiteralPath $stateFile -Force }
    if (Test-Path -LiteralPath $tmpRoot) { Remove-Item -LiteralPath $tmpRoot -Recurse -Force }
}

# Re-verify data\ is still spotless after tests
$dataItemsAfter = @(Get-ChildItem -LiteralPath $dataDir -Force)
if ($dataItemsAfter.Count -ne 0) {
    throw "Portable data\\ directory not clean after verification, found $($dataItemsAfter.Count) items"
}

Write-Host "ALL PORTABLE CHECKS PASSED" -ForegroundColor Green
