@echo off
rem Config migration (Windows): regenerate .turmo-report.ini from
rem the current template, carrying old values over; old file renamed
rem as backup. --check previews without touching files.
cd /d %~dp0
uv run python migrate.py %*
pause
