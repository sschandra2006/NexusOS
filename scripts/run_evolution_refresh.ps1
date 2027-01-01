$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$QueueFile = Join-Path $RepoRoot "personal\training\evolution_queue.jsonl"
$Threshold = 50

if (-not (Test-Path $QueueFile)) {
    Write-Host "[evolution] No evolution_queue.jsonl yet — nothing to refresh."
    exit 0
}
$Count = (Get-Content $QueueFile | Where-Object { $_.Trim().Length -gt 0 }).Count
Write-Host "[evolution] Pending redacted correction pairs: $Count (threshold=$Threshold)"
if ($Count -lt $Threshold) {
    Write-Host "[evolution] Below threshold — skipping LoRA refresh."
    exit 0
}

Write-Host "[evolution] Threshold reached. Ready to merge redacted pairs into action-router dataset and run champion-challenger refresh."
Write-Host "[evolution] Invoke scripts\run_action_router_1_5b.ps1 after rebuilding dataset; auto-gate promotes ONLY if challenger beats champion."
