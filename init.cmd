@echo off
rem Init hooks reporting (Windows): register hooks, copy report.py to
rem %USERPROFILE%\.turmo\, create .turmo-report.ini from template if
rem missing. Safe to rerun; also how hooks/report.py gets updated.
cd /d %~dp0
uv run python hooks\init_hooks.py
pause
