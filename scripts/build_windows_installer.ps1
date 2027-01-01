$ErrorActionPreference = "Stop"

# Build ONE single Brother-driver-style Windows installer: dist\NexusOS-Setup-<version>.exe
# Requires: Node/npm, Rust cargo, Python + PyInstaller, Inno Setup 6 (ISCC.exe)

$RepoRoot = Split-Path -Parent $PSScriptRoot
Set-Location $RepoRoot

Write-Host "=== 1/4 Building React desktop UI (apps/web) ==="
Push-Location (Join-Path $RepoRoot "apps\web")
npm ci
npm run build
Pop-Location

Write-Host "=== 2/4 Building native Rust helpers (release) ==="
foreach ($crate in @("nexus-policy", "nexus-desktop", "nexus-infer")) {
    cargo build --release --manifest-path (Join-Path $RepoRoot "crates\$crate\Cargo.toml")
    if ($LASTEXITCODE -ne 0) { throw "cargo build failed for $crate" }
}

Write-Host "=== 3/4 Bundling standalone NexusOS.exe via PyInstaller ==="
$PyExe = if (Test-Path (Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe")) {
    Join-Path $RepoRoot "apps\api\.venv\Scripts\python.exe"
} else {
    "python"
}
& $PyExe -m PyInstaller --noconfirm --clean (Join-Path $RepoRoot "installer\nexusos.spec")
if ($LASTEXITCODE -ne 0) { throw "PyInstaller build failed" }

Write-Host "=== 4/4 Compiling single-file setup .exe via Inno Setup ==="
$Iscc = Get-Command ISCC.exe -ErrorAction SilentlyContinue
$IsccPath = if ($Iscc) { $Iscc.Source } elseif (Test-Path "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe") {
    "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
} else {
    throw "Inno Setup 6 (ISCC.exe) not found. Install via: winget install JRSoftware.InnoSetup"
}
& $IsccPath (Join-Path $RepoRoot "installer\nexusos.iss")
if ($LASTEXITCODE -ne 0) { throw "Inno Setup compilation failed" }

$SetupExe = Get-ChildItem (Join-Path $RepoRoot "dist\NexusOS-Setup-*.exe") | Sort-Object LastWriteTime -Descending | Select-Object -First 1
$Hash = (Get-FileHash -Path $SetupExe.FullName -Algorithm SHA256).Hash.ToLower()
Write-Host "=== DONE ===" -ForegroundColor Green
Write-Host "Installer: $($SetupExe.FullName) ($([math]::Round($SetupExe.Length / 1MB, 1)) MB)"
Write-Host "SHA-256:   $Hash"
Set-Content -Path (Join-Path $RepoRoot "dist\SHA256SUMS.txt") -Value "$Hash  $($SetupExe.Name)" -Encoding ASCII
