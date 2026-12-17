<#
.SYNOPSIS
    KAUTILYA — one-command development launcher.

.DESCRIPTION
    Brings the whole stack up in dependency order and fails loudly and safely:

      1. verifies the Docker infrastructure (Postgres, Redis, ChromaDB, SeaweedFS)
      2. applies Alembic migrations to the latest revision
      3. starts the FastAPI backend on :8000 and waits for /health to answer
      4. checks that :5173 (citizen) and :5174 (analyst) are not already locked,
         then launches both Vite dev servers

    It never kills an existing process. If a port is held by a foreign process the
    script prints the owning PID and stops, so a stale Vite dev server can never
    trigger the "Found another Vite dev process for this project" lock error.

.PARAMETER SkipMigrations
    Do not run `alembic upgrade head` (use when the schema is already current).

.PARAMETER SkipFrontends
    Bring up only the infrastructure and the backend.

.PARAMETER NoReload
    Start uvicorn without --reload (a plain, stable process).

.EXAMPLE
    powershell -ExecutionPolicy Bypass -File scripts\dev_up.ps1
#>
[CmdletBinding()]
param(
    [switch]$SkipMigrations,
    [switch]$SkipFrontends,
    [switch]$NoReload
)

$ErrorActionPreference = "Stop"

# ---- layout ----------------------------------------------------------------
$Root       = Split-Path -Parent $PSScriptRoot
$VenvPython = Join-Path $Root ".venv\Scripts\python.exe"
$BackendDir = Join-Path $Root "backend"
$CitizenDir = Join-Path $Root "apps\citizen-portal"
$AnalystDir = Join-Path $Root "apps\analyst-workstation"

$Containers = @("kautilya-postgres", "kautilya-redis", "kautilya-chroma", "kautilya-s3")

# ---- tiny console helpers --------------------------------------------------
function Write-Head([string]$Text) { Write-Host ""; Write-Host "== $Text" -ForegroundColor Cyan }
function Write-Ok([string]$Text)   { Write-Host "   [ok]   $Text" -ForegroundColor Green }
function Write-Warn2([string]$Text){ Write-Host "   [warn] $Text" -ForegroundColor Yellow }
function Write-Err2([string]$Text) { Write-Host "   [fail] $Text" -ForegroundColor Red }

# ---- port / http probes ----------------------------------------------------
function Test-PortInUse([int]$Port) {
    # Vite binds "localhost" (IPv6 ::1) while the API binds 127.0.0.1 (IPv4), so
    # probe the OS listener table, which is address-family agnostic. A bare
    # TcpClient would open an IPv4 socket and miss an IPv6-only listener.
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop
        if ($conn) { return $true }
    } catch {
        foreach ($target in @("127.0.0.1", "::1")) {
            $client = New-Object System.Net.Sockets.TcpClient
            try {
                $async = $client.BeginConnect($target, $Port, $null, $null)
                if ($async.AsyncWaitHandle.WaitOne(500, $false)) {
                    $client.EndConnect($async)
                    return $true
                }
            } catch {
            } finally {
                try { $client.Close() } catch { }
            }
        }
    }
    return $false
}

function Get-PortOwner([int]$Port) {
    try {
        $conn = Get-NetTCPConnection -LocalPort $Port -State Listen -ErrorAction Stop |
            Select-Object -First 1
        if ($conn) { return $conn.OwningProcess }
    } catch { }
    return $null
}

function Wait-ForHttp([string]$Url, [int]$TimeoutSeconds = 60) {
    # /health probes Postgres, Redis and Chroma, so a single response can take a
    # few seconds; give each request room and poll until the deadline.
    $deadline = (Get-Date).AddSeconds($TimeoutSeconds)
    while ((Get-Date) -lt $deadline) {
        try {
            $resp = Invoke-WebRequest -Uri $Url -UseBasicParsing -TimeoutSec 10 -ErrorAction Stop
            if ($resp.StatusCode -ge 200 -and $resp.StatusCode -lt 500) { return $true }
        } catch { }
        Start-Sleep -Milliseconds 800
    }
    return $false
}

# ---- banner ----------------------------------------------------------------
Write-Host ""
Write-Host "KAUTILYA - development launcher" -ForegroundColor White
Write-Host "repo: $Root" -ForegroundColor DarkGray

# ---- 0. venv ---------------------------------------------------------------
if (-not (Test-Path $VenvPython)) {
    Write-Err2 "virtualenv interpreter not found: $VenvPython"
    Write-Host "   create it first:"
    Write-Host "     python -m venv .venv"
    Write-Host "     .\.venv\Scripts\python.exe -m pip install -r backend\requirements.txt"
    exit 1
}

# ---- 1. infrastructure containers -----------------------------------------
Write-Head "Infrastructure containers"
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Write-Err2 "the docker CLI is not on PATH. Start Docker Desktop and re-run."
    exit 1
}

