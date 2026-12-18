# Checks the distribution package the way another PC would use it. Keep this file ASCII-only.
#   1. unzip dist\<app>.zip into a separate folder (path with a space, away from .venv)
#   2. start the launcher exe with a bare environment (no Python, venv or Rust on PATH) on its own port
#   3. play one full game through it (scripts\ws_autoplay.py plays the part of the screen)
#   4. list every DLL the bundled Python loaded: all must come from the package or from Windows,
#      and the Visual C++ runtime must be the bundled copy
#   5. close the window and confirm every process the package started is gone
# Usage:  powershell -ExecutionPolicy Bypass -File scripts\dist_check.ps1 [-Port 8791] [-Headless] [-KeepFolder]
#   -Headless   no window appears (use while someone is playing on this PC)
#   -KeepFolder leave the unzipped test folder in _cache\dist-test
# This PC still has the Visual C++ runtime and Edge installed, so a PC that lacks them is not fully simulated;
# step 4 is the evidence that the package does not lean on this PC's installs.
param([int]$Port = 8791, [switch]$Headless, [switch]$KeepFolder)

. "$PSScriptRoot\env.ps1"
Set-Location $Proj
$ErrorActionPreference = 'Stop'

$app   = -join ([char[]](0x9EBB, 0x96C0, 0x30B3, 0x30FC, 0x30C1))      # the app's Japanese name
$zip   = Join-Path $Proj "dist\$app.zip"
$base  = Join-Path $Proj '_cache\dist-test'
$root  = Join-Path $base "other pc\$app"
$devPy = $env:MJ_VENV_PY
$fail  = New-Object System.Collections.Generic.List[string]
function Note($ok, $text) { if ($ok) { "  ok    $text" } else { "  FAIL  $text"; $script:fail.Add($text) } }

function Get-PackageProcs {
    Get-CimInstance Win32_Process | Where-Object {
        ($_.ExecutablePath -and $_.ExecutablePath.StartsWith($root, [StringComparison]::OrdinalIgnoreCase)) -or
        ($_.Name -eq 'msedge.exe' -and $_.CommandLine -and $_.CommandLine.IndexOf($root, [StringComparison]::OrdinalIgnoreCase) -ge 0)
    }
}

if (-not (Test-Path -LiteralPath $zip)) { "zip not found: $zip  (run scripts\build_dist.py first)"; exit 1 }
if (Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction SilentlyContinue) { "port $Port is in use; pass another -Port"; exit 1 }

"1. unzip"
if (Test-Path -LiteralPath $base) {
    if (Get-PackageProcs) { "a previous test is still running from $root"; exit 1 }
    Remove-Item -LiteralPath $base -Recurse -Force -Confirm:$false
}
New-Item -ItemType Directory -Force (Split-Path $root) | Out-Null
Add-Type -AssemblyName System.IO.Compression.FileSystem
$sw = [Diagnostics.Stopwatch]::StartNew()
[System.IO.Compression.ZipFile]::ExtractToDirectory($zip, (Split-Path $root))
$exe = Join-Path $root "$app.exe"
Note (Test-Path -LiteralPath $exe) ("unzipped in {0:N0} s, exe present" -f $sw.Elapsed.TotalSeconds)
Note (-not (Test-Path -LiteralPath (Join-Path $root 'logs'))) 'no logs folder shipped'
Note (-not (Test-Path -LiteralPath (Join-Path $root 'config\settings.json'))) 'no personal settings shipped'

"2. start the exe with a bare environment (port $Port)"
$saved = @{}
foreach ($v in Get-ChildItem Env:) {
    if ($v.Name -match '^(PYTHON|VIRTUAL_ENV|MJ_|CARGO|RUSTUP|PYO3|PIP_|TORCH)') { $saved[$v.Name] = $v.Value; Remove-Item "Env:$($v.Name)" }
}
$savedPath = $env:PATH
$env:PATH = "$env:WINDIR\System32;$env:WINDIR;$env:WINDIR\System32\Wbem"
$env:MJCOACH_PORT = "$Port"
# the server under test is the unzipped copy (its own settings and records), so ws_autoplay may play against it
$env:MJCOACH_ALLOW_USER_DATA = '1'
Remove-Item Env:MJCOACH_DATA -ErrorAction SilentlyContinue
if ($Headless) { $env:MJCOACH_EDGE_ARGS = '--headless=new' }

