<#
.SYNOPSIS
    Create a virtual environment, install dependencies and run the chat app
    locally at http://localhost:8080

.EXAMPLE
    .\scripts\run_local.ps1
    .\scripts\run_local.ps1 -Reload
#>
[CmdletBinding()]
param(
    [int]$Port = 8080,
    [switch]$Reload,
    [switch]$SkipInstall
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$venv = Join-Path $repoRoot '.venv'
$python = Join-Path $venv 'Scripts\python.exe'

if (-not (Test-Path $python)) {
    Write-Host '==> Creating virtual environment (.venv)' -ForegroundColor Cyan
    python -m venv $venv
    if ($LASTEXITCODE -ne 0) { throw 'Failed to create the virtual environment.' }
}

if (-not $SkipInstall) {
    Write-Host '==> Installing dependencies' -ForegroundColor Cyan
    & $python -m pip install --upgrade pip --quiet
    & $python -m pip install -r (Join-Path $repoRoot 'requirements.txt') --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}

$envFile = Join-Path $repoRoot '.env'
if (-not (Test-Path $envFile)) {
    Write-Host "No .env found. Copy env.example to .env and set OPENAI_API_KEY." -ForegroundColor Yellow
    if (-not $env:OPENAI_API_KEY) {
        throw 'OPENAI_API_KEY is not set and no .env file exists.'
    }
}

$env:PORT = "$Port"
if ($Reload) { $env:DEV_RELOAD = '1' }

Write-Host "==> Starting on http://localhost:$Port" -ForegroundColor Green
Push-Location $repoRoot
try {
    & $python -m app.main
}
finally {
    Pop-Location
}
