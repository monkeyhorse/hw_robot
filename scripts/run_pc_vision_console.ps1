$ErrorActionPreference='Stop'
$projectRoot=Split-Path $PSScriptRoot -Parent
Set-Location -LiteralPath $projectRoot
& "$projectRoot/.venv-yolo/Scripts/python.exe" "$projectRoot/scripts/serve_pc_vision.py"
