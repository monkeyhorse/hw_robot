@echo off
setlocal
cd /d "%~dp0"
python scripts/run_demo.py --scenario anomaly_review --open
endlocal
