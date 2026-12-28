param(
    [Parameter(Mandatory = $true)]
    [string]$BaseModelPath,

    [Parameter(Mandatory = $true)]
    [string]$LlamaBinDir,

    [string]$OutDir = "F:\NexusOS\personal\models",

    [int]$Chunks = 64,

    [int]$GpuLayers = 99,

    [switch]$DryRun
)

$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$PyExe = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$ExportScript = Join-Path $RepoRoot "scripts\export_nexus_calib.py"
$CalibFile = Join-Path $OutDir "nexus_calib.txt"
$ImatrixFile = Join-Path $OutDir "qwen25_3b_nexus.imatrix"
$OutQ4KM = Join-Path $OutDir "qwen2.5-3b-instruct-nexus-Q4_K_M.gguf"
$OutIQ4XS = Join-Path $OutDir "qwen2.5-3b-instruct-nexus-IQ4_XS.gguf"

$ImatrixExe = Join-Path $LlamaBinDir "llama-imatrix.exe"
$QuantizeExe = Join-Path $LlamaBinDir "llama-quantize.exe"
$ReaScript = "F:\reverse engineering\rea\scripts\rea.mjs"

Write-Output "=== NexusOS Qwen imatrix & Quantization Pipeline ==="
Write-Output "BaseModel : $BaseModelPath"
Write-Output "OutDir    : $OutDir"
Write-Output "CalibFile : $CalibFile"
Write-Output "Imatrix   : $ImatrixFile"
Write-Output "Q4_K_M    : $OutQ4KM"
Write-Output "IQ4_XS    : $OutIQ4XS"

$Cmds = @(
    "& `"$PyExe`" `"$ExportScript`" --out `"$CalibFile`" --repeat 3",
    "& `"$ImatrixExe`" -m `"$BaseModelPath`" -f `"$CalibFile`" -o `"$ImatrixFile`" --chunks $Chunks -ngl $GpuLayers -c 1024",
    "& `"$QuantizeExe`" --imatrix `"$ImatrixFile`" `"$BaseModelPath`" `"$OutQ4KM`" Q4_K_M",
    "& `"$QuantizeExe`" --imatrix `"$ImatrixFile`" `"$BaseModelPath`" `"$OutIQ4XS`" IQ4_XS"
)

if (Test-Path $ReaScript) {
    $Cmds += "node `"$ReaScript`" inspect-model-artifact `"$OutQ4KM`" --hash header --detail summary --json"
    $Cmds += "node `"$ReaScript`" inspect-model-artifact `"$OutIQ4XS`" --hash header --detail summary --json"
}

if ($DryRun) {
    Write-Output "`n[DRY RUN] Planned commands:"
    $Cmds | ForEach-Object { Write-Output "  $_" }
    exit 0
}

if (-not (Test-Path $BaseModelPath)) { throw "Base model not found: $BaseModelPath" }
if (-not (Test-Path $ImatrixExe)) { throw "llama-imatrix.exe not found: $ImatrixExe" }
if (-not (Test-Path $QuantizeExe)) { throw "llama-quantize.exe not found: $QuantizeExe" }

New-Item -ItemType Directory -Force -Path $OutDir | Out-Null

foreach ($c in $Cmds) {
    Write-Output "`n>>> $c"
    Invoke-Expression $c
    if ($LASTEXITCODE -ne 0) {
        throw "Step failed with exit code ${LASTEXITCODE}: $c"
    }
}

Write-Output "`n=== Done. Next: run bench_qwen_nexus.py against both GGUFs ==="
