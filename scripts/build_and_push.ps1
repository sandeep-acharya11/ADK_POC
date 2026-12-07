<#
.SYNOPSIS
    Build the SUPERVISOR container image and push it to Docker Hub.

.DESCRIPTION
    Signs in to Docker Hub if you are not already, builds for linux/amd64 and
    pushes. Set DOCKERHUB_TOKEN to log in non-interactively (required on CI).

    For an onboarded agent, use scripts\build_agent.ps1 instead - agents are
    separate images with their own lifecycle.

.EXAMPLE
    .\scripts\build_and_push.ps1 -DockerHubUser myuser

.EXAMPLE
    $env:DOCKERHUB_TOKEN = "dckr_pat_..."
    .\scripts\build_and_push.ps1 -DockerHubUser myuser
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$DockerHubUser,
    [string]$ImageName = 'adk-supervisor',
    [string]$ImageTag = 'latest',
    [string]$RegistryServer = 'docker.io',
    [switch]$AlsoTagLatest,
    [switch]$SkipLogin
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$image = "$RegistryServer/$DockerHubUser/$ImageName`:$ImageTag"

# --- Sign in ------------------------------------------------------------
. (Join-Path $PSScriptRoot '_docker_login.ps1')
if (-not $SkipLogin) {
    Connect-DockerHub -User $DockerHubUser -RegistryServer $RegistryServer
}

# --- Build --------------------------------------------------------------
Write-Host "==> Building $image" -ForegroundColor Cyan
# --platform matters: Container Apps runs linux/amd64, and a build on an ARM
# machine would otherwise produce an image the service cannot start.
docker build --platform linux/amd64 -t $image -f (Join-Path $repoRoot 'Dockerfile') $repoRoot
if ($LASTEXITCODE -ne 0) { throw 'docker build failed.' }

# --- Push ---------------------------------------------------------------
Write-Host "==> Pushing $image" -ForegroundColor Cyan
docker push $image
if ($LASTEXITCODE -ne 0) { throw "docker push failed. Does the repository '$DockerHubUser/$ImageName' exist and do you have write access?" }

if ($AlsoTagLatest -and $ImageTag -ne 'latest') {
    $latest = "$RegistryServer/$DockerHubUser/$ImageName`:latest"
    docker tag $image $latest
    docker push $latest
    if ($LASTEXITCODE -ne 0) { throw 'docker push (latest) failed.' }
}

Write-Host "==> Pushed $image" -ForegroundColor Green
$image
