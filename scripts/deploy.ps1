<#
.SYNOPSIS
    End-to-end deploy: build and push the image to Docker Hub, then provision
    and roll it out to Azure Container Apps.

.DESCRIPTION
    Two phases, because the image lives in Docker Hub and does not depend on
    anything Terraform creates:

      1. docker build and push to Docker Hub
      2. terraform apply  (resource group, environment, Container App)

    The Docker Hub username comes from -DockerHubUser, the DOCKERHUB_USER
    environment variable, or dockerhub_username in terraform.tfvars.

.EXAMPLE
    $env:TF_VAR_openai_api_key = "sk-..."
    .\scripts\deploy.ps1 -TenantId "00000000-0000-0000-0000-000000000000" -DockerHubUser myuser

.EXAMPLE
    # Private Docker Hub repository: Azure needs a token to pull.
    $env:TF_VAR_openai_api_key  = "sk-..."
    $env:TF_VAR_dockerhub_token = "dckr_pat_..."
    $env:DOCKERHUB_TOKEN        = "dckr_pat_..."
    .\scripts\deploy.ps1 -TenantId $tid -DockerHubUser myuser -ImageTag v2 -AutoApprove
#>
[CmdletBinding()]
param(
    [string]$TenantId,
    [string]$SubscriptionId,
    [string]$DockerHubUser,
    [string]$ImageName = 'adk-chat',
    [string]$ImageTag = (Get-Date -Format 'yyyyMMdd-HHmmss'),
    [string]$VarFile = 'terraform.tfvars',
    [switch]$AutoApprove,
    [switch]$SkipLogin,
    [switch]$SkipBuild
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$tfDir = Join-Path $repoRoot 'terraform'
$varFilePath = Join-Path $tfDir $VarFile

function Assert-Tool {
    param([string]$Name, [string]$Hint)
    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "'$Name' was not found on PATH. $Hint"
    }
}

function Invoke-Checked {
    param([string]$Exe, [string[]]$Arguments, [string]$What)
    & $Exe @Arguments
    if ($LASTEXITCODE -ne 0) { throw "$What failed (exit $LASTEXITCODE)." }
}

