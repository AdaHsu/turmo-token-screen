@echo off
rem Update collector (Windows): unzip new package over this folder, then
rem run update.cmd. Collector only: sync packages, then restart
rem server.cmd yourself (it runs in its own window).
rem Hooks reporting is separate: rerun init.cmd to update report.py.
cd /d %~dp0
uv sync
if errorlevel 1 goto :fail
echo Packages synced. Now restart the collector: close the server.cmd
echo window and run server.cmd again, then check:
echo   curl http://127.0.0.1:8765/health
pause
exit /b 0
:fail
echo uv sync failed.
pause
exit /b 1
