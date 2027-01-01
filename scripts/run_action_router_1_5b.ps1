$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
$ApiPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$Dataset = Join-Path $RepoRoot "personal\training\action_router_train.jsonl"
$EvalSet = Join-Path $RepoRoot "personal\training\action_router_eval.json"
$DirOut = Join-Path $RepoRoot "personal\models\nexus_action_1_5b_r3"
$GgufQ4 = Join-Path $RepoRoot "personal\models\nexus-action-1.5b-r3-Q4_K_M.gguf"
$ReportQ4 = Join-Path $RepoRoot "personal\logs\eval_action_1_5b_r3_q4.json"

function Safe-OllamaStop {
    param([string]$Tag)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & ollama stop $Tag *> $null } catch {}
    $ErrorActionPreference = $prev
}

Safe-OllamaStop "nexus-personal:latest"
Safe-OllamaStop "nexus-personal:1.5b-soup3"
Safe-OllamaStop "nexus-action:1.5b"
Safe-OllamaStop "nexus-action:1.5b-r2"
Safe-OllamaStop "qwen2.5:3b"
Start-Sleep -Seconds 2

$FreeVram = [int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | Select-Object -First 1).Trim())
Write-Host "[preflight] Free GPU VRAM: $FreeVram MiB"
if ($FreeVram -lt 3200) { throw "Only $FreeVram MiB free VRAM (< 3200 MiB)." }

Write-Host "=== Training Pure English Action Router 1.5B (delegate | once | watch, 0 essays) ==="
& $TrainPy -u (Join-Path $PSScriptRoot "train_nexus_lora.py") `
    --preset 1.5b `
    --dataset $Dataset `
    --max-seq-len 768 `
    --epochs 2 `
    --lr 1.6e-4 `
    --val-split 0.1 `
    --max-gpu-temp-c 80 `
    --merge `
    --out-dir $DirOut
if ($LASTEXITCODE -ne 0) { throw "Action router training failed" }

Write-Host "=== Exporting Q4_K_M GGUF + Ollama tag 'nexus-action:1.5b' ==="
& (Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1") -MergedDir (Join-Path $DirOut "merged") -GgufOut $GgufQ4 -OllamaTag "nexus-action:1.5b-r3" -QuantType "Q4_K_M"
if ($LASTEXITCODE -ne 0) { throw "Export failed" }
Remove-Item -Recurse -Force (Join-Path $DirOut "merged") -ErrorAction SilentlyContinue

Write-Host "=== Evaluating nexus-action:1.5b-r3 on disjoint action/delegate/watch/safety suite ==="
& $ApiPy (Join-Path $PSScriptRoot "eval_action_router.py") --model "nexus-action:1.5b-r3" --dataset $EvalSet --out $ReportQ4
if ($LASTEXITCODE -ne 0) { throw "Eval failed" }

Write-Host "=== Train Summary ==="
Get-Content (Join-Path $DirOut "train_summary.json")
