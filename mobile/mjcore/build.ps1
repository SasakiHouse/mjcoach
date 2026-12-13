# Build mjcore.wasm (wasm32-unknown-unknown, release) and copy it to mobile\web\mjcore.wasm.
# Usage (from anywhere):
#   powershell -ExecutionPolicy Bypass -File mobile\mjcore\build.ps1          # build only
#   powershell -ExecutionPolicy Bypass -File mobile\mjcore\build.ps1 -Test    # native unit tests first (copied libriichi tests)
#   add -Online if a crate is missing from the local cargo cache (tools\rust\cargo)
# Output folder for cargo: _cache\mjcore-target. Keep this file ASCII-only.
param([switch]$Test, [switch]$Online)
$ErrorActionPreference = 'Stop'
$Mobile = Split-Path -Parent $PSScriptRoot
$Proj = Split-Path -Parent $Mobile
. (Join-Path $Proj 'scripts\env.ps1')
$env:CARGO_TARGET_DIR = Join-Path $Proj '_cache\mjcore-target'
# Keep local folder names out of the binary: panic messages embed the source paths of dependencies
# (the crate cache folder and this project folder). 0x1f is cargo's separator for CARGO_ENCODED_RUSTFLAGS.
$env:CARGO_ENCODED_RUSTFLAGS = ("--remap-path-prefix=$env:CARGO_HOME=/cargo", "--remap-path-prefix=$Proj=/mjcoach") -join [string][char]0x1f
$net = @('--offline')
if ($Online) { $net = @() }
Push-Location $PSScriptRoot
try {
    if ($Test) {
        cargo test @net --lib --release
        if ($LASTEXITCODE -ne 0) { throw 'cargo test failed' }
    }
    $sw = [Diagnostics.Stopwatch]::StartNew()
    cargo build @net --lib --release --target wasm32-unknown-unknown
    if ($LASTEXITCODE -ne 0) { throw 'cargo build failed' }
    $src = Join-Path $env:CARGO_TARGET_DIR 'wasm32-unknown-unknown\release\mjcore.wasm'
    $dst = Join-Path $Mobile 'web\mjcore.wasm'
    Copy-Item $src $dst -Force
    $kb = [math]::Round((Get-Item $dst).Length / 1024)
    Write-Host ("mjcore.wasm: {0} KB, build {1:N1} s -> {2}" -f $kb, $sw.Elapsed.TotalSeconds, $dst)
} finally {
    Pop-Location
}
