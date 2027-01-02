$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
$apiDir = Join-Path $repoRoot "apps\api"
$webDir = Join-Path $repoRoot "apps\web"

$apiHost = if ($env:NEXUS_API_HOST) { $env:NEXUS_API_HOST } else { "127.0.0.1" }
$apiPort = if ($env:NEXUS_API_PORT) { $env:NEXUS_API_PORT } else { "8000" }
Write-Host "Starting NexusOS API (http://${apiHost}:${apiPort}) and Web UI (http://localhost:5173)..." -ForegroundColor Cyan

$apiProc = Start-Process -FilePath "powershell" -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$apiDir'; if (Test-Path '.venv\Scripts\Activate.ps1') { .\.venv\Scripts\Activate.ps1 }; uvicorn app.main:app --reload --host $apiHost --port $apiPort"
) -PassThru

$webProc = Start-Process -FilePath "powershell" -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$webDir'; npm run dev"
) -PassThru

Write-Host "API PID: $($apiProc.Id) | Web PID: $($webProc.Id)" -ForegroundColor Green
