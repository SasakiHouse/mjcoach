# Environment for every mahjong-coach build/run command.
# Dot-source it:  . .\scripts\env.ps1
# Everything stays under the workspace folder (nothing is written to the user profile).
# Keep this file ASCII-only (Windows PowerShell 5.1 misreads non-ASCII text in a .ps1 without BOM).

$Proj       = Split-Path -Parent $PSScriptRoot
$ClaudeRoot = Split-Path -Parent (Split-Path -Parent $Proj)
$RustRoot   = Join-Path $ClaudeRoot 'tools\rust'
$Cache      = Join-Path $Proj '_cache'

foreach ($d in @($RustRoot, $Cache, (Join-Path $Cache 'tmp'), (Join-Path $Cache 'pip'), (Join-Path $Cache 'torch'))) {
    if (-not (Test-Path $d)) { New-Item -ItemType Directory -Force $d | Out-Null }
}

$env:MJ_PROJ       = $Proj
$env:MJ_VENV_PY    = Join-Path $Proj '.venv\Scripts\python.exe'
$env:MJ_MORTAL_DIR = Join-Path $Proj 'vendor\Mortal'

# Rust (toolchain and crate cache live in tools\rust)
$env:RUSTUP_HOME = Join-Path $RustRoot 'rustup'
$env:CARGO_HOME  = Join-Path $RustRoot 'cargo'

# Temp files and caches
$env:TEMP = Join-Path $Cache 'tmp'
$env:TMP  = $env:TEMP
$env:PIP_CACHE_DIR = Join-Path $Cache 'pip'
$env:TORCH_HOME    = Join-Path $Cache 'torch'
$env:PIP_DISABLE_PIP_VERSION_CHECK = '1'
$env:PYTHONUTF8 = '1'
# Show UTF-8 output of python correctly in this console
[Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false)
$OutputEncoding = [Console]::OutputEncoding

# pyo3 builds libriichi against this interpreter
$env:PYO3_PYTHON = $env:MJ_VENV_PY

$env:PATH = (Join-Path $env:CARGO_HOME 'bin') + ';' + (Join-Path $Proj '.venv\Scripts') + ';' + $env:PATH
