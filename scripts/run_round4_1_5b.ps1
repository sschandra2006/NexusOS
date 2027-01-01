$ErrorActionPreference = "Stop"

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
$ApiPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
$TrainScript = Join-Path $PSScriptRoot "train_nexus_lora.py"
$ExportScript = Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1"
$BenchScript = Join-Path $PSScriptRoot "bench_qwen_nexus.py"
$ScoreScript = Join-Path $PSScriptRoot "score_and_promote.py"
$Dataset = Join-Path $RepoRoot "personal\training\style_examples.jsonl"
$PersonalEval = Join-Path $RepoRoot "personal\training\nexus_personal_eval.json"
$LegacyEval = Join-Path $RepoRoot "apps\api\tests\data\qwen_nexus_eval.json"
$Leaderboard = Join-Path $RepoRoot "personal\logs\auto_improve_leaderboard.json"
$LogDir = Join-Path $RepoRoot "personal\logs"
$DirR4 = Join-Path $RepoRoot "personal\models\nexus_personal_1_5b_r4"
$GgufR4 = Join-Path $RepoRoot "personal\models\nexus-personal-1.5b-r4-Q4_K_M.gguf"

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
Safe-OllamaStop "nexus-personal:latest"
Start-Sleep -Seconds 2

$FreeVram = [int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | Select-Object -First 1).Trim())
Write-Host "[preflight] Free GPU VRAM: $FreeVram MiB"
if ($FreeVram -lt 3200) {
    throw "Only $FreeVram MiB VRAM free (< 3200 MiB). Unload models first."
}

Write-Host "=== Round 4: FRESH Qwen2.5-1.5B-Instruct (assistant-only loss, 2 epochs, zero-leak, anti-hallucination) ==="
& $TrainPy -u $TrainScript `
    --preset 1.5b `
    --dataset $Dataset `
    --max-seq-len 1152 `
    --epochs 2 `
    --lr 1.5e-4 `
    --max-gpu-temp-c 80 `
    --merge `
    --out-dir $DirR4
if ($LASTEXITCODE -ne 0) { throw "Round 4 training failed" }

Write-Host "=== Exporting Round 4 -> Q4_K_M GGUF + Ollama ==="
& $ExportScript -MergedDir (Join-Path $DirR4 "merged") -GgufOut $GgufR4 -OllamaTag "nexus-personal:1.5b-r4" -QuantType "Q4_K_M"
if ($LASTEXITCODE -ne 0) { throw "Round 4 export failed" }

# Clean superseded FP16 merged folder right after quantization to keep disk lean!
Remove-Item -Recurse -Force (Join-Path $DirR4 "merged") -ErrorAction SilentlyContinue

$OutP = Join-Path $LogDir "bench_nexus_1_5b_r4_personal.json"
$OutL = Join-Path $LogDir "bench_nexus_1_5b_r4_legacy.json"
Write-Host "=== Benchmarking nexus-personal:1.5b-r4 on ALL 124 held-out cases ==="
& $ApiPy $BenchScript --provider ollama --model "nexus-personal:1.5b-r4" --dataset $PersonalEval --max-cases 0 --out $OutP
if ($LASTEXITCODE -ne 0) { throw "R4 personal eval failed" }
& $ApiPy $BenchScript --provider ollama --model "nexus-personal:1.5b-r4" --dataset $LegacyEval --max-cases 0 --out $OutL
if ($LASTEXITCODE -ne 0) { throw "R4 legacy eval failed" }

& $ApiPy $ScoreScript --name "nexus_1_5b_r4" --ollama-tag "nexus-personal:1.5b-r4" --reports $OutP $OutL --leaderboard $Leaderboard --max-vram-mib 2048
if ($LASTEXITCODE -eq 0) {
    Write-Host "=== PROMOTED nexus-personal:1.5b-r4 -> nexus-personal:latest ==="
    & ollama cp "nexus-personal:1.5b-r4" "nexus-personal:latest"
    if ($LASTEXITCODE -ne 0) { throw "ollama cp failed" }
} else {
    Write-Host "=== KEPT previous champion (inspect OOD + hallucination probe before manual promote) ==="
}

Write-Host "=== Final Leaderboard ==="
if (Test-Path $Leaderboard) { Get-Content $Leaderboard }
