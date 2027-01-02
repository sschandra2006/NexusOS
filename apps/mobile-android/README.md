# NEXUS Mobile `v1.3.0` — 100% Standalone Android `.apk` (Zero PocketPal AI)

ChatGPT / OpenCode-style mobile app with **strictly separated `Chat 0.5B` vs `Laptop` tabs**, embedded **`llama.cpp` (`arm64-v8a` JNI)**, local **`SQLite FTS5`** offline study & chat history, typo/glitch resilience, and a **3-tier zero-MCP public web crawler**.

## Native Components
- **`cpp/`** — `CMakeLists.txt` + `nexus_llama_jni.cpp` (pinned `ggml-org/llama.cpp` **`b13897`**, `temp=0.0`, `repeat_penalty=1.1`, `n_ctx=1024`, `n_threads=4`, `think=false`, 4× repeat circuit breaker).
- **`native-plugins/` (8 Capacitor Kotlin Plugins):**
  - `LlamaEnginePlugin.kt` — embedded `libnexus_llama.so` inference
  - `ModelSetupPlugin.kt` — 1-tap SHA-256 verified downloader for `nexus-mobile-0.5b-Q4_K_M.gguf` (`378.33 MB`)
  - `FtsCorpusPlugin.kt` — offline `SQLite FTS5` BM25 study corpus (`cyber_corpus_lite.db`, zero MCP)
  - `ChatHistoryPlugin.kt` — isolated local `chat_history.db` (`scope='chat'|'laptop'`, SQLite WAL + FTS5 + `.md` export)
  - `WebCrawlerPlugin.kt` — `https://` SSRF-safe public crawler (static fetch → sandboxed OS `WebView`, 3-page cap, `<untrusted_data>`)
  - `DiscoveryPlugin.kt` — Android `NsdManager` `_nexus._tcp.` auto-discovery
  - `BluetoothBridgePlugin.kt` — paired-device RFCOMM `< 4 KB` offline fallback
  - `BatteryGuidePlugin.kt` — 1-tap jump to OEM Unrestricted Battery settings
- **`scripts/configure-android.mjs`** — auto-enables Kotlin, CMake NDK (`arm64-v8a`), manifest permissions, `network_security_config.xml`, and `MainActivity.kt` registration for all 8 plugins.

## Release Build
```powershell
git tag mobile-v1.3.0
git push origin mobile-v1.3.0
```
Optional GitHub Secrets for signed release APKs: `ANDROID_KEYSTORE_B64`, `KEYSTORE_PASS`, `KEY_ALIAS`, `KEY_PASS`.
