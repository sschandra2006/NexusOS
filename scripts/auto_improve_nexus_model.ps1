param(
    [switch]$SkipBaseline
)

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

function Safe-OllamaStop {
    param([string]$Tag)
    $prev = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try { & ollama stop $Tag *> $null } catch {}
    $ErrorActionPreference = $prev
}

function Eval-And-Promote {
    param([string]$Name, [string]$Tag, [int]$MaxVramMib = 2048)
    $OutP = Join-Path $LogDir "bench_${Name}_personal.json"
    $OutL = Join-Path $LogDir "bench_${Name}_legacy.json"
    Write-Host "=== Evaluating $Tag on ALL 74 personal + 50 legacy cases ==="
    & $ApiPy $BenchScript --provider ollama --model $Tag --dataset $PersonalEval --max-cases 0 --out $OutP
    if ($LASTEXITCODE -ne 0) { Write-Warning "Personal eval failed for $Tag"; return }
    & $ApiPy $BenchScript --provider ollama --model $Tag --dataset $LegacyEval --max-cases 0 --out $OutL
    if ($LASTEXITCODE -ne 0) { Write-Warning "Legacy eval failed for $Tag"; return }
    & $ApiPy $ScoreScript --name $Name --ollama-tag $Tag --reports $OutP $OutL --leaderboard $Leaderboard --max-vram-mib $MaxVramMib
    if ($LASTEXITCODE -eq 0) {
        Write-Host "=== PROMOTED $Tag -> nexus-personal:latest ==="
        & ollama cp $Tag nexus-personal:latest
        if ($LASTEXITCODE -ne 0) { throw "ollama cp failed for $Tag" }
    } else {
        Write-Host "=== KEPT previous champion ($Tag missed accuracy/VRAM/safety gate) ==="
    }
}

$FreeVram = [int]((nvidia-smi --query-gpu=memory.free --format=csv,noheader,nounits | Select-Object -First 1).Trim())
Write-Host "[preflight] Free GPU VRAM: $FreeVram MiB"
if ($FreeVram -lt 3200) {
    throw "Only $FreeVram MiB VRAM free (< 3200 MiB). Unload models or restart first."
}

Write-Host "=== Step 0: Building Round-2 Qwen2.5-native <tool_call> dataset ==="
& $ApiPy (Join-Path $PSScriptRoot "build_nexus_personal_dataset.py")
if ($LASTEXITCODE -ne 0) { throw "build_nexus_personal_dataset.py failed" }

if (-not $SkipBaseline) {
    Eval-And-Promote -Name "baseline_qwen25_3b" -Tag "qwen2.5:3b" -MaxVramMib 2200
}

# Round 2: Half-VRAM Qwen2.5-1.5B-Instruct (3 epochs, native <tool_call> format, balanced youtube_graph/safety)
Write-Host "=== Round 2: Training Qwen2.5-1.5B-Instruct (3 epochs, QLoRA 4-bit, save_only_model=True) ==="
Safe-OllamaStop "qwen2.5:3b"
Safe-OllamaStop "nexus-personal:1.5b"
Safe-OllamaStop "nexus-personal:1.5b-r2"
Start-Sleep -Seconds 3

$DirR2 = Join-Path $RepoRoot "personal\models\nexus_personal_1_5b_r2"
$GgufR2 = Join-Path $RepoRoot "personal\models\nexus-personal-1.5b-r2-Q4_K_M.gguf"
& $TrainPy -u $TrainScript --preset 1.5b --dataset $Dataset --epochs 3 --lr 2e-4 --max-gpu-temp-c 80 --merge --out-dir $DirR2
if ($LASTEXITCODE -ne 0) { throw "Round 2 training failed" }

& $ExportScript -MergedDir (Join-Path $DirR2 "merged") -GgufOut $GgufR2 -OllamaTag "nexus-personal:1.5b-r2" -QuantType "Q4_K_M"
if ($LASTEXITCODE -ne 0) { throw "Round 2 export failed" }

Eval-And-Promote -Name "nexus_1_5b_r2" -Tag "nexus-personal:1.5b-r2" -MaxVramMib 2048

Write-Host "=== DONE! Leaderboard ==="
if (Test-Path $Leaderboard) { Get-Content $Leaderboard }
