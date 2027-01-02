# NEXUS Mobile — Option A Smart-Installer Android `.apk`

Portable, zero-MCP Android companion matching `NexusOS-Setup-1.0.0.exe` (`~25–45 MB` download, auto-downloads `nexus-mobile-0.5b-Q4_K_M.gguf` `378.33 MB` from Hugging Face on first run with SHA-256 verification).

## Included Native Capacitor 7 Plugins (`native-plugins/`)
| Plugin | Purpose |
| :--- | :--- |
| `ModelSetupPlugin.kt` | 1-tap HTTPS downloader for `nexus-mobile-0.5b-Q4_K_M.gguf` + streaming SHA-256 check (`d3868e77...bc5463e`) |
| `FtsCorpusPlugin.kt` | Zero-MCP offline `SQLite FTS5` BM25 search over bundled `assets/cyber_corpus_lite.db` (`0.168 MB`, `DELETE` journal, `1.25×` soft category boost) |
| `DiscoveryPlugin.kt` | Android `NsdManager` `_nexus._tcp.` auto-discovery (finds laptop on Wi-Fi automatically, zero secrets in TXT records) |
| `LlamaEnginePlugin.kt` | JNI contract for `arm64-v8a` `llama.cpp` with validated R4 defaults (`temp=0.0`, `repeat_penalty=1.1`, `n_ctx=1024`, `n_threads=4`, `think=false`) |
| `BluetoothBridgePlugin.kt` | Tier-3 offline fallback over Bluetooth Classic RFCOMM (`< 4 KB` JSON commands only, paired devices only) |
| `BatteryGuidePlugin.kt` | 1-tap jump to Unrestricted Battery settings (recommended on Samsung, Xiaomi, OnePlus, Vivo, Oppo, and other OEM Android skins) |

## Build `.apk` (GitHub Actions or Local)

```powershell
# Automated CI build (unsigned debug APK, or signed release if keystore secrets are set)
git tag mobile-v1.0.0
git push origin mobile-v1.0.0
```

Optional GitHub Secrets for a signed release APK:
`ANDROID_KEYSTORE_B64`, `KEYSTORE_PASS`, `KEY_ALIAS`, `KEY_PASS`.

Local build:
```bash
cd apps/mobile-android
npm install
npm run sync:web
npx cap add android
node scripts/sync-web.mjs
npx cap sync android
cd android && ./gradlew assembleDebug
```
