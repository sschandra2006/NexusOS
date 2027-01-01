# NexusOS — Personal Plan (Your Own Local AI, Voice & MCP Assistant)

> **Saved:** January 1, 2027  
> **Location:** `F:\NexusOS\personal plan.md`  
> **Target Machine:** **MSI Laptop — Intel Core i7-12650H (16 threads), `16 GB` RAM, NVIDIA GeForce RTX 3050 Laptop GPU (`4 GB` VRAM), Windows 11**  
> **Goal:** Turn Nexus into a personal, local-first assistant tailored specifically to *you* — understanding your voice, acting across your apps and accounts via MCP, preparing/completing tasks while you step away, and scaling up to **MeshPool** (`http://localhost:8080/v1`) whenever you need stronger AI power.

---

## 1. Honest Architecture Decision (What Fits Your 4 GB VRAM Laptop)

Instead of training a tiny LLM from scratch (which would fail at coding, tool-calling, WhatsApp phrasing, and facts), combine **four modular layers** that fit comfortably on your RTX 3050 (`4 GB` VRAM):

| Layer | Component | VRAM / RAM Budget | Role |
| :--- | :--- | :---: | :--- |
| **1. Brain (Base + Your LoRA)** | **`Qwen` `1.5B` or `3B` (`Q4_K_M` GGUF)** + *your personal QLoRA adapter* | **`1.2–2.3 GB` VRAM** | Speaks in *your* style, follows instructions, outputs clean MCP tool calls. Upgrades automatically to **MeshPool** (`Qwen4-35B-A3B`+) when friends/lab PCs are online! |
| **2. Memory (Facts, Never Weights)** | `F:\NexusOS\personal\` + **SQLite + ChromaDB RAG** | **`~300–500 MB` RAM** | Stores mutable facts (resumes, contacts, preferences, projects, schedules). Instant edits, zero hallucinated facts. |
| **3. Ears & Voice (Local STT/TTS)** | **`faster-whisper`** (`base`/`small` INT8) + optional **owner speaker-ID** + local TTS (`Piper` / `Kokoro`) | **`~400–900 MB` RAM** *(CPU or tiny GPU share)* | Lets you talk naturally using `apps/desktop/floating_mic.pyw` with zero cloud speech cost. |
| **4. Hands (MCP Action Layer)** | Typed **MCP Servers** (Apps, Files, Coding/Antigravity bridge, WhatsApp/Messaging, Email, Calendar, GitHub, LinkedIn, MeshPool) | **`~150–300 MB` RAM** | Lets Nexus open apps, check/draft replies, monitor coding tasks, and run heavy work on MeshPool. |

**Total simultaneous footprint:** **`~2.3 GB` VRAM + `~2.5 GB` RAM** — leaves plenty of headroom for Windows, VS Code/Antigravity, and your browser on `16 GB` RAM + `4 GB` VRAM!

---

## 2. Exact Overnight QLoRA Fine-Tuning Plan (RTX 3050 — 4 GB VRAM)

> **What we fine-tune:** *Style, tone, decision rules, and tool-calling patterns* — **NOT** raw private facts (passwords, tokens, phone numbers, GPA, mutable dates stay in `personal/` RAG only!).

### Recommended Presets for Your Laptop

| Preset | Base Model | Quant | LoRA Rank (`r`) | Seq Len | Batch / Grad Accum | Peak VRAM | Time for `1,000` examples |
| :--- | :--- | :---: | :---: | :---: | :---: | :---: | :---: |
| **Fast Safe (Start Here)** | **`1.5B` Instruct** | `4-bit NF4` | `r = 16, α = 32` | `1024` | `1 × 8` | **`~2.6 GB`** | **~35–60 min** |
| **Personal Daily Driver** | **`3B` Instruct** | `4-bit NF4` | `r = 16, α = 32` | `1024` | `1 × 16` | **`~3.5 GB`** | **~2–4 hours** |

### Safe Hyperparameters & Stability Settings
- Optimizer: **`paged_adamw_8bit`** (`bitsandbytes`)
- Precision: **`fp16`** (or `bf16` if supported), **`gradient_checkpointing = True`**
- Target modules: `q_proj, k_proj, v_proj, o_proj, gate_proj, up_proj, down_proj`
- Learning rate: **`2e-4`** with cosine decay, `warmup_ratio = 0.05`, `epochs = 2–3`
- Packing: disabled for short dialogue/tool-call examples (cleaner assistant turns)
- **Thermal & Power Guardrails:** Plugged into AC power, laptop elevated for airflow, stop/pause if GPU temp **> 80 °C** (can be supervised by MeshPool's `mesh-guard`).

### Dataset Format (`personal/training/style_examples.jsonl`, Gitignored!)
Aim for **500–2,000 clean, high-signal examples** across 4 buckets:
1. **Your Chat / Message Voice (30%):** casual WhatsApp replies, polite formal emails, how you say yes/no/later.
2. **Task Triage & Priorities (25%):** how you decide what's urgent while away vs. what can wait.
3. **MCP Tool-Calling Discipline (30%):** exact JSON tool calls, asking before risky actions, summarizing progress cleanly.
4. **Refusal / Safety Rules (15%):** never invent numbers, never send sensitive info, never auto-execute destructive commands.

Example row:
```json
{
  "messages": [
    {"role": "system", "content": "You are Nexus, the user's local personal assistant. Stay concise, honest, and always ask approval before sending external messages."},
    {"role": "user", "content": "I'm heading out. Monitor my coding task and draft a reply to Rahul on WhatsApp saying I'll review the PDF tonight."},
    {"role": "assistant", "content": "Got it. I'll monitor the active task and ping your phone when it finishes. Here is a draft for Rahul (waiting for your tap to send):\n\"Hey Rahul, stepping out right now — I'll check the PDF tonight and get back to you.\""}
  ]
}
```

### Continuous Personalization Loop (Gets Smarter Every Week)
Every time you **edit or reject** a draft inside Nexus's **Approval Center**, log the pair `(draft_before, your_final_edit)` into a private preference file. Once a week, run a short **30–60 minute overnight LoRA/DPO refresh** so Nexus gradually mirrors *exactly* how you write and decide.

### Export & Deployment
1. Merge LoRA adapter → base model (on CPU/RAM if VRAM is tight).
2. Convert to **`Q4_K_M` GGUF** via `llama.cpp`'s `convert_hf_to_gguf.py` + `llama-quantize`.
3. Load into **MeshPool** (`llama-server --host 127.0.0.1 --port 8081`) or Ollama, and point NexusOS's API config to `http://localhost:8080/v1`!

