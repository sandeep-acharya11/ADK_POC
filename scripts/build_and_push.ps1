<#
.SYNOPSIS
    Build the container image and push it to Docker Hub.

.DESCRIPTION
    Signs in to Docker Hub if you are not already, builds for linux/amd64 and
    pushes. Set DOCKERHUB_TOKEN to log in non-interactively (required on CI).

.EXAMPLE
    .\scripts\build_and_push.ps1 -DockerHubUser myuser -ImageTag v1

.EXAMPLE
    $env:DOCKERHUB_TOKEN = "dckr_pat_..."
    .\scripts\build_and_push.ps1 -DockerHubUser myuser -ImageTag v1 -AlsoTagLatest
#>
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$DockerHubUser,
    [string]$ImageName = 'adk-chat',
    [string]$ImageTag = 'latest',
    [string]$RegistryServer = 'docker.io',
    [switch]$AlsoTagLatest,
    [switch]$SkipLogin
)

$ErrorActionPreference = 'Stop'

$repoRoot = Split-Path -Parent $PSScriptRoot
$image = "$RegistryServer/$DockerHubUser/$ImageName`:$ImageTag"

# --- Sign in ------------------------------------------------------------
if (-not $SkipLogin) {
    $alreadyAuthenticated = $false
    $configPath = Join-Path $env:USERPROFILE '.docker\config.json'
    if (Test-Path $configPath) {
        try {
            $cfg = Get-Content $configPath -Raw | ConvertFrom-Json
            if ($cfg.auths -and ($cfg.auths.PSObject.Properties.Name -match 'docker\.io')) {
                $alreadyAuthenticated = $true
            }
        }
        catch { $alreadyAuthenticated = $false }
    }

    if ($env:DOCKERHUB_TOKEN) {
        Write-Host "==> Signing in to Docker Hub as $DockerHubUser (token)" -ForegroundColor Cyan
        # Do NOT use `$env:DOCKERHUB_TOKEN | docker login ... --password-stdin`.
        # On Windows PowerShell 5.1 the stdin writer carries a UTF-8 preamble, so
        # Docker receives "<EF BB BF>dckr_pat_..." as the password and the registry
        # answers "unauthorized: incorrect username or password" for a valid token.
        # Neither $OutputEncoding nor [Console]::OutputEncoding suppresses it.
        # Writing raw bytes to BaseStream and closing BaseStream (not the
        # StreamWriter, whose Close() flushes the preamble) sends the token exactly.
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'docker'
        $psi.Arguments = "login `"$RegistryServer`" --username `"$DockerHubUser`" --password-stdin"
        $psi.UseShellExecute = $false
        $psi.RedirectStandardInput = $true

        $prevInputEncoding = [Console]::InputEncoding
        try {
            [Console]::InputEncoding = New-Object System.Text.UTF8Encoding $false
            $proc = [System.Diagnostics.Process]::Start($psi)
            $bytes = [System.Text.Encoding]::ASCII.GetBytes($env:DOCKERHUB_TOKEN.Trim())
            $proc.StandardInput.BaseStream.Write($bytes, 0, $bytes.Length)
            $proc.StandardInput.BaseStream.Flush()
            $proc.StandardInput.BaseStream.Close()
            $proc.WaitForExit()
        }
        finally {
            [Console]::InputEncoding = $prevInputEncoding
        }
        if ($proc.ExitCode -ne 0) { throw 'docker login failed. Check DOCKERHUB_TOKEN and the username.' }
    }
    elseif (-not $alreadyAuthenticated) {
        Write-Host "==> Signing in to Docker Hub as $DockerHubUser" -ForegroundColor Cyan
        Write-Host '    Use a Personal Access Token as the password, not your account password.' -ForegroundColor DarkGray
        docker login $RegistryServer --username $DockerHubUser
        if ($LASTEXITCODE -ne 0) { throw 'docker login failed.' }
    }
    else {
        Write-Host '==> Already signed in to Docker Hub' -ForegroundColor DarkGray
    }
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
