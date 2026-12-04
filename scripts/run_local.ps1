<#
.SYNOPSIS
    Run the supervisor and the sample agents locally, each in its own process.

.DESCRIPTION
    Creates the virtual environment if needed, installs dependencies, then
    starts the supervisor on :8080 and every sample agent on its own port.
    The agents register themselves with the supervisor; nothing is wired up by
    hand, exactly as in a real deployment.

    Ctrl+C stops the supervisor, and the agents are stopped with it.

.EXAMPLE
    .\scripts\run_local.ps1
    .\scripts\run_local.ps1 -SupervisorOnly
    .\scripts\run_local.ps1 -Agents time_agent
#>
[CmdletBinding()]
param(
    [int]$Port = 8080,
    [int]$FirstAgentPort = 8081,
    [string[]]$Agents = @(),
    [switch]$SupervisorOnly,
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
    # The supervisor's list is a superset of the agents', so this one install
    # serves every process started below.
    & $python -m pip install -r (Join-Path $repoRoot 'requirements.txt') --quiet
    if ($LASTEXITCODE -ne 0) { throw 'Dependency installation failed.' }
}

$envFile = Join-Path $repoRoot '.env'
if (-not (Test-Path $envFile)) {
    Write-Host 'No .env found. Copy env.example to .env and set OPENAI_API_KEY.' -ForegroundColor Yellow
    if (-not $env:OPENAI_API_KEY) {
        throw 'OPENAI_API_KEY is not set and no .env file exists.'
    }
}

# --- Which agents to start ----------------------------------------------
if (-not $Agents) {
    $Agents = Get-ChildItem -Path (Join-Path $repoRoot 'agents') -Directory |
        Where-Object { $_.Name -ne '_template' -and (Test-Path (Join-Path $_.FullName 'agent.py')) } |
        ForEach-Object { $_.Name } |
        Sort-Object
}

$started = @()

try {
    if (-not $SupervisorOnly) {
        $agentPort = $FirstAgentPort
        foreach ($agent in $Agents) {
            Write-Host "==> Starting $agent on http://localhost:$agentPort" -ForegroundColor Cyan

            # Start-Process has no -Environment on Windows PowerShell 5.1, and
            # a child inherits this process's variables, so set them here and
            # put them back afterwards. Each agent differs only in these three.
            $env:AGENT_MODULE = "agents.$agent.agent"
            $env:PORT = "$agentPort"
            $env:AGENT_PUBLIC_URL = "http://127.0.0.1:$agentPort"
            $env:SUPERVISOR_URL = "http://127.0.0.1:$Port"

            $proc = Start-Process -FilePath $python `
                -ArgumentList '-m', 'agentkit' `
                -WorkingDirectory $repoRoot `
                -PassThru
            $started += $proc
            $agentPort++
        }

        # The supervisor must not inherit the last agent's settings.
        Remove-Item Env:AGENT_MODULE, Env:AGENT_PUBLIC_URL, Env:SUPERVISOR_URL `
            -ErrorAction SilentlyContinue

        if ($started) {
            Write-Host ''
            Write-Host 'Agents will announce themselves once the supervisor is up.' -ForegroundColor DarkGray
        }
    }

    $env:PORT = "$Port"
    if ($Reload) { $env:DEV_RELOAD = '1' }

    Write-Host ''
    Write-Host "==> Supervisor on http://localhost:$Port" -ForegroundColor Green
    Write-Host ''

    Push-Location $repoRoot
    try {
        & $python -m app.main
    }
    finally {
        Pop-Location
    }
}
finally {
    foreach ($proc in $started) {
        if ($proc -and -not $proc.HasExited) {
            Write-Host "==> Stopping agent process $($proc.Id)" -ForegroundColor DarkGray
            Stop-Process -Id $proc.Id -Force -ErrorAction SilentlyContinue
        }
    }
}
