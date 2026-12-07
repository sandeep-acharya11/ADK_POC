<#
.SYNOPSIS
    Shared Docker Hub sign-in. Dot-source this; do not run it directly.

.DESCRIPTION
    Both the supervisor build and the agent build need the same sign-in, and
    the token path has a Windows PowerShell 5.1 trap in it that is worth
    writing down once rather than twice.

.EXAMPLE
    . (Join-Path $PSScriptRoot '_docker_login.ps1')
    Connect-DockerHub -User myuser -RegistryServer docker.io
#>

function Connect-DockerHub {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$User,
        [string]$RegistryServer = 'docker.io'
    )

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
        Write-Host "==> Signing in to Docker Hub as $User (token)" -ForegroundColor Cyan
        # Do NOT use `$env:DOCKERHUB_TOKEN | docker login ... --password-stdin`.
        # On Windows PowerShell 5.1 the stdin writer carries a UTF-8 preamble, so
        # Docker receives "<EF BB BF>dckr_pat_..." as the password and the registry
        # answers "unauthorized: incorrect username or password" for a valid token.
        # Neither $OutputEncoding nor [Console]::OutputEncoding suppresses it.
        # Writing raw bytes to BaseStream and closing BaseStream (not the
        # StreamWriter, whose Close() flushes the preamble) sends the token exactly.
        $psi = New-Object System.Diagnostics.ProcessStartInfo
        $psi.FileName = 'docker'
        $psi.Arguments = "login `"$RegistryServer`" --username `"$User`" --password-stdin"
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
        Write-Host "==> Signing in to Docker Hub as $User" -ForegroundColor Cyan
        Write-Host '    Use a Personal Access Token as the password, not your account password.' -ForegroundColor DarkGray
        docker login $RegistryServer --username $User
        if ($LASTEXITCODE -ne 0) { throw 'docker login failed.' }
    }
    else {
        Write-Host '==> Already signed in to Docker Hub' -ForegroundColor DarkGray
    }
}
