@echo off
rem Start the mahjong practice tool and open it in the browser.
rem Keep this file ASCII-only. Closing the "mahjong-coach server" window stops the tool.
setlocal
cd /d "%~dp0"
set "PYTHONUTF8=1"
set "TEMP=%~dp0_cache\tmp"
set "TMP=%TEMP%"
if not exist "%TEMP%" mkdir "%TEMP%"

rem Already running? Then just open the browser.
powershell -NoProfile -Command "try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8765/api/games | Out-Null; exit 0 } catch { exit 1 }"
if %errorlevel%==0 goto open

start "mahjong-coach server" /min "%~dp0.venv\Scripts\python.exe" -u -m mjcoach.server
powershell -NoProfile -Command "foreach ($i in 1..60) { try { Invoke-WebRequest -UseBasicParsing -TimeoutSec 2 http://127.0.0.1:8765/api/games | Out-Null; exit 0 } catch { Start-Sleep -Milliseconds 500 } }; exit 1"
if not %errorlevel%==0 (
  echo The server did not start. See the "mahjong-coach server" window for the error.
  pause
  goto end
)

:open
start "" "http://127.0.0.1:8765/"

:end
endlocal
