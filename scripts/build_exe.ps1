# Builds the launcher exe (the Japanese file name is assembled from character codes so this file stays ASCII).
# Usage (from the project folder):  powershell -ExecutionPolicy Bypass -File scripts\build_exe.ps1
#        ... -OutDir <folder>   puts the exe into another folder (used by scripts\build_dist.py)
# Uses the C# compiler that ships with Windows (.NET Framework). Nothing is installed.
# The exe in the project folder cannot be replaced while it is running: close the app first.
param([string]$OutDir = '')

. "$PSScriptRoot\env.ps1"
Set-Location $Proj
if (-not $OutDir) { $OutDir = $Proj }

$csc = "$env:WINDIR\Microsoft.NET\Framework64\v4.0.30319\csc.exe"
if (-not (Test-Path $csc)) { "csc.exe not found: $csc"; exit 1 }

if (-not (Test-Path (Join-Path $Proj 'launcher\app.ico'))) {
    & $env:MJ_VENV_PY scripts\make_icon.py
    if ($LASTEXITCODE -ne 0) { "icon failed"; exit 1 }
}

# "麻雀コーチ.exe"
$name = (-join ([char[]](0x9EBB, 0x96C0, 0x30B3, 0x30FC, 0x30C1))) + '.exe'
$out  = Join-Path $OutDir $name
$tmpOut = Join-Path $Proj '_cache\MahjongCoach.exe'

& $csc /nologo /target:winexe /platform:anycpu /optimize+ /codepage:65001 `
    "/win32icon:$(Join-Path $Proj 'launcher\app.ico')" `
    /r:System.Windows.Forms.dll /r:System.Management.dll /r:System.Drawing.dll `
    "/out:$tmpOut" (Join-Path $Proj 'launcher\MahjongCoach.cs')
if ($LASTEXITCODE -ne 0) { "build failed"; exit 1 }

try {
    Copy-Item $tmpOut $out -Force -ErrorAction Stop
} catch {
    "could not write $out (is the app running?): " + $_.Exception.Message
    exit 1
}
Remove-Item $tmpOut -Confirm:$false
"built: $out (" + (Get-Item $out).Length + " bytes)"
