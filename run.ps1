$ErrorActionPreference = "Stop"

Write-Host "== Doc Agent: run ==" -ForegroundColor Cyan

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not (Test-Path ".\.venv")) {
  throw "Missing .venv. Run .\setup.ps1 first."
}

& ".\.venv\Scripts\Activate.ps1"

Write-Host "Starting backend (Ctrl+C to stop)..." -ForegroundColor Yellow
python ".\backend\app.py"

