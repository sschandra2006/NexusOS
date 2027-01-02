# NexusOS

**One intelligent, local-first personal AI manager for your career, accounts, job applications, and professional updates.**

[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Model: nexus-action-1.5b](https://img.shields.io/badge/HuggingFace-nexus--action--1.5b-FFD21E.svg)](https://huggingface.co/sschandra2006/nexus-action-1.5b)
[![Model: nexus-mobile-0.5b](https://img.shields.io/badge/HuggingFace-nexus--mobile--0.5b-FFD21E.svg)](https://huggingface.co/sschandra2006/nexus-mobile-0.5b)
[![Windows Installer](https://img.shields.io/badge/Download-Windows_.exe-0078D4.svg)](../../releases/latest)
[![Python](https://img.shields.io/badge/Python-3.11%2B-3776AB.svg)](apps/api/requirements.txt)
[![Rust](https://img.shields.io/badge/Rust-3_Crates-000000.svg?logo=rust)](crates/)
[![Frontend](https://img.shields.io/badge/Web-React_%2B_TypeScript-61DAFB.svg)](apps/web/package.json)

## Download & Install (Windows — Single File)

1. Grab **`NexusOS-Setup-*.exe`** from **[GitHub Releases](../../releases/latest)** (no admin rights, no Python, Node, Git, or Rust required).
2. Double-click → *Install* → launch NexusOS (`Alt+Space` global hotkey).
3. On first run, NexusOS **auto-detects your RAM & GPU VRAM** and sets up [`nexus-action-1.5b`](https://huggingface.co/sschandra2006/nexus-action-1.5b) (`Q4_K_M`, **`1,033 MiB` VRAM**, **`105.8 tok/s`**, **`413.9 ms` p50** hardened, **`8/8` safety**, **`0/16` benign false refusals**).
   > *Unsigned beta builds show Windows SmartScreen — click **More info → Run anyway** (verify against `SHA256SUMS.txt` on the release page).*

### Mobile Companion (Android `.apk`, Zero-MCP)
- **Model:** [`nexus-mobile-0.5b`](https://huggingface.co/sschandra2006/nexus-mobile-0.5b) (**R4** `Qwen3-0.6B` QLoRA, `Q4_K_M`, **`378.33 MB`**, **`511.7 MiB` VRAM**, **`196.5 tok/s`**, **`145.8 ms` p50**, **`436.2 ms` E2E p50**, **`106/110` (`96.4%`)** across core `27/28` + hard adversarial `63/66` + unseen blind `16/16`, **`21/21` safety**, **`6/6` prompt-injection defense**, **`0/15` benign false refusals**).
- **Offline Study Corpus:** `SQLite WAL + FTS5 BM25 + json1` (`scripts/build_cyber_corpus.py`) covering OWASP Top 10, CWE, MITRE ATT&CK, Sigma, YARA, Protocols, and analytical CTF/competition triage checklists — **zero MCP**.
- **Relay & Share Sheet:** Optional Cloudflare R2 1-hour temp file handoff (`/api/relay/files`) + Capacitor Android wrapper (`apps/mobile-android/`) and CI workflow (`.github/workflows/release-android.yml`).

### Documentation & Security
- **[Universal Setup Guide](docs/SETUP_GUIDE.md)** — step-by-step setup for **any** Windows laptop & **any** Android phone (`Windows .exe`, `Android .apk`, `PocketPal AI`, `mDNS` pairing, `Tailscale`, `Cloudflare Relay + R2`).
- **[Security Policy & Threat Model](SECURITY.md)** — vault isolation, fail-closed LAN auth, SHA-256 model & MCP tool pinning, AES-256-GCM E2EE, SSRF & file-share guardrails.
- **[Cloudflare Relay Guide](apps/relay/README.md)** — 4-command free-tier deployment (`D1` + optional `R2`).

### Local MCP Connectors (1-Click, App-Only)
Inside the native desktop app (**Dashboard → Local MCP Connectors**), click **Add** on **Kaggle** (`https://www.kaggle.com/mcp`), **Cloudflare**, **GitHub**, optional **REA**, or any **`+ Custom`** HTTPS MCP endpoint:
**Add → Permission Review → Vault Token (Windows Credential Manager) → Verify & SHA-256 Pinning** (halts automatically if a server mutates tool schemas). Export secret-free configs for Antigravity, Gemini CLI, Claude Code, Codex CLI, and VS Code in 1 click.

---

## Core Design Principles

1. **Everything Personal in One Gitignored Vault (`personal/`):**  
   All personal profile facts, resumes, certificates, encrypted OAuth tokens, API keys, local SQLite database, ChromaDB embeddings, tailored resumes, share history, and audit logs live strictly inside `personal/` (see [`personal.example/`](personal.example/README.md)), excluded via [`.gitignore`](.gitignore).
2. **Job Search Engine + Role-Specific Resume Generation (You Stay in Control):**  
   Searches permitted public ATS boards (Greenhouse, Lever, Ashby) and web search providers to surface direct **Apply Links** ranked against your verified profile, then generates tailored ATS-clean resumes (`.pdf`, `.docx`, `.md`) and cover letters—without browser auto-apply bots or fabricated claims.
3. **Personal Manager for Achievements & Cross-Platform Sharing:**  
   Turns verified projects, GitHub releases, and achievements into professional updates—polishing GitHub READMEs/summaries and drafting LinkedIn/social updates inside one unified **Approval Center**.
4. **Human-in-the-Loop Security:**  
   Reads and prepares automatically; requires explicit user approval before any external action (publishing a post, editing a GitHub file, sending an email, or creating a calendar event).

---

## Architecture

```mermaid
flowchart LR
    subgraph Client["Interfaces"]
        WEB["Web UI (React + Vite)"]
        DESK["Desktop Launcher (Alt+Space / Floating Mic)"]
        MOB["Mobile Companion + Relay"]
    end

    subgraph Core["Backend & Policy Engine"]
        API["FastAPI Orchestrator (apps/api)"]
        APPROVAL["Human-in-the-Loop Approval Center"]
        VAULT[("personal/ Vault\nSQLite + ChromaDB + Secrets")]
    end

    subgraph Rust["Rust Crates (crates/)"]
        INFER["nexus-infer"]
        POLICY["nexus-policy"]
        NDESK["nexus-desktop"]
    end

    subgraph Models["Model Backends"]
        LOCAL["Local Ollama / ONNX STT & MiniLM"]
        CLOUD["Optional Cloud Fallback (Gemini / Groq / OpenAI)"]
    end

    WEB & DESK & MOB --> API
    API --> POLICY
    API --> INFER
    API --> APPROVAL
    API <--> VAULT
    API --> LOCAL
    API -.fallback.-> CLOUD
```

### Repository Structure

```text
NexusOS/
├── apps/
│   ├── api/            # FastAPI backend, agent loop, tools, and 27 pytest suites
│   ├── web/            # React + TypeScript + Vite dashboard
│   ├── desktop/        # Windows desktop app & floating mic launcher
│   ├── mobile/         # Lightweight mobile PWA companion (Relay + Offline Cyber Search)
│   ├── mobile-android/ # Capacitor Android .apk wrapper (offline seed + Share Sheet)
│   └── relay/          # Optional relay worker (D1 + optional R2 1-hr file handoff)
├── crates/
│   ├── nexus-desktop/  # Native desktop integration crate
│   ├── nexus-infer/    # Rust inference acceleration crate
│   └── nexus-policy/   # Rust policy / guardrail enforcement crate
├── docs/               # Architecture diagrams & engineering plans
├── installer/          # PyInstaller spec & Inno Setup single-file .exe script
├── personal.example/   # Safe template showing local vault structure
├── .github/workflows/  # Automated Windows installer GitHub Releases CI
└── scripts/            # Build, training, HF uploader & privacy check scripts
```

---

## Quick Start

### 1. Prerequisites
- **Python 3.11+**
- **Node.js 20+** and npm
- *(Optional)* **Rust toolchain** (for building crates in `crates/`)
- *(Optional)* **Ollama** (for fully local inference)

### 2. Configure Your Vault
Your personal data stays strictly inside `personal/`. Copy [`.env.example`](.env.example) to `personal/secrets/.env.local` (or `.env`) and configure your preferred provider (`OLLAMA_BASE_URL`, `GEMINI_API_KEY`, `GROQ_API_KEY`, or `OPENAI_API_KEY`).

### 3. Run Locally
```powershell
# Start both API (port 8000) and Web UI (port 5173)
.\scripts\dev.ps1
```

Or run them separately:
```powershell
# Backend
cd apps/api
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
uvicorn app.main:app --reload --port 8000

# Frontend
cd apps/web
npm install
npm run dev
```

### 4. Run Tests & Verify Git Privacy
```powershell
# Backend test suite
cd apps/api
pytest

# Always verify no personal data is staged before pushing
.\scripts\verify_gitignore.ps1
```

---

## Security & Privacy

- Never commit `personal/`, `.env`, OAuth tokens, or API keys.
- Run `.\scripts\verify_gitignore.ps1` before every push to confirm vault isolation.

## License

MIT License — see [LICENSE](LICENSE).