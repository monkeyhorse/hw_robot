@echo off
setlocal
cd /d "%~dp0"
python scripts/run_all_checks.py
pause
endlocal
