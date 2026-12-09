param(
    [switch]$BackendOnly,
    [switch]$FrontendOnly,
    [ValidateRange(1, 65535)][int]$BackendPort = 8000,
    [ValidateRange(1, 65535)][int]$FrontendPort = 15173
)

$ErrorActionPreference = 'Stop'
if ($BackendOnly -and $FrontendOnly) {
    throw 'Use either -BackendOnly or -FrontendOnly.'
}
if (-not $BackendOnly -and -not $FrontendOnly -and $BackendPort -eq $FrontendPort) {
    throw 'Use distinct ports when starting both services.'
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$LogDir = Join-Path $RepoRoot 'logs'
New-Item -ItemType Directory -Force -Path $LogDir | Out-Null
$EnvFile = Join-Path $RepoRoot '.env.local'
if (Test-Path -LiteralPath $EnvFile -PathType Leaf) {
    foreach ($Line in Get-Content -LiteralPath $EnvFile -Encoding UTF8) {
        if ($Line -match '^\s*(#|$)') { continue }
        if ($Line -notmatch '^\s*([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.*?)\s*$') {
            throw 'Invalid assignment in .env.local.'
        }
        $Name = $Matches[1]
        $Value = $Matches[2]
        if ($Value -match '^([''"])(.*)\1$') { $Value = $Matches[2] }
        [Environment]::SetEnvironmentVariable($Name, $Value, 'Process')
    }
}
$env:QUANT_AGENT_DATA_DIR = Join-Path $RepoRoot '.quant-agent-data'

function Test-DevPort {
    param([int]$Port)

    $Listener = New-Object System.Net.Sockets.TcpListener -ArgumentList @(
        [System.Net.IPAddress]::Loopback, $Port
    )
    try {
        $Listener.Start()
    } catch {
        throw "Cannot bind 127.0.0.1:${Port}. Choose an available port."
    } finally {
        $Listener.Stop()
    }
}

function Start-DevService {
    param($Name, $Executable, $Arguments, $Directory, $Url)

    $Stdout = Join-Path $LogDir "$Name-dev.log"
    $Stderr = Join-Path $LogDir "$Name-dev.err.log"
    $ServiceProcess = Start-Process -FilePath $Executable -ArgumentList $Arguments `
        -WorkingDirectory $Directory -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput $Stdout -RedirectStandardError $Stderr
    $Deadline = [DateTime]::UtcNow.AddSeconds(60)
    while ([DateTime]::UtcNow -lt $Deadline) {
        if ($ServiceProcess.HasExited) {
            throw "$Name exited with code $($ServiceProcess.ExitCode). See $Stderr."
        }
        $Response = $null
        try {
            $Response = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 2
        } catch {
            # The service may still be starting.
        }
        if ($Response -and $Response.StatusCode -eq 200) {
            Write-Output "$Name ready at $Url (PID $($ServiceProcess.Id))"
            return
        }
        Start-Sleep -Milliseconds 500
    }
    throw "$Name did not return HTTP 200 at $Url within 60 seconds. See $Stderr."
}

if (-not $FrontendOnly) { Test-DevPort $BackendPort }
if (-not $BackendOnly) { Test-DevPort $FrontendPort }

if (-not $FrontendOnly) {
    Start-DevService 'backend' (Get-Command python.exe).Source `
        "-m uvicorn backend.app:app --host 127.0.0.1 --port $BackendPort" `
        $RepoRoot "http://127.0.0.1:$BackendPort/openapi.json"
}
if (-not $BackendOnly) {
    Start-DevService 'frontend' $env:ComSpec `
        "/d /c npm run dev -- --host 127.0.0.1 --port $FrontendPort --strictPort" `
        (Join-Path $RepoRoot 'frontend') "http://127.0.0.1:$FrontendPort/"
}
