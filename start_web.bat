@echo off
cd /d "%~dp0"
"%USERPROFILE%\.local\bin\uv.exe" run irrisat_web.py
pause
