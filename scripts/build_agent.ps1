<#
.SYNOPSIS
    Build one onboarded agent's image and push it to Docker Hub. Step 2 of
    onboarding.

.DESCRIPTION
    Every agent shares agents\Dockerfile and is selected with a build argument,
    so adding an agent never means writing a Dockerfile. The build context is
    the repository root because the image needs both the agent's folder and the
    shared agentkit package; the image that comes out contains neither the
    supervisor nor any other agent.

.EXAMPLE
    .\scripts\build_agent.ps1 -Name time_agent -DockerHubUsername myuser

.EXAMPLE
    $env:DOCKERHUB_TOKEN = "dckr_pat_..."
    .\scripts\build_agent.ps1 -Name travel_agent -DockerHubUsername myuser
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Name,
    [Parameter(Mandatory = $true)][string]$DockerHubUsername,
    [string]$ImageName = '',
    [string]$ImageTag = 'latest',
    [string]$RegistryServer = 'docker.io',
    [switch]$AlsoTagLatest,
    [switch]$SkipLogin,
    [switch]$SkipPush
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$agentDir = Join-Path $repoRoot "agents\$Name"

if (-not (Test-Path (Join-Path $agentDir 'agent.py'))) {
    $available = (Get-ChildItem -Path (Join-Path $repoRoot 'agents') -Directory |
        Where-Object { $_.Name -ne '_template' -and (Test-Path (Join-Path $_.FullName 'agent.py')) } |
        ForEach-Object { $_.Name }) -join ', '
    throw "No agent at agents\$Name (expected agents\$Name\agent.py). Available: $available"
}

if (-not $ImageName) {
    # time_agent -> adk-agent-time, so the image name reads well in a registry.
    $shortName = ($Name -replace '_agent$', '') -replace '_', '-'
    $ImageName = "adk-agent-$shortName"
}

$image = "$RegistryServer/$DockerHubUsername/$ImageName`:$ImageTag"

# --- Sign in ------------------------------------------------------------
. (Join-Path $PSScriptRoot '_docker_login.ps1')
if (-not ($SkipLogin -or $SkipPush)) {
    Connect-DockerHub -User $DockerHubUsername -RegistryServer $RegistryServer
}

# --- Build --------------------------------------------------------------
Write-Host "==> Building $image from agents\$Name" -ForegroundColor Cyan
# --platform matters: Container Apps runs linux/amd64, and a build on an ARM
# machine would otherwise produce an image the service cannot start.
docker build --platform linux/amd64 `
    -t $image `
    -f (Join-Path $repoRoot 'agents\Dockerfile') `
    --build-arg "AGENT_DIR=$Name" `
    $repoRoot
if ($LASTEXITCODE -ne 0) { throw 'docker build failed.' }

if ($SkipPush) {
    Write-Host "==> Built $image (push skipped)" -ForegroundColor Green
    return $image
}

# --- Push ---------------------------------------------------------------
Write-Host "==> Pushing $image" -ForegroundColor Cyan
docker push $image
if ($LASTEXITCODE -ne 0) {
    throw "docker push failed. Does the repository '$DockerHubUsername/$ImageName' exist and do you have write access?"
}

if ($AlsoTagLatest -and $ImageTag -ne 'latest') {
    $latest = "$RegistryServer/$DockerHubUsername/$ImageName`:latest"
    docker tag $image $latest
    docker push $latest
    if ($LASTEXITCODE -ne 0) { throw 'docker push (latest) failed.' }
}

Write-Host "==> Pushed $image" -ForegroundColor Green
Write-Host ''
Write-Host 'Next:' -ForegroundColor White
Write-Host "  Set agents.$Name.image = `"$image`" in terraform/terraform.tfvars, then run:"
Write-Host "  .\scripts\deploy_agent.ps1 -Name $Name -DockerHubUsername $DockerHubUsername"
$image