$allUp = $true
foreach ($name in $Containers) {
    $status = ""
    try { $status = (& docker inspect -f '{{.State.Status}}' $name 2>$null | Select-Object -First 1) } catch { $status = "" }
    if ($status -eq "running") {
        Write-Ok "$name running"
    } else {
        $allUp = $false
        if ([string]::IsNullOrWhiteSpace($status)) { $status = "missing" }
        Write-Err2 "$name is not running (status: $status)"
    }
}
if (-not $allUp) {
    Write-Host "   bring them up with:  docker compose up -d      (from $Root)"
    exit 1
}

# ---- 2. migrations ---------------------------------------------------------
if ($SkipMigrations) {
    Write-Head "Database migrations"
    Write-Warn2 "skipped (-SkipMigrations)"
} else {
    Write-Head "Database migrations"
    $env:PYTHONPATH = $BackendDir
    Push-Location $BackendDir
    try {
        & $VenvPython -m alembic upgrade head
        if ($LASTEXITCODE -ne 0) { throw "alembic upgrade head exited with code $LASTEXITCODE" }
        Write-Ok "schema is at head"
    } finally {
        Pop-Location
    }
}

# ---- 3. backend on :8000 ---------------------------------------------------
Write-Head "Backend API (:8000)"
if (Test-PortInUse 8000) {
    if (Wait-ForHttp "http://127.0.0.1:8000/health" 25) {
        Write-Warn2 ":8000 is already serving a healthy API - reusing it (not starting a second instance)"
    } else {
        $owner = Get-PortOwner 8000
        Write-Err2 ":8000 is held by PID $owner but /health did not answer. Free the port and re-run:"
        Write-Host "          Stop-Process -Id $owner -Force"
        exit 1
    }
} else {
    $env:PYTHONPATH = $BackendDir
    $uvArgs = @("-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8000")
    if (-not $NoReload) { $uvArgs += "--reload" }
    Start-Process -FilePath $VenvPython -ArgumentList $uvArgs -WorkingDirectory $BackendDir
    if (Wait-ForHttp "http://127.0.0.1:8000/health" 90) {
        Write-Ok "backend healthy on http://127.0.0.1:8000"
    } else {
        Write-Err2 "the backend did not become healthy in time - check its window for errors"
        exit 1
    }
}

# ---- 4. frontends ----------------------------------------------------------
if ($SkipFrontends) {
    Write-Head "Frontends"
    Write-Warn2 "skipped (-SkipFrontends)"
} else {
    Write-Head "Frontends"

    $services = @(
        [pscustomobject]@{ Name = "citizen portal";     Port = 5173; Dir = $CitizenDir },
        [pscustomobject]@{ Name = "analyst workstation"; Port = 5174; Dir = $AnalystDir }
    )

    # Refuse to launch into a locked port: this is exactly the state that makes
    # Vite abort with "Found another Vite dev process for this project".
    foreach ($svc in $services) {
        if (Test-PortInUse $svc.Port) {
            $owner = Get-PortOwner $svc.Port
            Write-Err2 "$($svc.Name) port :$($svc.Port) is already locked by PID $owner."
            Write-Host "          Vite will refuse to start while another dev server owns the port."
            if ($owner) {
                Write-Host "          stop the stale server first:  Stop-Process -Id $owner -Force"
            } else {
                Write-Host "          free the port, then re-run this script."
            }
            exit 1
        }
    }

    foreach ($svc in $services) {
        if (-not (Test-Path (Join-Path $svc.Dir "node_modules"))) {
            Write-Warn2 "$($svc.Name): node_modules missing - run 'npm install' in $($svc.Dir)"
        }
    }

    foreach ($svc in $services) {
        Start-Process -FilePath "cmd.exe" -ArgumentList @("/k", "npm run dev") -WorkingDirectory $svc.Dir
    }

    if (Wait-ForHttp "http://localhost:5173" 60) {
        Write-Ok "citizen portal      http://localhost:5173"
    } else {
        Write-Warn2 "citizen portal did not answer yet - check its window"
    }
    if (Wait-ForHttp "http://localhost:5174" 60) {
        Write-Ok "analyst workstation http://localhost:5174"
    } else {
        Write-Warn2 "analyst workstation did not answer yet - check its window"
    }
}

# ---- done ------------------------------------------------------------------
Write-Host ""
Write-Host "KAUTILYA is up." -ForegroundColor Green
Write-Host "  Citizen portal        http://localhost:5173" -ForegroundColor White
Write-Host "  Analyst workstation   http://localhost:5174" -ForegroundColor White
Write-Host "  Administrator console http://localhost:5174/admin/accounts" -ForegroundColor White
Write-Host "  API health            http://127.0.0.1:8000/health" -ForegroundColor White
Write-Host "  API docs              http://127.0.0.1:8000/docs" -ForegroundColor White
Write-Host ""
