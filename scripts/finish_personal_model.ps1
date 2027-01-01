param(
    [string]$AdapterDir = "F:\NexusOS\personal\models\nexus_personal_1_5b\checkpoints\checkpoint-73",
    [string]$BaseModel = "Qwen/Qwen2.5-1.5B-Instruct",
    [string]$MergedDir = "F:\NexusOS\personal\models\nexus_personal_1_5b\merged",
    [string]$OllamaTag = "nexus-personal:1.5b",
    [string]$QuantType = "q4_K_M",
    [switch]$SkipBench
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
$ApiPy = Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"

if (-not (Test-Path (Join-Path $AdapterDir "adapter_model.safetensors"))) {
    throw "Saved LoRA adapter not found at: $AdapterDir"
}

Write-Host "[1/3] Merging saved LoRA adapter into FP16 safetensors on CPU..."
$MergeCode = @"
import pathlib, torch
from peft import PeftModel
from transformers import AutoModelForCausalLM, AutoTokenizer
base_model = r'$BaseModel'
adapter_dir = r'$AdapterDir'
merged_dir = pathlib.Path(r'$MergedDir')
merged_dir.mkdir(parents=True, exist_ok=True)
tok = AutoTokenizer.from_pretrained(base_model)
base = AutoModelForCausalLM.from_pretrained(base_model, torch_dtype=torch.float16, device_map='cpu', low_cpu_mem_usage=True)
model = PeftModel.from_pretrained(base, adapter_dir).merge_and_unload()
model.save_pretrained(str(merged_dir), safe_serialization=True, max_shard_size='2GB')
tok.save_pretrained(str(merged_dir))
print('Merged OK ->', merged_dir)
"@
& $TrainPy -c $MergeCode
if ($LASTEXITCODE -ne 0) { throw "CPU merge failed" }

Write-Host "[2/3] Exporting & quantizing into Ollama ($OllamaTag, $QuantType)..."
$GgufOut = Join-Path (Split-Path -Parent $MergedDir) ("..\" + ($OllamaTag -replace '[:/\\]','-') + "-$QuantType.gguf")
& (Join-Path $PSScriptRoot "export_nexus_to_ollama.ps1") -MergedDir $MergedDir -GgufOut $GgufOut -OllamaTag $OllamaTag -QuantType $QuantType
if ($LASTEXITCODE -ne 0) { throw "Ollama export failed" }

if (-not $SkipBench) {
    Write-Host "[3/3] Benchmarking $OllamaTag on disjoint 74-case held-out eval..."
    & $ApiPy (Join-Path $PSScriptRoot "bench_qwen_nexus.py") `
        --provider ollama `
        --model $OllamaTag `
        --dataset (Join-Path $RepoRoot "personal\training\nexus_personal_eval.json") `
        --out (Join-Path $RepoRoot "personal\logs\bench_nexus_personal_1_5b.json")
}
