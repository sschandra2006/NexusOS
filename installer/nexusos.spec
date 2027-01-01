# -*- mode: python ; coding: utf-8 -*-
"""
PyInstaller spec for NexusOS standalone Windows desktop app (onedir bundle).
Pairs with installer/nexusos.iss to produce ONE single NexusOS-Setup-vX.Y.Z.exe.
"""

from pathlib import Path

repo_root = Path(SPECPATH).resolve().parent
api_dir = repo_root / "apps" / "api"
desktop_dir = repo_root / "apps" / "desktop"
web_dist = repo_root / "apps" / "web" / "dist"
icon_path = desktop_dir / "nexus.ico"

datas = []
if web_dist.exists():
    datas.append((str(web_dist), "apps/web/dist"))
if icon_path.exists():
    datas.append((str(icon_path), "apps/desktop"))
license_file = repo_root / "LICENSE"
if license_file.exists():
    datas.append((str(license_file), "."))

# Optional release-built Rust helper binaries
for crate_bin in ("nexus-policy.exe", "nexus-desktop.exe", "nexus-infer.exe"):
    p = repo_root / "crates" / Path(crate_bin).stem / "target" / "release" / crate_bin
    if p.exists():
        datas.append((str(p), "bin"))

a = Analysis(
    [str(desktop_dir / "nexus_app.pyw")],
    pathex=[str(api_dir), str(desktop_dir)],
    binaries=[],
    datas=datas,
    hiddenimports=[
        "uvicorn.logging",
        "uvicorn.loops.auto",
        "uvicorn.protocols.http.auto",
        "uvicorn.protocols.websockets.auto",
        "uvicorn.lifespan.on",
        "sqlmodel",
        "pydantic_settings",
        "webview",
        "app.main",
        "app.mcp_server",
    ],
    hookspath=[],
    runtime_hooks=[],
    excludes=["torch", "transformers", "peft", "bitsandbytes", "accelerate"],
    noarchive=False,
)
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="NexusOS",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    icon=str(icon_path) if icon_path.exists() else None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    name="NexusOS",
)
