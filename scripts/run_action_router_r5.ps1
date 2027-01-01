$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
$ApiPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$Dataset = Join-Path $RepoRoot "personal\training\action_router_train.jsonl"
$EvalSet = Join-Path $RepoRoot "personal\training\action_router_eval.json"
$DirOut = Join-Path $RepoRoot "personal\models\nexus_action_1_5b_r5"
$GgufQ4 = Join-Path $RepoRoot "personal\models\nexus-action-1.5b-r5-Q4_K_M.gguf"
$ReportQ4 = Join-Path $RepoRoot "personal\logs\eval_action_1_5b_r5_q4.json"

function Safe-OllamaStop {
    param([string]$Tag)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & ollama stop $Tag *> $null } catch {}
    $ErrorActionPreference = $prev
}

Write-Host "=== Step 1: Rebuild zero-leak R5 dataset ==="
& $ApiPy (Join-Path $PSScriptRoot "build_nexus_action_router_dataset.py")
if ($LASTEXITCODE -ne 0) { throw "R5 dataset build failed (leak or near-dupe gate tripped)." }

Safe-OllamaStop "nexus-action:1.5b-r4"
Safe-OllamaStop "nexus-action:1.5b-r5"
Safe-OllamaStop "qwen2.5:3b"
Start-Sleep -Seconds 2

$FreeVram = [int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | Select-Object -First 1).Trim())
Write-Host "[preflight] Free GPU VRAM: $FreeVram MiB"
if ($FreeVram -lt 3200) { throw "Only $FreeVram MiB free VRAM (< 3200 MiB)." }

Write-Host "=== Step 2: Action Router R5b (Q4_K_M, zero-leak split, 3 epochs, lr=1.2e-4) ==="
& $TrainPy -u (Join-Path $PSScriptRoot "train_nexus_lora.py") `
    --preset 1.5b `
    --dataset $Dataset `
    --max-seq-len 768 `
    --epochs 3 `
    --lr 1.2e-4 `
    --val-split 0.12 `
    --max-gpu-temp-c 80 `
    --merge `
    --out-dir $DirOut
if ($LASTEXITCODE -ne 0) { throw "Action router R5 training failed" }

Write-Host "=== Step 3: Export Q4_K_M ==="
& (Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1") -MergedDir (Join-Path $DirOut "merged") -GgufOut $GgufQ4 -OllamaTag "nexus-action:1.5b-r5" -QuantType "Q4_K_M"
if ($LASTEXITCODE -ne 0) { throw "Q4_K_M export failed" }

Remove-Item -Recurse -Force (Join-Path $DirOut "merged") -ErrorAction SilentlyContinue
Remove-Item -Recurse -Force (Join-Path $DirOut "checkpoints") -ErrorAction SilentlyContinue

Write-Host "=== Step 4: Evaluate Q4_K_M on disjoint 46-case eval ==="
& $ApiPy (Join-Path $PSScriptRoot "eval_action_router.py") --model "nexus-action:1.5b-r5" --dataset $EvalSet --out $ReportQ4
if ($LASTEXITCODE -ne 0) { throw "Q4_K_M eval failed" }

Write-Host "=== Train Summary ==="
Get-Content (Join-Path $DirOut "train_summary.json")
