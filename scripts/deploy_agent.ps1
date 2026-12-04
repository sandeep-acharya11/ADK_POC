<#
.SYNOPSIS
    Deploy one onboarded agent as its own Azure Container App. Step 3 of
    onboarding.

.DESCRIPTION
    Terraform provisions the shared infrastructure and the configured agent
    Container Apps before this script checks deployment or registry status.
    Add the agent to the `agents` map in terraform.tfvars, using the image
    already pushed by build_agent.ps1.

    Resource group, app URL, and supervisor URL are read from Terraform outputs.

.EXAMPLE
    .\scripts\deploy_agent.ps1 -Name time_agent -DockerHubUsername myuser

.EXAMPLE
    .\scripts\deploy_agent.ps1 -Name travel_agent -DockerHubUsername myuser `
        -TerraformVarFile terraform.prod.tfvars -AutoApprove
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][string]$DockerHubUsername,

    [string]$TerraformVarFile = 'terraform.tfvars',
    [string]$AppName = '',

    # Leave empty to read OPENAI_API_KEY from the environment or .env.
    [string]$OpenAiApiKey = '',
    [string]$RegistryToken = '',

    [switch]$AutoApprove,
    [switch]$SkipVerify
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$terraformDir = Join-Path $repoRoot 'terraform'

function Get-TerraformOutput {
    param([string]$OutputName)
    Push-Location $terraformDir
    try {
        $value = terraform output -raw $OutputName
        if ($LASTEXITCODE -ne 0) { throw "terraform output $OutputName failed." }
        return "$value".Trim()
    }
    finally { Pop-Location }
}

function Invoke-Terraform {
    param([string[]]$Arguments, [string]$What)
    & terraform @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)." }
}

# --- az CLI present and signed in ---------------------------------------
if (-not (Get-Command az -ErrorAction SilentlyContinue)) {
    throw 'The Azure CLI (az) is not on PATH. Install it, then run `az login`.'
}
if (-not (Get-Command terraform -ErrorAction SilentlyContinue)) {
    throw 'Terraform is not on PATH. Install Terraform, then retry.'
}

# --- Agent exists -------------------------------------------------------
if (-not (Test-Path (Join-Path $repoRoot "agents\$Name\agent.py"))) {
    throw "No agent at agents\$Name (expected agents\$Name\agent.py)."
}

# --- Secrets ------------------------------------------------------------
if (-not $OpenAiApiKey) { $OpenAiApiKey = $env:OPENAI_API_KEY }
if (-not $OpenAiApiKey) {
    $envFile = Join-Path $repoRoot '.env'
    if (Test-Path $envFile) {
        $match = Select-String -Path $envFile -Pattern '^\s*OPENAI_API_KEY\s*=\s*(.+)$' |
            Select-Object -First 1
        if ($match) { $OpenAiApiKey = $match.Matches[0].Groups[1].Value.Trim().Trim('"') }
    }
}

# --- Ensure shared and agent infrastructure exists ---------------------
$varFilePath = if ([System.IO.Path]::IsPathRooted($TerraformVarFile)) {
    $TerraformVarFile
}
else {
    Join-Path $terraformDir $TerraformVarFile
}
if (-not (Test-Path $varFilePath)) {
    throw "Terraform variable file not found: $varFilePath. Copy terraform.tfvars.example and configure the agents map."
}

$previousTfApiKey = $env:TF_VAR_openai_api_key
$previousTfRegistryToken = $env:TF_VAR_registry_token
if ($OpenAiApiKey) { $env:TF_VAR_openai_api_key = $OpenAiApiKey }
if ($RegistryToken) { $env:TF_VAR_registry_token = $RegistryToken }

Push-Location $terraformDir
try {
    Write-Host '==> terraform init' -ForegroundColor Cyan
    Invoke-Terraform @('init', '-input=false') 'terraform init'

    Write-Host '==> Ensuring shared infrastructure and configured agents are deployed' -ForegroundColor Cyan
    $applyArgs = @('apply', '-input=false', "-var-file=$varFilePath", "-var=dockerhub_username=$DockerHubUsername")
    if ($AutoApprove) { $applyArgs += '-auto-approve' }
    Invoke-Terraform $applyArgs 'terraform apply'

    $agentUrlsJson = terraform output -json agent_app_urls
    if ($LASTEXITCODE -ne 0) { throw 'Could not read Terraform output agent_app_urls.' }
    $agentUrls = $agentUrlsJson | ConvertFrom-Json
    $agentUrlProperty = $agentUrls.PSObject.Properties |
        Where-Object { $_.Name -eq $Name } |
        Select-Object -First 1
    if (-not $agentUrlProperty) {
        throw "Agent '$Name' is not configured in terraform/$TerraformVarFile. Add it under the agents map and rerun."
    }

    $agentNamesJson = terraform output -json agent_app_names
    if ($LASTEXITCODE -ne 0) { throw 'Could not read Terraform output agent_app_names.' }
    $agentNames = $agentNamesJson | ConvertFrom-Json
    $agentNameProperty = $agentNames.PSObject.Properties |
        Where-Object { $_.Name -eq $Name } |
        Select-Object -First 1
    if (-not $agentNameProperty) { throw "Terraform did not return an app name for '$Name'." }

    $AppName = "$($agentNameProperty.Value)"
    if (-not $agentUrlProperty.Value) { throw "Terraform returned an empty URL for '$Name'." }
    $agentUrl = "$($agentUrlProperty.Value)".TrimEnd('/')
}
finally {
    Pop-Location
    if ($null -eq $previousTfApiKey) { Remove-Item Env:\TF_VAR_openai_api_key -ErrorAction SilentlyContinue }
    else { $env:TF_VAR_openai_api_key = $previousTfApiKey }
    if ($null -eq $previousTfRegistryToken) { Remove-Item Env:\TF_VAR_registry_token -ErrorAction SilentlyContinue }
    else { $env:TF_VAR_registry_token = $previousTfRegistryToken }
}

$ResourceGroup = Get-TerraformOutput 'resource_group_name'
$SupervisorUrl = Get-TerraformOutput 'app_url'
if (-not $ResourceGroup -or -not $SupervisorUrl) {
    throw 'Terraform apply completed, but required outputs resource_group_name or app_url are missing.'
}
if ($PSBoundParameters.ContainsKey('AppName') -and $PSBoundParameters['AppName'] -ne $AppName) {
    throw "Configured app name for '$Name' is '$AppName', not '$($PSBoundParameters['AppName'])'. Update the agents map instead."
}

Write-Host ''
Write-Host "Deployed $AppName" -ForegroundColor Green
Write-Host "  agent URL  $agentUrl"
Write-Host "  card       $agentUrl/.well-known/agent-card.json"
Write-Host "  supervisor $SupervisorUrl"

if ($SkipVerify) { return }

# --- Wait for it to show up in the registry -----------------------------
# The agent registers itself, so the real test of a deployment is whether the
# supervisor can see it - not whether az reported success.
Write-Host ''
Write-Host '==> Waiting for the supervisor to discover it' -ForegroundColor Cyan
$deadline = (Get-Date).AddMinutes(3)
$found = $false

while ((Get-Date) -lt $deadline) {
    Start-Sleep -Seconds 10
    try {
        $roster = Invoke-RestMethod -Uri "$($SupervisorUrl.TrimEnd('/'))/api/registry/agents" `
            -Method Get -TimeoutSec 15
        $match = $roster.agents | Where-Object { $_.base_url -eq $agentUrl.TrimEnd('/') }
        if ($match -and $match.status -eq 'live') {
            Write-Host ''
            Write-Host "Discovered as '$($match.tool_name)' - the supervisor can delegate to it now." -ForegroundColor Green
            Write-Host "  $($match.description)"
            $found = $true
            break
        }
    }
    catch {
        Write-Host '    supervisor not answering yet...' -ForegroundColor DarkGray
    }
}

if (-not $found) {
    Write-Host ''
    Write-Host 'Not discovered within 3 minutes.' -ForegroundColor Yellow
    Write-Host '  Check the agent logs:'
    Write-Host "    az containerapp logs show -n $AppName -g $ResourceGroup --tail 50"
    Write-Host '  Common causes: a wrong REGISTRY_TOKEN, or the supervisor cannot'
    Write-Host "  reach $agentUrl (internal ingress is only reachable from inside"
    Write-Host '  the same Container Apps environment).'
    Write-Host '  You can always register it by hand:'
    Write-Host "    .\scripts\register_agent.ps1 -AgentUrl $agentUrl -SupervisorUrl $SupervisorUrl"
}
