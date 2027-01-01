param(
    [string]$MergedDir = "F:\NexusOS\personal\models\nexus_personal_1_5b_r2\merged",
    [string]$GgufOut = "F:\NexusOS\personal\models\nexus-personal-1.5b-r2-Q4_K_M.gguf",
    [string]$OllamaTag = "nexus-personal:1.5b-r2",
    [string]$QuantType = "Q4_K_M",
    [string]$LlamaCppDir = "F:\NexusOS\vendor\llama.cpp",
    [string]$ConvertDir = "F:\NexusOS\vendor\llama.cpp-convert"
)

$ErrorActionPreference = "Stop"

if (-not (Test-Path $MergedDir)) {
    throw "Merged HF model directory not found: $MergedDir"
}

$RepoRoot = Split-Path -Parent $PSScriptRoot
$TrainPy = Join-Path $RepoRoot ".venv-train\Scripts\python.exe"
if (-not (Test-Path $TrainPy)) { $TrainPy = "python" }
$F16Gguf = [System.IO.Path]::ChangeExtension($GgufOut, ".f16.gguf")
$Modelfile = Join-Path (Split-Path -Parent $GgufOut) ("Modelfile." + ($OllamaTag -replace '[:/\\]','-'))

$ConvertPy = Join-Path $ConvertDir "convert_hf_to_gguf.py"
$QuantExe = Join-Path $LlamaCppDir "llama-quantize.exe"

if (-not (Test-Path $ConvertPy)) {
    throw "convert_hf_to_gguf.py not found at: $ConvertPy"
}
if (-not (Test-Path $QuantExe)) {
    throw "llama-quantize.exe not found at: $QuantExe (refusing to silently register unquantized F16 as $QuantType)"
}

Write-Host "[1/3] Converting HF safetensors -> F16 GGUF..."
& $TrainPy $ConvertPy $MergedDir --outfile $F16Gguf --outtype f16
if ($LASTEXITCODE -ne 0) { throw "convert_hf_to_gguf.py failed" }

Write-Host "[2/3] Quantizing F16 -> $QuantType..."
& $QuantExe $F16Gguf $GgufOut $QuantType
if ($LASTEXITCODE -ne 0) { throw "llama-quantize failed" }
Remove-Item -Force $F16Gguf -ErrorAction SilentlyContinue

Write-Host "[3/3] Writing BOM-free Modelfile (with native Qwen2.5 <tool_call> template) and registering '$OllamaTag'..."
$AbsGguf = (Resolve-Path $GgufOut).Path
$ModelfileContent = @"
FROM $AbsGguf
TEMPLATE """{{- if .Messages }}
{{- if or .System .Tools }}<|im_start|>system
{{- if .System }}
{{ .System }}
{{- end }}
{{- if .Tools }}

# Tools

You may call one or more functions to assist with the user query.

You are provided with function signatures within <tools></tools> XML tags:
<tools>
{{- range .Tools }}
{"type": "function", "function": {{ .Function }}}
{{- end }}
</tools>

For each function call, return a json object with function name and arguments within <tool_call></tool_call> XML tags:
<tool_call>
{"name": <function-name>, "arguments": <args-json-object>}
</tool_call>
{{- end }}<|im_end|>
{{ end }}
{{- range `$i, `$_ := .Messages }}
{{- `$last := eq (len (slice `$.Messages `$i)) 1 -}}
{{- if eq .Role "user" }}<|im_start|>user
{{ .Content }}<|im_end|>
{{ else if eq .Role "assistant" }}<|im_start|>assistant
{{ if .Content }}{{ .Content }}
{{- else if .ToolCalls }}<tool_call>
{{ range .ToolCalls }}{"name": "{{ .Function.Name }}", "arguments": {{ .Function.Arguments }}}
{{ end }}</tool_call>
{{- end }}{{ if not `$last }}<|im_end|>
{{ end }}
{{- else if eq .Role "tool" }}<|im_start|>user
<tool_response>
{{ .Content }}
</tool_response><|im_end|>
{{ end }}
{{- if and (ne .Role "assistant") `$last }}<|im_start|>assistant
{{ end }}
{{- end }}
{{- else }}
{{- if .System }}<|im_start|>system
{{ .System }}<|im_end|>
{{ end }}{{ if .Prompt }}<|im_start|>user
{{ .Prompt }}<|im_end|>
{{ end }}<|im_start|>assistant
{{ end }}{{ .Response }}{{ if .Response }}<|im_end|>{{ end }}"""
PARAMETER temperature 0.0
PARAMETER num_ctx 2048
PARAMETER stop "<|im_end|>"
SYSTEM """You are NEXUS, the user's calm, direct local-first personal AI assistant. No fluff, no robotic phrasing. Stay honest, never invent facts, and always ask approval before sending external messages or performing destructive actions."""
"@

# Write UTF-8 WITHOUT BOM (PowerShell 5.1 Set-Content -Encoding UTF8 adds a BOM that breaks Ollama!)
[System.IO.File]::WriteAllText($Modelfile, $ModelfileContent, [System.Text.UTF8Encoding]::new($false))

ollama create $OllamaTag -f $Modelfile
if ($LASTEXITCODE -ne 0) { throw "ollama create failed" }

Write-Host "OK: Registered $OllamaTag in Ollama from $GgufOut"
