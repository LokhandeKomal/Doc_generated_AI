$ErrorActionPreference = "Stop"

Write-Host "== Doc Agent: setup ==" -ForegroundColor Cyan

$root = Split-Path -Parent $MyInvocation.MyCommand.Path
Set-Location $root

if (-not (Test-Path ".\.venv")) {
  Write-Host "Creating venv..." -ForegroundColor Yellow
  python -m venv .venv
}

Write-Host "Activating venv..." -ForegroundColor Yellow
& ".\.venv\Scripts\Activate.ps1"

Write-Host "Installing dependencies..." -ForegroundColor Yellow
python -m pip install -r requirements.txt

if (-not (Test-Path ".\.env") -and (Test-Path ".\.env.example")) {
  Write-Host "Creating .env from .env.example..." -ForegroundColor Yellow
  Copy-Item ".\.env.example" ".\.env"
  Write-Host "Done. Now edit .env and set GEMINI_API_KEY." -ForegroundColor Yellow
}

Write-Host "Setup complete." -ForegroundColor Green

