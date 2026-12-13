# Start a TEST server for the check scripts (ui_check.py, ui_auto_check.py, ws_autoplay.py, ui_hand_check.py, shot_view.py).
#
# It keeps its settings and game records in _cache\test-data, so the checks never rewrite the user's
# config\settings.json and never add test games to logs\games. The check scripts refuse to run against
# a server that is not started this way (scripts\_guard.py).
#
#   powershell -ExecutionPolicy Bypass -File scripts\test_server.ps1            # port 8771, runs until Ctrl+C
#   powershell -ExecutionPolicy Bypass -File scripts\test_server.ps1 -Fresh     # empty the test data first
# In the window that runs the checks:  $env:MJCOACH_PORT = '8771'
#
# Keep this file ASCII only (Windows PowerShell 5.1 misreads UTF-8 without BOM).
param([int]$Port = 8771, [switch]$Fresh)

. "$PSScriptRoot\env.ps1"
$data = Join-Path $Proj '_cache\test-data'
if ($Fresh -and (Test-Path -LiteralPath $data)) { Remove-Item -LiteralPath $data -Recurse -Force }
$games = Join-Path $data 'games'
New-Item -ItemType Directory -Force $games | Out-Null
# shot_view.py and ui_hand_check.py open the reviewed sample game, so give the test server a copy of it
$src = Join-Path $Proj 'logs\games'
if (Test-Path -LiteralPath $src) {
    Get-ChildItem -LiteralPath $src -Filter 'review-report-0.*' | Copy-Item -Destination $games -Force
}
$env:MJCOACH_PORT = "$Port"
$env:MJCOACH_DATA = $data
Set-Location -LiteralPath $Proj
Write-Host "test server: http://127.0.0.1:$Port  (data: $data)"
& $env:MJ_VENV_PY -X utf8 -u -m mjcoach.server
