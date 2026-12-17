<#
.SYNOPSIS
    Scaffold a new agent from the template. Step 1 of onboarding.

.DESCRIPTION
    Copies agents/_template to agents/<name>_agent and fills in the names.
    The result is a working agent you can run immediately; edit its tools,
    description and instruction to make it yours.

    Nothing about the supervisor changes. It discovers the agent at runtime
    from its A2A card, so onboarding never means editing the supervisor.

.EXAMPLE
    .\scripts\new_agent.ps1 -Name invoice
    .\scripts\new_agent.ps1 -Name "customer lookup" -Force
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)]
    [string]$Name,

    [switch]$Force
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$template = Join-Path $repoRoot 'agents\_template'

# Normalise whatever was typed into a Python identifier: "Customer Lookup"
# and "customer-lookup" both become customer_lookup.
$slug = ($Name.Trim().ToLowerInvariant() -replace '[^a-z0-9]+', '_').Trim('_')
if (-not $slug) { throw "Could not derive a name from '$Name'." }
if ($slug -match '^[0-9]') { throw "An agent name cannot start with a digit: '$slug'." }
if ($slug -notmatch '_agent$') { $slug = "${slug}_agent" }

$target = Join-Path $repoRoot "agents\$slug"

if (Test-Path $target) {
    if (-not $Force) {
        throw "agents\$slug already exists. Pass -Force to overwrite it."
    }
    Write-Host "==> Overwriting existing agents\$slug" -ForegroundColor Yellow
    Remove-Item -Recurse -Force $target
}

if (-not (Test-Path $template)) { throw "Template not found at $template" }

Write-Host "==> Creating agents\$slug" -ForegroundColor Cyan
Copy-Item -Recurse $template $target

# Title-case words for the docstring header: customer_lookup_agent -> Customer Lookup Agent
$title = ($slug -split '_' | ForEach-Object {
        if ($_.Length -gt 0) { $_.Substring(0, 1).ToUpperInvariant() + $_.Substring(1) } else { $_ }
    }) -join ' '

# Write without a byte-order mark. Windows PowerShell 5.1's `-Encoding utf8`
# always emits one, and a BOM at the top of a .py file is noise at best.
$utf8NoBom = New-Object System.Text.UTF8Encoding $false

Get-ChildItem -Path $target -Filter '*.py' -Recurse | ForEach-Object {
    $content = Get-Content -Raw -Path $_.FullName
    $content = $content.Replace('__AGENT_NAME__', $slug)
    $content = $content.Replace('__AGENT_DIR__', $slug)
    $content = $content.Replace('__AGENT_TITLE__', $title)
    [System.IO.File]::WriteAllText($_.FullName, $content, $utf8NoBom)
}

$shortName = $slug -replace '_agent$', ''

Write-Host ''
Write-Host "Created agents\$slug" -ForegroundColor Green
Write-Host ''
Write-Host '  1. Edit the agent and its drift evaluation cases' -ForegroundColor White
Write-Host "       agents\$slug\agent.py"
Write-Host "       agents\$slug\drift-evaluation.json"
Write-Host '     Its `description` is what the supervisor routes on, and each'
Write-Host '     tool docstring is the schema its own model sees. Both are read'
Write-Host '     by a language model, so write them as instructions.'
Write-Host ''
Write-Host '  2. Run it locally, against a supervisor on port 8080' -ForegroundColor White
Write-Host "       `$env:AGENT_MODULE='agents.$slug.agent'"
Write-Host "       `$env:PORT='8090'"
Write-Host "       `$env:AGENT_PUBLIC_URL='http://127.0.0.1:8090'"
Write-Host "       `$env:SUPERVISOR_URL='http://127.0.0.1:8080'"
Write-Host '       python -m agentkit'
Write-Host '     It registers itself; ask the supervisor about it straight away.'
Write-Host ''
Write-Host '  3. Ship it as its own container' -ForegroundColor White
Write-Host "       .\scripts\build_agent.ps1  -Name $slug -DockerHubUsername <you>"
Write-Host "       .\scripts\deploy_agent.ps1 -Name $slug -DockerHubUsername <you>"
Write-Host ''
Write-Host "     The image is docker.io/<you>/adk-agent-$shortName and is deployed"
Write-Host '     as its own Container App. Nothing in the supervisor changes.'
Write-Host ''
