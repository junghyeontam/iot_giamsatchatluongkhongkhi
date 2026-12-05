<#
.SYNOPSIS
  One-click startup script for AirGuard IoT (SQL Server check + Mosquitto Docker + FastAPI Backend/Dashboard).
.EXAMPLE
  .\start_airguard.ps1
#>

$ErrorActionPreference = "Stop"
$Root = Split-Path -Parent $MyInvocation.MyCommand.Path

Write-Host "=== AirGuard IoT Launcher ===" -ForegroundColor Cyan

# 1. Check SQL Server
$sqlSvc = Get-Service -Name "MSSQLSERVER" -ErrorAction SilentlyContinue
if ($sqlSvc -and $sqlSvc.Status -ne "Running") {
    Write-Host "[1/3] Starting MSSQLSERVER..." -ForegroundColor Yellow
    Start-Service -Name "MSSQLSERVER"
} elseif ($sqlSvc) {
    Write-Host "[1/3] SQL Server (MSSQLSERVER): Running" -ForegroundColor Green
} else {
    Write-Host "[1/3] Warning: MSSQLSERVER service not found (using configured AIRGUARD_DB_CONN)." -ForegroundColor Yellow
}

# 2. Start Mosquitto MQTT broker via Docker if Docker Desktop is running
$dockerOk = $false
try {
    docker info *> $null
    if ($LASTEXITCODE -eq 0) { $dockerOk = $true }
} catch {
    $dockerOk = $false
}

if ($dockerOk) {
    $passwdFile = Join-Path $Root "mqtt\passwd"
    if (-not (Test-Path $passwdFile)) {
        Write-Host "[2/3] Creating default mqtt\passwd (users: backend, esp32-01)..." -ForegroundColor Yellow
        # Read MQTT_PASSWORD from backend/.env if available
        $mqttPass = "airguard123"
        $envPath = Join-Path $Root "backend\.env"
        if (Test-Path $envPath) {
            $line = Get-Content $envPath | Where-Object { $_ -match '^MQTT_PASSWORD=' } | Select-Object -First 1
            if ($line) {
                $val = ($line -split '=', 2)[1].Trim()
                if ($val -and $val -ne "CHANGE_ME") { $mqttPass = $val }
            }
        }
        New-Item -ItemType File -Path $passwdFile -Force | Out-Null
        docker run --rm -v "${Root}\mqtt:/mosquitto/config" eclipse-mosquitto:2 mosquitto_passwd -b /mosquitto/config/passwd backend $mqttPass | Out-Null
        docker run --rm -v "${Root}\mqtt:/mosquitto/config" eclipse-mosquitto:2 mosquitto_passwd -b /mosquitto/config/passwd esp32-01 $mqttPass | Out-Null
    }
    Write-Host "[2/3] Starting Mosquitto MQTT Broker (port 1883)..." -ForegroundColor Green
    Push-Location $Root
    docker compose up -d mosquitto
    Pop-Location
} else {
    Write-Host "[2/3] Docker Desktop chưa chạy — bỏ qua Mosquitto (bật Docker Desktop rồi chạy lại để MQTT = UP)." -ForegroundColor Yellow
}

# 3. Start FastAPI Backend + Dashboard
Write-Host "[3/3] Starting AirGuard Backend & Dashboard at http://localhost:8000 ..." -ForegroundColor Green
Push-Location (Join-Path $Root "backend")
.\.venv\Scripts\python.exe -m src.main
Pop-Location
