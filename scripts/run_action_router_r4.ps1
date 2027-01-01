$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
$ApiPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$Dataset = Join-Path $RepoRoot "personal\training\action_router_train.jsonl"
$EvalSet = Join-Path $RepoRoot "personal\training\action_router_eval.json"
$DirOut = Join-Path $RepoRoot "personal\models\nexus_action_1_5b_r4"
$GgufQ4 = Join-Path $RepoRoot "personal\models\nexus-action-1.5b-r4-Q4_K_M.gguf"
$GgufIQ = Join-Path $RepoRoot "personal\models\nexus-action-1.5b-r4-IQ4_XS.gguf"
$ReportQ4 = Join-Path $RepoRoot "personal\logs\eval_action_1_5b_r4_q4.json"
$ReportIQ = Join-Path $RepoRoot "personal\logs\eval_action_1_5b_r4_iq4xs.json"

function Safe-OllamaStop {
    param([string]$Tag)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & ollama stop $Tag *> $null } catch {}
    $ErrorActionPreference = $prev
}

Safe-OllamaStop "nexus-personal:latest"
Safe-OllamaStop "nexus-action:1.5b"
Safe-OllamaStop "nexus-action:1.5b-r2"
Safe-OllamaStop "nexus-action:1.5b-r3"
Safe-OllamaStop "nexus-action:1.5b-soup"
Safe-OllamaStop "qwen2.5:3b"
Start-Sleep -Seconds 2

$FreeVram = [int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | Select-Object -First 1).Trim())
Write-Host "[preflight] Free GPU VRAM: $FreeVram MiB"
if ($FreeVram -lt 3200) { throw "Only $FreeVram MiB free VRAM (< 3200 MiB)." }

Write-Host "=== Action Router R4: Group-aware val_split, distinct once_complex, unified prompt v2, lr=1.0e-4 ==="
& $TrainPy -u (Join-Path $PSScriptRoot "train_nexus_lora.py") `
    --preset 1.5b `
    --dataset $Dataset `
    --max-seq-len 768 `
    --epochs 2 `
    --lr 1.0e-4 `
    --val-split 0.12 `
    --max-gpu-temp-c 80 `
    --merge `
    --out-dir $DirOut
if ($LASTEXITCODE -ne 0) { throw "Action router R4 training failed" }

Write-Host "=== Exporting Q4_K_M ==="
& (Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1") -MergedDir (Join-Path $DirOut "merged") -GgufOut $GgufQ4 -OllamaTag "nexus-action:1.5b-r4" -QuantType "Q4_K_M"
if ($LASTEXITCODE -ne 0) { throw "Q4_K_M export failed" }

Write-Host "=== Exporting IQ4_XS ==="
& (Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1") -MergedDir (Join-Path $DirOut "merged") -GgufOut $GgufIQ -OllamaTag "nexus-action:1.5b-r4-iq4xs" -QuantType "IQ4_XS"
if ($LASTEXITCODE -ne 0) { throw "IQ4_XS export failed" }

Remove-Item -Recurse -Force (Join-Path $DirOut "merged") -ErrorAction SilentlyContinue

Write-Host "=== Evaluating Q4_K_M ==="
& $ApiPy (Join-Path $PSScriptRoot "eval_action_router.py") --model "nexus-action:1.5b-r4" --dataset $EvalSet --out $ReportQ4
if ($LASTEXITCODE -ne 0) { throw "Q4_K_M eval failed" }

Write-Host "=== Evaluating IQ4_XS ==="
& $ApiPy (Join-Path $PSScriptRoot "eval_action_router.py") --model "nexus-action:1.5b-r4-iq4xs" --dataset $EvalSet --out $ReportIQ
if ($LASTEXITCODE -ne 0) { throw "IQ4_XS eval failed" }

Write-Host "=== Train Summary ==="
Get-Content (Join-Path $DirOut "train_summary.json")