---

## 3. Local Voice Understanding Pipeline ("Talk to Nexus")

Leverage your existing desktop mic UI (`F:\NexusOS\apps\desktop\floating_mic.pyw`):

1. **Trigger:** Push-to-talk hotkey (`Ctrl+Space`) or lightweight local wake word (`openWakeWord`, tiny CPU overhead).
2. **Speech-to-Text (STT):** `faster-whisper` (`base.en` / `small` with `int8` quantization on `i7-12650H` CPU — leaves GPU VRAM free for the LLM!).
   - Optional multilingual support (English + Hindi/Telugu/regional mix) via `small` multilingual model.
3. **Owner Voice Verification (Critical Security!):**
   - Run a tiny local speaker embedding check (e.g., `Resemblyzer` / `SpeechBrain ECAPA-TDNN` on CPU, `<150 ms`) before allowing voice commands to trigger account actions or send messages.
4. **Intent Router:**
   - Fast local command (`"open VS Code"`, `"snooze MeshPool"`, `"pause task"`) → instant zero-LLM execution (`<200 ms`).
   - Complex request (`"keep working on my project and update me on my phone"`) → routes to your **Nexus 3B LoRA** (or **MeshPool** frontier model if online).
5. **Spoken Feedback (TTS):** Local `Piper` / `Kokoro` voice reply + short mobile notification via `apps/mobile` / `apps/relay`.

---

## 4. Universal MCP Action Layer (Any App, Any Account, Safely!)

> **Core Security Principle (Do NOT Skip):** Never paste raw passwords into model prompts or store plaintext credentials inside `style_examples.jsonl`. Instead, give Nexus **typed MCP servers** backed by **Windows Credential Manager / OAuth tokens** with strict **3-tier approval gates**.

### Recommended MCP Server Set for Nexus

