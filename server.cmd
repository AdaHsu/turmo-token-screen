@echo off
rem Run collector on Windows
cd /d %~dp0collector
if "%RELAY_TOKEN%"=="" set /p RELAY_TOKEN=<"%USERPROFILE%\.turmo-token"
uv run uvicorn app:app --host 0.0.0.0 --port 8765
pause
