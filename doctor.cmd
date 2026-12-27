@echo off
rem TURMO connection doctor (Windows): checks ini, TCP, HTTP,
rem hello delivery and hook registrations. Changes nothing.
cd /d %~dp0
uv run python doctor.py %*
pause
