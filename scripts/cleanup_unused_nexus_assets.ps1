param(
    [switch]$Execute,
    [switch]$IncludeGroupB,
    [string[]]$KeepVendor = @()
)

$ErrorActionPreference = "Stop"
$RepoRoot = Split-Path -Parent $PSScriptRoot
$HfHub = Join-Path $env:USERPROFILE ".cache\huggingface\hub"

function Get-TargetMB([string]$Path) {
    if (-not (Test-Path $Path)) { return 0.0 }
    $item = Get-Item $Path -Force
    if (-not $item.PSIsContainer) { return [math]::Round($item.Length / 1MB, 2) }
    $sum = (Get-ChildItem $Path -Recurse -File -Force -ErrorAction SilentlyContinue | Measure-Object -Property Length -Sum).Sum
    return [math]::Round($sum / 1MB, 2)
}

$Targets = New-Object System.Collections.Generic.List[PSObject]
function Add-Target([string]$Group, [string]$Label, [string]$Path) {
    if (Test-Path $Path) {
        $mb = Get-TargetMB $Path
        $Targets.Add([PSCustomObject]@{ Group = $Group; Label = $Label; Path = $Path; MB = $mb })
    }
}

# Group A: Safely unused HuggingFace caches (0 refs in NexusOS apps/)
foreach ($m in @(
    "models--stabilityai--sd-turbo",
    "models--SWivid--F5-TTS",
    "models--google--flan-t5-base",
    "models--camenduru--Wav2Lip",
    "models--charactr--vocos-mel-24khz",
    "models--pranalibose--flan-t5-base",
    "models--KwaiVGI--LivePortrait"
)) {
    Add-Target "A" "HF:$m" (Join-Path $HfHub $m)
}

# Group A: Redundant downloaded llama.cpp zips (already extracted)
foreach ($z in @(
    "llama-b13741-bin-win-cuda-12.4-x64.zip",
    "cudart-llama-bin-win-cuda-12.4-x64.zip"
)) {
    Add-Target "A" "Zip:$z" (Join-Path $RepoRoot "vendor\llama.cpp\$z")
}

# Group A: Unused cloned vendor reference repos
foreach ($v in @(
    "anti-slop","craft-anything","deskdive","diagram-design","graphify",
    "gsd-core","humanize-ui","humanizer","jarvis-orb","ponytail",
    "superpowers","taste-skill","voiceorbs"
)) {
    if ($KeepVendor -contains $v) { continue }
    Add-Target "A" "Vendor:$v" (Join-Path $RepoRoot "vendor\$v")
}

# Group A: Orphaned personal voice files (NOT mic_pos.json / mic_device.json!)
Add-Target "A" "Voice:nexus_ref.wav" (Join-Path $RepoRoot "personal\voice\nexus_ref.wav")
Add-Target "A" "Voice:voice.log" (Join-Path $RepoRoot "personal\logs\voice.log")
Get-ChildItem (Join-Path $RepoRoot "personal\voice\cache") -Filter "sapi_*.wav" -ErrorAction SilentlyContinue | ForEach-Object {
    Add-Target "A" "VoiceCache:$($_.Name)" $_.FullName
}

# Optional Group B (only when -IncludeGroupB passed)
if ($IncludeGroupB) {
    Add-Target "B" "Model:IQ4_XS.gguf" (Join-Path $RepoRoot "personal\models\qwen2.5-3b-instruct-nexus-IQ4_XS.gguf")
    Add-Target "B" "Vendor:llama.cpp" (Join-Path $RepoRoot "vendor\llama.cpp")
    Add-Target "B" "HF:faster-whisper-base" (Join-Path $HfHub "models--Systran--faster-whisper-base")
    Add-Target "B" "Log:bench_baseline_qwen3_4b.json" (Join-Path $RepoRoot "personal\logs\bench_baseline_qwen3_4b.json")
}

$TotalMB = [math]::Round(($Targets | Measure-Object -Property MB -Sum).Sum, 1)
Write-Output "=== NexusOS Unused-Asset Cleanup ($(if ($Execute) { 'EXECUTE' } else { 'DRY RUN' })) ==="
$Targets | Format-Table -AutoSize
Write-Output ("Total targeted: {0:N1} MB ({1:N2} GiB) + Ollama qwen3:4b (2,381.6 MB if present)" -f $TotalMB, ($TotalMB / 1024.0))

if (-not $Execute) {
    Write-Output "`n[DRY RUN] Zero files deleted. Re-run with -Execute after confirming targets."
    exit 0
}

foreach ($t in $Targets) {
    Remove-Item -Path $t.Path -Recurse -Force -ErrorAction Stop
    Write-Output "Deleted [$($t.Group)] $($t.Label) ($($t.MB) MB)"
}

if (Get-Command ollama -ErrorAction SilentlyContinue) {
    & ollama rm qwen3:4b 2>$null
}

# Verify MUST-KEEP Group C assets still exist
$MustKeep = @(
    (Join-Path $HfHub "models--Systran--faster-whisper-small.en"),
    (Join-Path $HfHub "models--sentence-transformers--all-MiniLM-L6-v2"),
    (Join-Path $RepoRoot "personal\db\nexus.db"),
    (Join-Path $RepoRoot "personal\secrets\master.key")
)
foreach ($mk in $MustKeep) {
    if (-not (Test-Path $mk)) { throw "SAFETY CHECK FAILED: Missing must-keep asset $mk" }
}
Write-Output "OK: All Group C must-keep assets verified intact."