| MCP Server | What It Does | Default Permission Tier |
| :--- | :--- | :--- |
| **`mcp-desktop-apps`** | Launch/focus/close apps (`VS Code`, browser, `Blender`, terminal), read active window title, screenshot status | **Tier A (Auto)** for open/status; **Tier B** for close/kill |
| **`mcp-files-workspace`** | Read/write/search inside allowlisted project folders (`F:\NexusOS`, `F:\Meshpool`), never system folders | **Tier A** read; **Tier B** write; **Tier C** delete |
| **`mcp-coding-agent`** | Track progress, read build/test logs, run approved test/build commands, summarize completed work & blockers to your phone | **Tier A** read/summarize; **Tier B** edit/commit; **Tier C** push/deploy |
| **`mcp-messaging`** *(WhatsApp / Telegram / Email)* | Read incoming messages, summarize urgent pings, **draft replies in your voice** | **Tier A** read/draft; **Tier C (Phone 1-Tap Approve!)** before sending |
| **`mcp-accounts`** *(GitHub, LinkedIn, Calendar, Drive)* | Scoped OAuth tokens per account — read notifications, draft posts/PRs, check schedule | **Tier A** read/draft; **Tier C** publish/post/modify |
| **`mcp-meshpool`** | Check online helpers, pool VRAM, pause/resume jobs, dispatch Blender/FFmpeg/LLM tasks to friends' laptops or lab PCs | **Tier A** status/submit dry; **Tier B** pause/dispatch |

### The 3-Tier "While I'm Away" Autonomy Rule
- **Tier A — Fully Autonomous (No prompt needed):** Read, summarize, open safe apps, search your `personal/` vault, check test/build logs, draft replies, queue MeshPool jobs, notify your phone.
- **Tier B — Notify & Undoable:** Create draft files, move non-critical files inside workspace, pause/resume MeshPool, run allowlisted dev builds/tests.
- **Tier C — Always Require Your 1-Tap Approval (Desktop or `apps/mobile` Phone PWA):**
  - Sending any WhatsApp / Email / DM message to another person
  - Publishing to LinkedIn / GitHub / social accounts
  - Deleting files or running elevated/admin commands
  - Any financial, login, OTP, or CAPTCHA action *(Nexus pauses and pings your phone!)*

### Realistic Note on Antigravity & WhatsApp
- **Antigravity:** Nexus should use sanctioned local hooks, workspace logs/diffs, git status, and notifications to track progress or prepare follow-ups — and **ping your phone** if a build finishes, needs user input, or hits a permission prompt.
- **WhatsApp:** Use official **WhatsApp Business Cloud API** (where applicable) or local user-approved desktop draft handoff — avoid brittle spam/ban-prone scraping bots, and **always confirm recipients + message text** before sending.

---

## 5. Step-by-Step Build Roadmap (Your Laptop Only)

### Week 1 — Lock the Personal Brain + MeshPool Bridge
- [ ] Point NexusOS (`apps/api`) to MeshPool's `http://localhost:8080/v1` (with local `Qwen` `1.5B`/`3B` GGUF running on `127.0.0.1:8081`).
- [ ] Verify `F:\NexusOS\personal\` stays strictly gitignored (`scripts/verify_gitignore.ps1`).
- [ ] Collect your first **200–500 clean style examples** (zero passwords/keys!) in `personal/training/style_examples.jsonl`.

### Week 2 — Overnight QLoRA Fine-Tune (Your "Digital You")
- [ ] Run the `1.5B` Fast Safe preset first (~1 hour) to verify dataset formatting & loss drop.
- [ ] Run the **`3B` Personal Daily Driver** overnight (~2–4 hours, AC power + cooling pad + `<= 80 °C`).
- [ ] Evaluate on 30 held-out prompts (tone match, JSON tool-call accuracy, zero hallucinated facts).
- [ ] Merge & export to `Q4_K_M` `.gguf` and load as Nexus's default personal model!

### Week 3 — Local Voice + Owner Speaker Lock
- [ ] Wire `faster-whisper` (`int8` CPU) into `apps/desktop/floating_mic.pyw`.
- [ ] Add optional `Piper`/`Kokoro` TTS replies.
- [ ] Add owner speaker-verification gate before sensitive voice commands.

### Week 4 — Universal MCP Layer + Mobile Away-Mode Loop
- [ ] Enable `mcp-desktop-apps`, `mcp-files-workspace`, `mcp-coding-agent`, and `mcp-meshpool` with Tier A/B/C approval rules.
- [ ] Wire `mcp-messaging` (read + draft + 1-tap phone approval via `apps/mobile`).
- [ ] Enable weekly **Approval Center edit → DPO/LoRA refresh** so Nexus keeps improving!

---

## 6. Success Checklist (Definition of "Personal Nexus Done")
- [ ] Speak naturally into the mic → Nexus transcribes locally in `<1s` and recognizes *your* voice.
- [ ] Ask Nexus to open apps, summarize workspace/Antigravity status, or draft a WhatsApp reply in *your* exact tone.
- [ ] Step away from your laptop → Nexus keeps tracking tasks, uses MeshPool when friends/lab PCs are online, and pings your phone for 1-tap approval before sending any external message.
- [ ] Zero passwords in prompts, zero hallucinated profile facts, zero cloud token bills for daily tasks.
