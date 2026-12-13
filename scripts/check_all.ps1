# Runs every automatic check of mahjong-coach. Usage (from the project folder):
#   powershell -ExecutionPolicy Bypass -File scripts\check_all.ps1
# Keep this file ASCII-only.
. "$PSScriptRoot\env.ps1"
Set-Location $Proj
$failed = 0

"=== 1. unit tests (scoring, rare situations, progression, coach, facts, reference logs from Mortal's own engine) ==="
& $env:MJ_VENV_PY -m pytest tests -q -p no:cacheprovider
if ($LASTEXITCODE -ne 0) { $failed++ }

"=== 2. random-play fuzz: 30 games through the table engine ==="
& $env:MJ_VENV_PY scripts\fuzz_random.py 30 500
if ($LASTEXITCODE -ne 0) { $failed++ }

"=== 3. four Mortal bots: 4 full games with legal-move cross-checks ==="
& $env:MJ_VENV_PY scripts\m1_selfplay.py 4 4 5000
if ($LASTEXITCODE -ne 0) { $failed++ }

"=== 4. browser session (websession.py): one game without threads, child processes or fastapi ==="
& $env:MJ_VENV_PY scripts\websession_check.py pure
if ($LASTEXITCODE -ne 0) { $failed++ }

if ($failed -eq 0) { "ALL CHECKS PASSED" } else { "FAILED: $failed group(s)"; exit 1 }
