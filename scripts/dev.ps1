$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
$apiDir = Join-Path $repoRoot "apps\api"
$webDir = Join-Path $repoRoot "apps\web"

Write-Host "Starting NexusOS API (http://127.0.0.1:8000) and Web UI (http://localhost:5173)..." -ForegroundColor Cyan

$apiProc = Start-Process -FilePath "powershell" -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$apiDir'; if (Test-Path '.venv\Scripts\Activate.ps1') { .\.venv\Scripts\Activate.ps1 }; uvicorn app.main:app --reload --port 8000"
) -PassThru

$webProc = Start-Process -FilePath "powershell" -ArgumentList @(
    "-NoExit", "-Command",
    "Set-Location '$webDir'; npm run dev"
) -PassThru

Write-Host "API PID: $($apiProc.Id) | Web PID: $($webProc.Id)" -ForegroundColor Green
