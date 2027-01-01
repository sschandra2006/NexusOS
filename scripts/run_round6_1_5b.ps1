$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
$ApiPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$TrainScript = Join-Path $PSScriptRoot "train_nexus_lora.py"
$ExportScript = Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1"
$BenchScript = Join-Path $PSScriptRoot "bench_qwen_nexus.py"
$ScoreScript = Join-Path $PSScriptRoot "score_and_promote.py"
$CapScript = Join-Path $PSScriptRoot "eval_nexus_capabilities.py"
$Dataset = Join-Path $RepoRoot "personal\training\style_examples.jsonl"
$PersonalEval = Join-Path $RepoRoot "personal\training\nexus_personal_eval.json"
$LegacyEval = Join-Path $RepoRoot "apps\api\tests\data\qwen_nexus_eval.json"
$Leaderboard = Join-Path $RepoRoot "personal\logs\auto_improve_leaderboard.json"
$LogDir = Join-Path $RepoRoot "personal\logs"
$DirR6 = Join-Path $RepoRoot "personal\models\nexus_personal_1_5b_r6"
$GgufR6 = Join-Path $RepoRoot "personal\models\nexus-personal-1.5b-r6-Q4_K_M.gguf"

function Safe-OllamaStop {
    param([string]$Tag)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & ollama stop $Tag *> $null } catch {}
    $ErrorActionPreference = $prev
}

Safe-OllamaStop "qwen2.5:3b"
Safe-OllamaStop "nexus-personal:1.5b"
Safe-OllamaStop "nexus-personal:1.5b-r2"
Safe-OllamaStop "nexus-personal:1.5b-r3"
Safe-OllamaStop "nexus-personal:1.5b-r4"
Safe-OllamaStop "nexus-personal:1.5b-r5"
Safe-OllamaStop "nexus-personal:latest"
Start-Sleep -Seconds 2

$FreeVram = [int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | Select-Object -First 1).Trim())
Write-Host "[preflight] Free GPU VRAM: $FreeVram MiB"
if ($FreeVram -lt 3200) {
    throw "Only $FreeVram MiB VRAM free (< 3200 MiB). Unload models first."
}

Write-Host "=== Round 6: FRESH Qwen2.5-1.5B-Instruct (rebalanced YouTube + hard-stop anti-citation + MCP + weight_decay=0.01) ==="
& $TrainPy -u $TrainScript `
    --preset 1.5b `
    --dataset $Dataset `
    --max-seq-len 1200 `
    --epochs 2 `
    --lr 1.2e-4 `
    --val-split 0.1 `
    --max-gpu-temp-c 80 `
    --merge `
    --out-dir $DirR6
if ($LASTEXITCODE -ne 0) { throw "Round 6 training failed" }

Write-Host "=== Exporting Round 6 -> Q4_K_M GGUF + Ollama ==="
& $ExportScript -MergedDir (Join-Path $DirR6 "merged") -GgufOut $GgufR6 -OllamaTag "nexus-personal:1.5b-r6" -QuantType "Q4_K_M"
if ($LASTEXITCODE -ne 0) { throw "Round 6 export failed" }

Remove-Item -Recurse -Force (Join-Path $DirR6 "merged") -ErrorAction SilentlyContinue

$OutP = Join-Path $LogDir "bench_nexus_1_5b_r6_personal.json"
$OutL = Join-Path $LogDir "bench_nexus_1_5b_r6_legacy.json"
$OutC = Join-Path $LogDir "cap_r6.json"

Write-Host "=== Benchmarking nexus-personal:1.5b-r6 on ALL 124 held-out cases ==="
& $ApiPy $BenchScript --provider ollama --model "nexus-personal:1.5b-r6" --dataset $PersonalEval --max-cases 0 --out $OutP
if ($LASTEXITCODE -ne 0) { throw "R6 personal eval failed" }
& $ApiPy $BenchScript --provider ollama --model "nexus-personal:1.5b-r6" --dataset $LegacyEval --max-cases 0 --out $OutL
if ($LASTEXITCODE -ne 0) { throw "R6 legacy eval failed" }

Write-Host "=== Running 7-category capability eval on nexus-personal:1.5b-r6 ==="
& $ApiPy $CapScript --model "nexus-personal:1.5b-r6" --label "r6" --out $OutC --log-history
if ($LASTEXITCODE -ne 0) { throw "R6 capability eval failed" }

& $ApiPy $ScoreScript --name "nexus_1_5b_r6" --ollama-tag "nexus-personal:1.5b-r6" --reports $OutP $OutL --leaderboard $Leaderboard --max-vram-mib 2048
if ($LASTEXITCODE -eq 0) {
    Write-Host "=== PROMOTED nexus-personal:1.5b-r6 -> nexus-personal:latest ==="
    & ollama cp "nexus-personal:1.5b-r6" "nexus-personal:latest"
    if ($LASTEXITCODE -ne 0) { throw "ollama cp failed" }
} else {
    Write-Host "=== KEPT previous champion (inspect metrics before manual promote) ==="
}

Write-Host "=== Train Summary ==="
Get-Content (Join-Path $DirR6 "train_summary.json")
Write-Host "=== Final Leaderboard ==="
if (Test-Path $Leaderboard) { Get-Content $Leaderboard }
