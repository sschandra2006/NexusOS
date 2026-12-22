$ErrorActionPreference = "Stop"

$repoRoot = (Resolve-Path "$PSScriptRoot\..").Path
$venvPy = Join-Path $repoRoot "apps\api\.venv\Scripts\python.exe"
$venvPyw = Join-Path $repoRoot "apps\api\.venv\Scripts\pythonw.exe"
$launcher = Join-Path $repoRoot "apps\desktop\nexus_app.pyw"
$iconPath = Join-Path $repoRoot "apps\desktop\nexus.ico"

# Generate crisp minimal obsidian/emerald/ice NEXUS .ico using Pillow
& $venvPy -c @"
from PIL import Image, ImageDraw
img = Image.new('RGBA', (256, 256), (11, 13, 16, 255))
d = ImageDraw.Draw(img)
d.rounded_rectangle([8, 8, 248, 248], radius=56, fill=(14, 18, 24, 255), outline=(56, 189, 248, 220), width=6)
d.ellipse([54, 54, 202, 202], outline=(56, 189, 248, 180), width=8)
d.ellipse([86, 86, 170, 170], fill=(16, 185, 129, 255))
d.ellipse([112, 112, 144, 144], fill=(244, 244, 245, 255))
img.save(r'$iconPath', format='ICO', sizes=[(16,16),(32,32),(48,48),(64,64),(128,128),(256,256)])
print('ICON_OK')
"@

$targetExe = if (Test-Path $venvPyw) { $venvPyw } else { $venvPy }
$shell = New-Object -ComObject WScript.Shell

$candidates = @()
$sysDesktop = [Environment]::GetFolderPath("Desktop")
if ($sysDesktop -and (Test-Path $sysDesktop)) {
    $candidates += (Join-Path $sysDesktop "NEXUS.lnk")
} else {
    $fallbackDesktop = Join-Path $env:USERPROFILE "Desktop"
    New-Item -ItemType Directory -Force -Path $fallbackDesktop | Out-Null
    $candidates += (Join-Path $fallbackDesktop "NEXUS.lnk")
}

$programsDir = [Environment]::GetFolderPath("Programs")
if (-not $programsDir -or -not (Test-Path $programsDir)) {
    $programsDir = Join-Path $env:APPDATA "Microsoft\Windows\Start Menu\Programs"
}
$startMenuDir = Join-Path $programsDir "NEXUS"
New-Item -ItemType Directory -Force -Path $startMenuDir | Out-Null
$candidates += (Join-Path $startMenuDir "NEXUS.lnk")

$savedAsciiLnk = $null
foreach ($lnkPath in $candidates) {
    try {
        $sc = $shell.CreateShortcut($lnkPath)
        $sc.TargetPath = $targetExe
        $sc.Arguments = "`"$launcher`""
        $sc.WorkingDirectory = $repoRoot
        $sc.IconLocation = "$iconPath,0"
        $sc.Hotkey = ""
        $sc.Description = "NEXUS — Local-First Personal AI Operating System (Alt+Space)"
        $sc.Save()
        if ($lnkPath -match '^[\x00-\x7F]+$') {
            $savedAsciiLnk = $lnkPath
        }
        Write-Host "CREATED: $lnkPath" -ForegroundColor Green
    } catch {
        Write-Host "WARN: Could not save $lnkPath via WScript.Shell -> $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# Fallback for Unicode Desktop paths (e.g. OneDrive folders with non-ASCII names)
$desktopLnk = $candidates[0]
if ($savedAsciiLnk -and $desktopLnk -notmatch '^[\x00-\x7F]+$') {
    try {
        Copy-Item -LiteralPath $savedAsciiLnk -Destination $desktopLnk -Force
        Write-Host "COPIED: $desktopLnk" -ForegroundColor Green
    } catch {
        Write-Host "WARN: Could not copy shortcut to $desktopLnk -> $($_.Exception.Message)" -ForegroundColor Yellow
    }
}

# Startup shortcut: lightweight Alt+Space hotkey listener (0 MB VRAM, no popup on login)
$startupDir = [Environment]::GetFolderPath("Startup")
if ($startupDir -and (Test-Path $startupDir)) {
    $startupLnk = Join-Path $startupDir "NEXUS.lnk"
    try {
        $sc = $shell.CreateShortcut($startupLnk)
        $sc.TargetPath = $targetExe
        $sc.Arguments = "`"$launcher`" --background"
        $sc.WorkingDirectory = $repoRoot
        $sc.IconLocation = "$iconPath,0"
        $sc.Hotkey = ""
        $sc.Description = "NEXUS Alt+Space Hotkey Listener (0 MB Idle)"
        $sc.Save()
        Write-Host "CREATED: $startupLnk" -ForegroundColor Green
    } catch {
        Write-Host "WARN: Could not save $startupLnk -> $($_.Exception.Message)" -ForegroundColor Yellow
    }
}
