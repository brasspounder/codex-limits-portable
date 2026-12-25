# Setup Desktop shortcut for OpenAI.Codex (Full Exit on X)
param(
    [string]$DesktopDir = ""
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path
$launcherScript = Join-Path $scriptDir "start_codex.pyw"

if (-not (Test-Path -LiteralPath $launcherScript)) {
    throw "Launcher script not found: $launcherScript"
}

# Resolve pythonw.exe
$pythonw = $null
$cmd = Get-Command pythonw.exe -ErrorAction SilentlyContinue
$localAppData = [Environment]::GetEnvironmentVariable("LOCALAPPDATA")
if ($cmd) {
    $pythonw = $cmd.Source
} elseif ($localAppData) {
    $candidates = @(
        (Join-Path $localAppData "Python\pythoncore-*\pythonw.exe"),
        (Join-Path $localAppData "Programs\Python\Python*\pythonw.exe")
    )
    foreach ($pat in $candidates) {
        $hit = Get-ChildItem -Path $pat -ErrorAction SilentlyContinue | Sort-Object FullName -Descending | Select-Object -First 1
        if ($hit) { $pythonw = $hit.FullName; break }
    }
}
if (-not $pythonw) {
    throw "pythonw.exe not found."
}

# Cache OpenAI.Codex icon locally (32-bit RGBA PNG scaled 0.75x into codex-clean-s.ico)
$iconPath = $null
$localIcon = Join-Path $scriptDir "codex-clean-s.ico"
$exePath = $null
$pkgLoc = $null
try {
    $pkg = Get-AppxPackage OpenAI.Codex -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($pkg -and $pkg.InstallLocation) {
        $pkgLoc = $pkg.InstallLocation
        $candExe = Join-Path $pkgLoc "app\ChatGPT.exe"
        if (Test-Path $candExe) { $exePath = $candExe }
    }
} catch {
    Write-Warning "Failed to query OpenAI.Codex package: $_"
}

if ($pkgLoc) {
    try {
        Add-Type -AssemblyName System.Drawing
        $srcPng = Join-Path $pkgLoc "assets\Square44x44Logo.targetsize-256_altform-unplated.png"
        if (Test-Path $srcPng) {
            $srcBmp = [System.Drawing.Bitmap]::FromFile($srcPng)
            try {
                $scale = 0.75
                $pngEntries = @()
                foreach ($sz in @(256, 48, 32, 16)) {
                    $canvas = New-Object System.Drawing.Bitmap($sz, $sz, [System.Drawing.Imaging.PixelFormat]::Format32bppArgb)
                    $g = [System.Drawing.Graphics]::FromImage($canvas)
                    $ms = New-Object System.IO.MemoryStream
                    try {
                        $g.Clear([System.Drawing.Color]::Transparent)
                        $g.InterpolationMode = [System.Drawing.Drawing2D.InterpolationMode]::HighQualityBicubic
                        $g.SmoothingMode = [System.Drawing.Drawing2D.SmoothingMode]::HighQuality
                        $g.PixelOffsetMode = [System.Drawing.Drawing2D.PixelOffsetMode]::HighQuality
                        $drawSz = [int][Math]::Round($sz * $scale)
                        $pad = [int][Math]::Floor(($sz - $drawSz) / 2.0)
                        $g.DrawImage($srcBmp, $pad, $pad, $drawSz, $drawSz)
                        $canvas.Save($ms, [System.Drawing.Imaging.ImageFormat]::Png)
                        $pngEntries += @{ Size = $sz; Bytes = $ms.ToArray() }
                    } finally {
                        $ms.Dispose()
                        $g.Dispose()
                        $canvas.Dispose()
                    }
                }
                if ($pngEntries.Count -gt 0) {
                    $fs = New-Object System.IO.FileStream($localIcon, [System.IO.FileMode]::Create)
                    $bw = New-Object System.IO.BinaryWriter($fs)
                    try {
                        $bw.Write([uint16]0)
                        $bw.Write([uint16]1)
                        $bw.Write([uint16]$pngEntries.Count)
                        $offset = 6 + (16 * $pngEntries.Count)
                        foreach ($entry in $pngEntries) {
                            $dim = if ($entry.Size -ge 256) { [byte]0 } else { [byte]$entry.Size }
                            $bw.Write($dim)
                            $bw.Write($dim)
                            $bw.Write([byte]0)
                            $bw.Write([byte]0)
                            $bw.Write([uint16]1)
                            $bw.Write([uint16]32)
                            $bw.Write([uint32]$entry.Bytes.Length)
                            $bw.Write([uint32]$offset)
                            $offset += $entry.Bytes.Length
                        }
                        foreach ($entry in $pngEntries) {
                            $bw.Write($entry.Bytes)
                        }
                    } finally {
                        $bw.Dispose()
                        $fs.Dispose()
                    }
                }
            } finally {
                $srcBmp.Dispose()
            }
        }
    } catch {
        Write-Warning "Failed to generate cached icon: $_"
    }
}

if ((Test-Path -LiteralPath $localIcon) -and ((Get-Item -LiteralPath $localIcon).Length -gt 0)) {
    $iconPath = "$localIcon,0"
} elseif ($exePath) {
    $iconPath = "$exePath,0"
}

$desktopPath = if ($DesktopDir) { $DesktopDir } else { [Environment]::GetFolderPath("Desktop") }
if (-not $desktopPath -or -not (Test-Path -LiteralPath $desktopPath -PathType Container)) {
    throw "Target Desktop directory does not exist: '$desktopPath'"
}
$shortcutPath = Join-Path $desktopPath "Codex (Full Exit).lnk"

$WshShell = New-Object -ComObject WScript.Shell
try {
    $sc = $WshShell.CreateShortcut($shortcutPath)
    try {
        $sc.TargetPath = $pythonw
        $sc.Arguments = "`"$launcherScript`""
        $sc.WorkingDirectory = $scriptDir
        if ($iconPath) { $sc.IconLocation = $iconPath }
        $sc.Description = "OpenAI Codex (Full Exit on Window Close)"
        $sc.Save()
    } finally {
        [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($sc)
    }
} finally {
    [void][System.Runtime.InteropServices.Marshal]::ReleaseComObject($WshShell)
}
Write-Host "Desktop shortcut created: $shortcutPath" -ForegroundColor Green

if (-not $DesktopDir) {
    try {
        if (-not ([System.Management.Automation.PSTypeName]'Win32.ShellNotify').Type) {
            Add-Type -Namespace Win32 -Name ShellNotify -MemberDefinition '[System.Runtime.InteropServices.DllImport("shell32.dll")] public static extern void SHChangeNotify(int wEventId, int uFlags, System.IntPtr dwItem1, System.IntPtr dwItem2);'
        }
        [Win32.ShellNotify]::SHChangeNotify(0x08000000, 0x0000, [IntPtr]::Zero, [IntPtr]::Zero)
    } catch {
        Write-Warning "Failed to refresh Explorer icon cache: $_"
    }
}