function Get-TfVarFromFile {
    param([string]$Path, [string]$Name)
    if (-not (Test-Path $Path)) { return $null }
    $match = Select-String -Path $Path -Pattern "^\s*$Name\s*=\s*`"([^`"]*)`"" | Select-Object -First 1
    if ($match) { return $match.Matches[0].Groups[1].Value }
    return $null
}

Write-Host '==> Checking prerequisites' -ForegroundColor Cyan
Assert-Tool 'az'        'Install the Azure CLI: https://aka.ms/installazurecli'
Assert-Tool 'terraform' 'Install Terraform: https://developer.hashicorp.com/terraform/install'
Assert-Tool 'docker'    'Install Docker Desktop and make sure it is running.'

docker info *> $null
if ($LASTEXITCODE -ne 0) { throw 'Docker does not appear to be running. Start Docker Desktop and retry.' }

# --- Resolve the Docker Hub username -----------------------------------
if (-not $DockerHubUser) { $DockerHubUser = $env:DOCKERHUB_USER }
if (-not $DockerHubUser) { $DockerHubUser = $env:TF_VAR_dockerhub_username }
if (-not $DockerHubUser) { $DockerHubUser = Get-TfVarFromFile -Path $varFilePath -Name 'dockerhub_username' }
if (-not $DockerHubUser -or $DockerHubUser -eq 'your-dockerhub-username') {
    throw "No Docker Hub username. Pass -DockerHubUser, set `$env:DOCKERHUB_USER, or set dockerhub_username in terraform/$VarFile."
}

$fileImageName = Get-TfVarFromFile -Path $varFilePath -Name 'image_name'
if ($fileImageName -and -not $PSBoundParameters.ContainsKey('ImageName')) { $ImageName = $fileImageName }

# --- Azure sign-in ------------------------------------------------------
if (-not $SkipLogin) {
    $needLogin = $true
    try {
        $acct = az account show 2>$null | ConvertFrom-Json
        if ($acct) {
            if ($TenantId -and $acct.tenantId -ne $TenantId) {
                Write-Host "    signed in to tenant $($acct.tenantId), need $TenantId" -ForegroundColor Yellow
            }
            else {
                $needLogin = $false
            }
        }
    }
    catch { $needLogin = $true }

    if ($needLogin) {
        Write-Host '==> Signing in to Azure' -ForegroundColor Cyan
        if ($TenantId) { az login --tenant $TenantId | Out-Null } else { az login | Out-Null }
        if ($LASTEXITCODE -ne 0) { throw 'az login failed.' }
    }
}

if ($SubscriptionId) {
    Invoke-Checked 'az' @('account', 'set', '--subscription', $SubscriptionId) 'az account set'
}

$account = az account show | ConvertFrom-Json
if (-not $SubscriptionId) { $SubscriptionId = $account.id }
if (-not $TenantId) { $TenantId = $account.tenantId }
Write-Host "    subscription : $($account.name) ($SubscriptionId)"
Write-Host "    tenant       : $TenantId"
Write-Host "    image        : docker.io/$DockerHubUser/$ImageName`:$ImageTag"

# Hand the IDs to Terraform without needing them in the tfvars file.
$env:ARM_TENANT_ID = $TenantId
$env:ARM_SUBSCRIPTION_ID = $SubscriptionId
$env:TF_VAR_dockerhub_username = $DockerHubUser

if (-not $env:TF_VAR_openai_api_key) {
    $hasKeyInFile = (Test-Path $varFilePath) -and
                    (Select-String -Path $varFilePath -Pattern '^\s*openai_api_key\s*=' -Quiet)
    if (-not $hasKeyInFile) {
        throw "No OpenAI key found. Set `$env:TF_VAR_openai_api_key or add openai_api_key to terraform/$VarFile."
    }
}

# --- Phase 1: build and push -------------------------------------------
if ($SkipBuild) {
    Write-Host '==> Phase 1/2: skipped (-SkipBuild)' -ForegroundColor DarkGray
}
else {
    Write-Host '==> Phase 1/2: building and pushing to Docker Hub' -ForegroundColor Cyan
    $buildArgs = @{
        DockerHubUser = $DockerHubUser
        ImageName     = $ImageName
        ImageTag      = $ImageTag
    }
    if ($SkipLogin) { $buildArgs['SkipLogin'] = $true }
    & (Join-Path $PSScriptRoot 'build_and_push.ps1') @buildArgs | Out-Host
}

# --- Phase 2: terraform -------------------------------------------------
Push-Location $tfDir
try {
    $tfVarArgs = @()
    if (Test-Path $varFilePath) { $tfVarArgs = @("-var-file=$VarFile") }

    $approveArgs = @()
    if ($AutoApprove) { $approveArgs = @('-auto-approve') }

    Write-Host '==> terraform init' -ForegroundColor Cyan
    Invoke-Checked 'terraform' @('init', '-input=false') 'terraform init'

    Write-Host '==> Phase 2/2: deploying to Azure Container Apps' -ForegroundColor Cyan
    $applyArgs = @('apply', '-input=false') + $tfVarArgs + $approveArgs + @(
        "-var=image_tag=$ImageTag",
        "-var=image_name=$ImageName",
        "-var=dockerhub_username=$DockerHubUser"
    )
    Invoke-Checked 'terraform' $applyArgs 'terraform apply'

    $url = (terraform output -raw app_url)
    Write-Host ''
    Write-Host '=========================================================' -ForegroundColor Green
    Write-Host " Deployed.  $url" -ForegroundColor Green
    Write-Host '=========================================================' -ForegroundColor Green
    Write-Host ''
    Write-Host 'Tail the logs with:' -ForegroundColor Cyan
    $appName = (terraform output -raw container_app_name)
    $rgName = (terraform output -raw resource_group_name)
    Write-Host "  az containerapp logs show -n $appName -g $rgName --follow"
}
finally {
    Pop-Location
}
