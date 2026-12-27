$ErrorActionPreference = "Stop"
Set-Location $PSScriptRoot
python -m PyInstaller --noconfirm --clean --windowed --onefile --name Refrain `
  --exclude-module PySide6.QtWebEngineCore `
  --exclude-module PySide6.QtWebEngineWidgets `
  --exclude-module tkinter `
  run_app.py
if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
Write-Output "Built dist\Refrain.exe"
