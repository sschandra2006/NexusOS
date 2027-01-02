# Security Policy & Threat Model

## Reporting a Vulnerability
Please open a **private security advisory** on GitHub (`Security → Advisories → New draft security advisory`) rather than posting secrets, exploit payloads, or unpatched vulnerabilities in public issues.

---

## Core Security Architecture

### 1. Local-First Vault Isolation
- All user data, OAuth tokens, SQLite databases, embeddings, resumes, and audit logs live strictly inside gitignored **`personal/`** (or `%LOCALAPPDATA%\NexusOS\` for installed Windows `.exe` builds).
- API keys and tokens are stored via **Windows Credential Manager / OS keyring** (`SecretVault`), never written to JSON registries or git.
- `scripts/verify_gitignore.ps1` runs before releases to guarantee zero tracked `personal/`, `.env`, `.db`, `.sqlite`, or `.gguf` files.

### 2. Fail-Closed Remote & Mobile Access
- Default API bind is **`127.0.0.1`** (localhost only).
- If bound to **`0.0.0.0` / `::`** without `NEXUS_REMOTE_TOKEN`, non-loopback `/api/*` requests fail closed with **HTTP `403`** (except `/api/health` and the single-use 6-digit `/api/mobile/pair/exchange`).
- **6-digit pairing codes** are single-use, expire after **5 minutes**, lock out after **5 failed attempts**, and can **only** be issued from localhost (`127.0.0.1` / `::1`).
- **mDNS (`_nexus._tcp.local.`)** TXT records broadcast only non-sensitive metadata (`v`, `fp`, `relay`, `fts5`) — never tokens or keys.
- **Cloudflare Relay (`apps/relay/`)** uses separate **`MOBILE_TOKEN`** and **`DESKTOP_TOKEN`** compared in constant time via Web Crypto SHA-256, outbound-only polling (zero open firewall ports), atomic `queued → claimed` transitions, stale GUI action holds (`> 30 min` → `needs_desktop`), and optional **AES-256-GCM E2EE** (`payload_enc` + `nonce`).

### 3. File, Fetch & Tool Guardrails
- **Relay file sharing (`validate_shareable_file`):** blocks `personal/secrets/`, `.env*`, private keys, DBs, executables (`.exe/.bat/.cmd/.ps1/.vbs/.js/.msi/.scr`), and files `> 25 MB`. Temporary R2 files auto-expire (default `1 hr`).
- **Public web fetch (`/api/mobile/search` `fetch_url`):** enforces `https://` only, resolves DNS and rejects loopback/RFC1918/link-local/reserved/multicast/unspecified IPs (SSRF protection), rejects authenticated hosts, and wraps fetched content in `<untrusted_data>` tags.
- **Local MCP Connectors:** SHA-256 tool-schema pinning automatically halts any connector whose tool definition mutates (rug-pull / tool-poisoning defense).
- **Model downloads (`first_run.py` & `ModelSetupPlugin.kt`):** allow `https://` `.gguf` URLs only and verify **SHA-256** before promoting `.part` files.
- **Human-in-the-loop approvals:** critical actions (passwords, payments, deletions) require physical Desktop approval and return **HTTP `403`** from mobile/remote channels.
