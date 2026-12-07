<#
.SYNOPSIS
    Register, list or remove an agent in a running supervisor's registry.

.DESCRIPTION
    Agents normally register themselves, so you rarely need this. It exists
    for the cases where they cannot: an agent deployed somewhere that cannot
    call back, an agent written by someone else that does not use agentkit, or
    simply checking what the supervisor currently sees.

    Any A2A service with a card at /.well-known/agent-card.json can be
    registered here, whatever it is written in.

.EXAMPLE
    .\scripts\register_agent.ps1 -AgentUrl https://ca-agent-time.westeurope.azurecontainerapps.io

.EXAMPLE
    .\scripts\register_agent.ps1 -List

.EXAMPLE
    .\scripts\register_agent.ps1 -Remove time_agent
#>
[CmdletBinding(DefaultParameterSetName = 'Register')]
param(
    [Parameter(Mandatory = $true, ParameterSetName = 'Register', Position = 0)]
    [string]$AgentUrl,

    [Parameter(Mandatory = $true, ParameterSetName = 'List')]
    [switch]$List,

    [Parameter(Mandatory = $true, ParameterSetName = 'Remove')]
    [string]$Remove,

    [string]$SupervisorUrl = 'http://localhost:8080',
    [string]$RegistryToken = ''
)

$ErrorActionPreference = 'Stop'

if (-not $RegistryToken) { $RegistryToken = $env:REGISTRY_TOKEN }

$base = $SupervisorUrl.TrimEnd('/')
$headers = @{}
if ($RegistryToken) { $headers['X-Registry-Token'] = $RegistryToken }

function Show-Roster {
    param($Payload)
    Write-Host ''
    Write-Host "Registry version $($Payload.version): $($Payload.live_count) live of $($Payload.count)" -ForegroundColor Cyan
    if (-not $Payload.agents) {
        Write-Host '  (empty - the supervisor has nothing to delegate to)' -ForegroundColor DarkGray
        return
    }
    foreach ($a in $Payload.agents) {
        $colour = if ($a.status -eq 'live') { 'Green' } else { 'Yellow' }
        Write-Host ''
        Write-Host "  $($a.tool_name)" -ForegroundColor $colour -NoNewline
        Write-Host "  [$($a.status)]  $($a.base_url)"
        Write-Host "    $($a.description)"
        if ($a.skills) {
            Write-Host "    skills: $(($a.skills | ForEach-Object { $_.name }) -join ', ')" -ForegroundColor DarkGray
        }
        if ($a.last_error) {
            Write-Host "    last error: $($a.last_error)" -ForegroundColor Yellow
        }
    }
    Write-Host ''
}

switch ($PSCmdlet.ParameterSetName) {
    'List' {
        $roster = Invoke-RestMethod -Uri "$base/api/registry/agents" -Method Get -TimeoutSec 20
        Show-Roster $roster
    }

    'Remove' {
        Invoke-RestMethod -Uri "$base/api/registry/agents/$Remove" -Method Delete `
            -Headers $headers -TimeoutSec 20 | Out-Null
        Write-Host "Removed '$Remove'." -ForegroundColor Green
        Write-Host 'If that agent is still running and still heartbeating, it will register again within a minute.' -ForegroundColor DarkGray
    }

    'Register' {
        $body = @{ base_url = $AgentUrl.TrimEnd('/') } | ConvertTo-Json
        try {
            $result = Invoke-RestMethod -Uri "$base/api/registry/agents" -Method Post `
                -Body $body -ContentType 'application/json' -Headers $headers -TimeoutSec 30
        }
        catch {
            # The supervisor's own message says what went wrong - a card that
            # would not load, or a bad token - so surface it rather than the
            # generic PowerShell status line.
            $detail = $_.ErrorDetails.Message
            if ($detail) { throw "Registration refused: $detail" }
            throw
        }

        $agent = $result.agent
        Write-Host ''
        Write-Host "Registered '$($agent.tool_name)'" -ForegroundColor Green
        Write-Host "  card        $($agent.card_url)"
        Write-Host "  description $($agent.description)"
        if ($agent.skills) {
            Write-Host "  skills      $(($agent.skills | ForEach-Object { $_.name }) -join ', ')"
        }
        Write-Host ''
        Write-Host 'The supervisor can delegate to it from the next message onward.' -ForegroundColor DarkGray
    }
}
