$ErrorActionPreference = "Stop"

Write-Host "Verifying NexusOS Git privacy rules..." -ForegroundColor Cyan

# Ensure we are inside F:\NexusOS git repo (not parent F:\.git)
$gitRoot = (git -C $PSScriptRoot\.. rev-parse --show-toplevel).Trim()
$expectedRoot = (Resolve-Path "$PSScriptRoot\..").Path -replace '\\', '/'
if ($gitRoot -ne $expectedRoot) {
    Write-Error "Git root mismatch! Expected '$expectedRoot' but got '$gitRoot'."
    exit 1
}

# Ensure personal/ is ignored
$ignoreCheck = git -C $PSScriptRoot\.. check-ignore -v personal/
if ($LASTEXITCODE -ne 0) {
    Write-Error "CRITICAL: 'personal/' is NOT ignored by .gitignore!"
    exit 1
}
Write-Host "OK: personal/ is ignored -> $ignoreCheck" -ForegroundColor Green

# Ensure zero tracked files exist under personal/
$trackedPersonal = git -C $PSScriptRoot\.. ls-files personal/
if ($trackedPersonal) {
    Write-Error "CRITICAL: Tracked files found inside personal/: $trackedPersonal"
    exit 1
}
Write-Host "OK: Zero tracked files in personal/" -ForegroundColor Green

# Ensure zero tracked .env or secret files
$trackedSecrets = git -C $PSScriptRoot\.. ls-files | Where-Object {
    $_ -match '(^|/)(\.env(\.|$)|.*\.enc$|.*\.key$|.*\.pem$|.*\.db$|.*\.sqlite)' -and $_ -ne '.env.example'
}
if ($trackedSecrets) {
    Write-Error "CRITICAL: Secret or database files are tracked in git: $trackedSecrets"
    exit 1
}
Write-Host "OK: Zero secret or database files tracked in git." -ForegroundColor Green