$launcher = $null
$game = $null
try {
    $sw.Restart()
    $launcher = Start-Process -FilePath $exe -PassThru
    $up = $false
    while ($sw.Elapsed.TotalSeconds -lt 180) {
        try { $st = (Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 "http://127.0.0.1:$Port/api/status").Content; $up = $true; break } catch { Start-Sleep -Milliseconds 300 }
        if ($launcher.HasExited) { break }
    }
    Note $up ("server answered after {0:N1} s: {1}" -f $sw.Elapsed.TotalSeconds, $st)
    if (-not $up) { throw 'server did not start' }
    Start-Sleep -Seconds 6
    $edge = @(Get-PackageProcs | Where-Object { $_.Name -eq 'msedge.exe' })
    Note ($edge.Count -gt 0) "window opened (Edge processes using the package's own profile: $($edge.Count))"
    Note (-not $launcher.HasExited) 'launcher is waiting for the window to close'

    "3. play one full game through the packaged server"
    $out = Join-Path $base 'autoplay.out.txt'
    $err = Join-Path $base 'autoplay.err.txt'
    $sw.Restart()
    $game = Start-Process -FilePath $devPy -ArgumentList '-X', 'utf8', 'scripts\ws_autoplay.py', '7', '0.3' -WorkingDirectory $Proj `
        -RedirectStandardOutput $out -RedirectStandardError $err -WindowStyle Hidden -PassThru
    $null = $game.Handle   # without this, PowerShell cannot read the exit code later

    "4. what the bundled Python loaded (checked while the game runs)"
    # the four Miai seats run inside the server process (libmikiri_c.dll through ctypes), so look once it has loaded Mikiri
    $procs = @()
    foreach ($i in 1..120) {
        $procs = @(Get-PackageProcs | Where-Object { $_.Name -like 'python*' })
        if ($procs.Count -ge 1 -or $game.HasExited) { break }
        Start-Sleep -Milliseconds 500
    }
    Start-Sleep -Seconds 5
    $procs = @(Get-PackageProcs | Where-Object { $_.Name -like 'python*' })
    Note ($procs.Count -ge 1) "bundled Python processes: $($procs.Count) (the server; Miai runs inside it)"
    $outside = @{}
    $vc = @{}
    $mem = 0
    $withMikiri = 0
    foreach ($p in $procs) {
        $gp = Get-Process -Id $p.ProcessId -ErrorAction SilentlyContinue
        if (-not $gp) { continue }
        $mem += $gp.WorkingSet64
        if (@($gp.Modules | Where-Object { $_.ModuleName -eq 'libmikiri_c.dll' }).Count -gt 0) { $withMikiri++ }
        foreach ($m in $gp.Modules) {
            $f = $m.FileName
            if ($m.ModuleName -match '^(msvcp140|vcruntime140|concrt140|vcomp140)') { $vc[$f] = $m.FileVersionInfo.FileVersion }
            # Windows itself, and the virus scanner that Windows puts into every process (Defender lives in ProgramData)
            $isWindows = $f.StartsWith($env:WINDIR, [StringComparison]::OrdinalIgnoreCase) -or
                         $f.StartsWith("$env:ProgramData\Microsoft\Windows Defender\", [StringComparison]::OrdinalIgnoreCase)
            if (-not $f.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) -and -not $isWindows) { $outside[$f] = 1 }
        }
    }
    Note ($withMikiri -ge 1) "processes with Mikiri (Miai) loaded at the time of the check: $withMikiri"
    Note ($outside.Count -eq 0) "DLLs loaded from outside the package and Windows: $($outside.Count)"
    $outside.Keys | Sort-Object | Select-Object -First 10 | ForEach-Object { "          $_" }
    $vcSys = @($vc.Keys | Where-Object { -not $_.StartsWith($root, [StringComparison]::OrdinalIgnoreCase) })
    Note ($vc.Count -gt 0 -and $vcSys.Count -eq 0) "Visual C++ runtime comes from the package ($($vc.Count) files, none from System32)"
    $vc.Keys | Sort-Object | ForEach-Object { "          " + $_.Substring($root.Length) + "  " + $vc[$_] }
    $vcSys | ForEach-Object { "          from this PC: $_" }
    "  info  memory in use by the package's Python processes: {0:N1} GB" -f ($mem / 1GB)

    if (-not $game.WaitForExit(900000)) { $game.Kill(); throw 'the game did not finish in 15 minutes' }
    $text = Get-Content -LiteralPath $out -Encoding UTF8 -Raw
    $etext = Get-Content -LiteralPath $err -Encoding UTF8 -Raw
    Note ($game.ExitCode -eq 0) ("game finished in {0:N0} s (exit code {1})" -f $sw.Elapsed.TotalSeconds, $game.ExitCode)
    if ($text)  { ($text.TrimEnd() -split "`n" | Select-Object -Last 12) | ForEach-Object { "          $_" } }
    if ($game.ExitCode -ne 0 -and $etext) { ($etext.TrimEnd() -split "`n" | Select-Object -Last 15) | ForEach-Object { "          $_" } }
    $rec = @(Get-ChildItem -LiteralPath (Join-Path $root 'logs\games') -Filter *.mjson -ErrorAction SilentlyContinue)
    Note ($rec.Count -ge 1) "game record saved inside the package folder: $($rec.Count)"
    $slog = Join-Path $root 'logs\server.log'
    $trace = if (Test-Path -LiteralPath $slog) { @(Select-String -LiteralPath $slog -Pattern 'Traceback' -Encoding UTF8).Count } else { -1 }
    Note ($trace -eq 0) "server.log has no errors (tracebacks: $trace)"

    "5. close the window"
    $edge = @(Get-PackageProcs | Where-Object { $_.Name -eq 'msedge.exe' })
    $closed = $false
    if (-not $Headless) {
        foreach ($e in $edge) {
            $gp = Get-Process -Id $e.ProcessId -ErrorAction SilentlyContinue
            try { if ($gp -and $gp.MainWindowHandle -ne 0) { [void]$gp.CloseMainWindow(); $closed = $true } } catch { }
        }
    }
    if (-not $closed) { foreach ($e in $edge) { Stop-Process -Id $e.ProcessId -Force -ErrorAction SilentlyContinue } }
    $sw.Restart()
    $gone = $launcher.WaitForExit(30000)
    Note $gone ("launcher exited {0:N1} s after the window closed" -f $sw.Elapsed.TotalSeconds)
    Start-Sleep -Seconds 5
    $left = @(Get-PackageProcs)
    Note ($left.Count -eq 0) "processes left behind: $($left.Count)"
    $left | ForEach-Object { "          $($_.Name) $($_.ProcessId)" }
}
catch {
    Note $false ("stopped: " + $_.Exception.Message)
}
finally {
    # stop only what this check started (everything that runs from the test folder)
    if ($game -and -not $game.HasExited) { $game.Kill() }
    foreach ($p in @(Get-PackageProcs)) { Stop-Process -Id $p.ProcessId -Force -ErrorAction SilentlyContinue }
    if ($launcher -and -not $launcher.HasExited) { Stop-Process -Id $launcher.Id -Force -ErrorAction SilentlyContinue }
    $env:PATH = $savedPath
    foreach ($k in $saved.Keys) { Set-Item "Env:$k" $saved[$k] }
    Remove-Item Env:MJCOACH_PORT, Env:MJCOACH_EDGE_ARGS, Env:MJCOACH_ALLOW_USER_DATA -ErrorAction SilentlyContinue
}

if (-not $KeepFolder) {
    Start-Sleep -Seconds 2
    try { Remove-Item -LiteralPath $base -Recurse -Force -Confirm:$false } catch { "  (could not remove $base yet: " + $_.Exception.Message + ")" }
}
""
if ($fail.Count -eq 0) { "DIST CHECK PASSED"; exit 0 }
"DIST CHECK FAILED ($($fail.Count))"
$fail | ForEach-Object { "  - $_" }
exit 1
