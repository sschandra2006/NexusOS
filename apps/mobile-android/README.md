# NEXUS Mobile (Android `.apk`)

Portable, zero-MCP companion app for NexusOS:
- **Laptop Relay** — outbound-only HTTPS mailbox paired with `nexus-action-1.5b` on your PC (zero open ports).
- **Offline Cybersecurity & CTF Search** — backed by `cyber_seed.json` / `cyber_corpus_lite.db` (`SQLite FTS5` BM25, zero MCP).
- **Share Sheet** — hand off replies and relayed files straight to WhatsApp self-chat, Telegram, or Drive.
- **Optional On-Device Model** — download `nexus-mobile-0.5b-Q4_K_M.gguf` from Hugging Face into **PocketPal AI** or pair with `llama.rn`.

## Build `.apk` Locally or via GitHub Actions

```bash
cd apps/mobile-android
npm install
npm run sync:web
npx cap add android
npx cap sync android
cd android && ./gradlew assembleDebug
```

GitHub Actions workflow: `.github/workflows/release-android.yml` (triggers on `mobile-v*` tags or manual `workflow_dispatch`).
