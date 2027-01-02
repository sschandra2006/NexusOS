# NexusOS Universal Setup Guide (Any Windows Laptop + Any Android Phone)

Everything in NexusOS is **portable and user-configurable** — zero hardcoded paths, usernames, IPs, or device models.

---

## 1. Windows Laptop Setup (Single `.exe` — Recommended)

1. Download **`NexusOS-Setup-1.0.0.exe`** and **`SHA256SUMS.txt`** from **GitHub Releases (`v1.0.0` or latest)**.
2. *(Optional)* Verify checksum in PowerShell:
   ```powershell
   Get-FileHash -Algorithm SHA256 .\NexusOS-Setup-1.0.0.exe
   ```
3. Double-click the installer → complete setup (no admin rights, Python, Node, Git, or Rust required).
   - *Beta SmartScreen note:* Unsigned beta builds show Windows SmartScreen — click **More info → Run anyway** after verifying SHA-256.
4. Launch **NexusOS** (`Alt+Space` global hotkey).
5. First-run setup auto-detects your **RAM & GPU VRAM** (`cpu_only` / `gpu_compact` / `gpu_high`) and configures [`nexus-action-1.5b`](https://huggingface.co/sschandra2006/nexus-action-1.5b) (`Q4_K_M`, **`940.38 MB`**, **`1,033 MiB` VRAM** on GPU).

### Developer Run (From Source)
```powershell
git clone https://github.com/sschandra2006/NexusOS.git
cd NexusOS
Copy-Item .env.example .env
.\scripts\dev.ps1
```
All personal data, secrets, SQLite DBs, and logs live strictly inside gitignored **`personal/`** (or `%LOCALAPPDATA%\NexusOS\` for installed `.exe` builds).

---

## 2. Optional 1-Click Local MCP Connectors (Desktop App)
Open **Dashboard → Local MCP Connectors**:
1. Click **Add** on **Kaggle**, **Cloudflare**, **GitHub**, **REA**, or any **`+ Custom`** HTTPS MCP endpoint.
2. Review requested permissions.
3. Paste your token → saved **only** in **Windows Credential Manager** (never in JSON or git).
4. Click **Verify & Pin** → computes **SHA-256** tool schema pins and automatically halts if any server mutates tool definitions.

---

## 3. Android Phone Setup (Works on Any Android 10+ Phone)

### Option A — Instant Test Today (`PocketPal AI`, No APK Build)
1. Install **PocketPal AI** on Android.
2. Add model from Hugging Face: **`sschandra2006/nexus-mobile-0.5b`**.
3. Download **`nexus-mobile-0.5b-Q4_K_M.gguf` (`378.33 MB`)**.
4. Set `temperature = 0.0`, **`repeat_penalty = 1.1`**, `context = 1024`, and chat **100% offline**!

### Option B — Standalone Smart-Installer Android `.apk` (Zero PocketPal AI)
1. Trigger GitHub Actions APK build:
   ```powershell
   git tag mobile-v1.3.0
   git push origin mobile-v1.3.0
   ```
   *(Optional GitHub Secrets for signed release APKs: `ANDROID_KEYSTORE_B64`, `KEYSTORE_PASS`, `KEY_ALIAS`, `KEY_PASS`.)*
2. Download `NexusMobile-v1.3.0.apk` + `SHA256SUMS.txt` from GitHub Releases and install.
3. Open **`≡` → Settings · Model · Pairing**:
   - Tap **Download 0.5B GGUF** (downloads over HTTPS from Hugging Face, strictly checks SHA-256 `d3868e77c75359c7f832a59aaf8f1b172f5d6a602645e2a236ddf2de6bc5463e`).
   - Tap **Battery Unrestricted** (recommended on Samsung, Xiaomi, OnePlus, Vivo, Oppo, and other OEM Android skins so background connections aren't killed).
   - Offline **`SQLite FTS5`** cybersecurity & CTF study corpus (`cyber_corpus_lite.db`, `0.168 MB`, **zero MCP**) works immediately in airplane mode!
   - **Defaults:** PDF delivery uses **`whatsapp_first`** (self-chat in dedicated Nexus Chrome CDP profile with Relay R2 / Direct HTTPS fallback). Project prompts use **`ui_first`** (focuses `antigravity.exe` window, types prompt, presses `Enter` when unlocked; headless `--mode plan` fallback when locked).
   - **Android APK HTTPS note:** `NexusMobile-v1.3.0.apk` blocks plain LAN `http://` for safety — use **Tailscale HTTPS** (`https://<laptop>.<tailnet>.ts.net`) or your **Cloudflare Relay URL** (`https://nexus-relay.<you>.workers.dev`).

---

## 4. Connecting Any Laptop ↔ Any Phone (Pick Any Mode)

### Mode 1 — Same Wi-Fi / LAN (`5–15 ms`, Automatic `mDNS`)
1. Generate a strong token on your laptop and start NexusOS:
   ```powershell
   $env:NEXUS_REMOTE_TOKEN = python -c "import secrets; print(secrets.token_urlsafe(24))"
   $env:NEXUS_API_HOST = "0.0.0.0"
   .\scripts\dev.ps1
   ```
   *(Never expose `0.0.0.0` without `NEXUS_REMOTE_TOKEN` — NexusOS fails closed with HTTP `403` for remote callers.)*
2. Generate a single-use **6-digit pairing code** locally on Desktop (`POST http://127.0.0.1:8000/api/mobile/pair/code`).
3. On your phone, open `http://<your-laptop-lan-ip>:8000/mobile` (or open the Android APK, which auto-discovers `_nexus._tcp.` via `mDNS`), enter the **6-digit code**, and tap **Pair**.

### Mode 2 — Encrypted Anywhere + Mobile Voice (`Tailscale HTTPS`)
1. Install **Tailscale** on both devices (free personal tier) and enable HTTPS MagicDNS.
2. Run `tailscale serve https / http://127.0.0.1:8000` on laptop.
3. Open `https://<your-laptop>.<tailnet>.ts.net/mobile` → pair once!

### Mode 3 — Works Even When Laptop Is OFF (`Cloudflare Relay + Optional R2`)
Deploy [apps/relay/](../apps/relay/README.md) in 4 commands (free tier: `3M` req/mo, `5 GB` D1, optional `10 GB` R2 with `$0` egress):
- Set `MOBILE_TOKEN` and `DESKTOP_TOKEN` via `wrangler secret put`.
- Enable optional **AES-256-GCM E2EE** (`POST http://127.0.0.1:8000/api/mobile/relay/e2ee/rotate`) so Cloudflare stores only ciphertext.
- Laptop polls outbound every `20 s` — **zero open router/firewall ports**.

---

## 5. License Summary
- **NexusOS Application Code:** [MIT License](../LICENSE).
- **Published Models (`nexus-action-1.5b`, `nexus-mobile-0.5b`):** **Apache License 2.0** (derivatives of `Qwen/Qwen2.5-1.5B-Instruct` and `Qwen/Qwen3-0.6B`; `LICENSE` + `NOTICE` included on both Hugging Face repos).
