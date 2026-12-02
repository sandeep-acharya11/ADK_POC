<#
.SYNOPSIS
    Tear down everything this project created in Azure.

.DESCRIPTION
    Destroys all Terraform-managed resources. This removes the resource group,
    registry (including pushed images), Container App and Log Analytics
    workspace. It cannot be undone.

.EXAMPLE
    .\scripts\destroy.ps1 -SubscriptionId $sid
#>
[CmdletBinding()]
param(
    [string]$TenantId,
    [string]$SubscriptionId,
    [string]$VarFile = 'terraform.tfvars',
    [switch]$AutoApprove
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$tfDir = Join-Path $repoRoot 'terraform'

if ($TenantId) { $env:ARM_TENANT_ID = $TenantId }
if ($SubscriptionId) { $env:ARM_SUBSCRIPTION_ID = $SubscriptionId }

# Terraform still evaluates variables during destroy, and openai_api_key and
# dockerhub_username have no defaults, so supply throwaway values when the real
# ones are not present. They are never used - nothing is created.
if (-not $env:TF_VAR_openai_api_key) { $env:TF_VAR_openai_api_key = 'destroy-placeholder' }
if (-not $env:TF_VAR_dockerhub_username) { $env:TF_VAR_dockerhub_username = 'placeholder' }

Push-Location $tfDir
try {
    $tfArgs = @('destroy', '-input=false')
    if (Test-Path (Join-Path $tfDir $VarFile)) { $tfArgs += "-var-file=$VarFile" }
    if ($AutoApprove) { $tfArgs += '-auto-approve' }

    Write-Host '==> Destroying all Azure resources for this project' -ForegroundColor Yellow
    & terraform @tfArgs
    if ($LASTEXITCODE -ne 0) { throw "terraform destroy failed (exit $LASTEXITCODE)." }
    Write-Host '==> Destroyed.' -ForegroundColor Green
}
finally {
    Pop-Location
}
