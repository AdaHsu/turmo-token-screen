@echo off
rem Package client into single exe: dist\turmo-client.exe
cd /d %~dp0
uvx --with pillow --with pyserial pyinstaller --onefile --console --name turmo-client --icon client\turmo-client.ico --paths client client/client.py
echo.
echo Done: dist\turmo-client.exe
pause
