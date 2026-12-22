# NEXUS Full Skydive-Parity Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use `superpowers:subagent-driven-development` (recommended) or `superpowers:executing-plans` to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give **NEXUS** full real-time feature parity with OpenAI Skydive — live full-duplex voice + screen video streaming, mid-sentence execution & verbal interrupts, live capture-excluded on-screen annotations & "Guide Me" mode, global OS double-`Esc` + mouse-takeover safety, fast drag/hotkey/right-click input, and continuous Co-Pilot mode — while preserving NEXUS's `personal/` vault, `NEXUS Universal MCP`, zero-password-leak guarantees, and hard approval gates.

**Architecture:** A FastAPI WebSocket proxy (`apps/api/app/live/session.py`) connects to **`gemini-4-live`** (`google-genai >= 3.2.0`, `http_options={"api_version": "v1beta"}`) so `GEMINI_API_KEY` never leaves the local backend, streams adaptive JPEG client-area frames + 16 kHz mono PCM mic audio, dispatches `NON_BLOCKING` desktop/annotation/MCP tool calls through the existing `policy.py` contract gate, and streams 24 kHz PCM voice + live transcripts back to a browser `AudioWorklet`. A lightweight native Windows transparent overlay (`apps/api/app/desktop/overlay.py`) excluded from screen capture draws live pointers/boxes/callouts and the floating Stop pill, while a background OS guard (`apps/api/app/desktop/takeover.py`) handles system-wide double-`Esc` and physical mouse-move takeover.

**Tech Stack:** Python 3.13 (`google-genai 3.8.0`, `fastapi 0.165.2`, `websockets 17.4`, `pywin32 312`, `pillow 13.0.0`, `ctypes` Win32, `pytest 9.2.0`) · React 19 + TypeScript + Web Audio API (`AudioWorklet`) · Safe Rust contract mirror (`crates/nexus-policy`) · Windows 11 X64.

**Spec:** User request ("have all the features of Skydive") + [skydive_vs_nexus_comparison.md](file:///C:/Users/sscha/.gemini/antigravity/brain/0837695a-56de-4344-bd04-ca7705e5c1ac/skydive_vs_nexus_comparison.md) + attached Founder Labs 8-page PDF (safety invariants preserved).

## Global Constraints

- Brand name is strictly **`NEXUS`** (never "NEXUS JARVIS" or DeskDive).
- **Gemini Live API requires `v1beta`:** every `genai.Client` for Live API, Ephemeral Tokens, or Voices API must pass `http_options={"api_version": "v1beta"}`.
- **Current Live model ID:** `gemini-4-live` (do NOT use legacy `gemini-3.8-live`, `gemini-2.5-flash-native-audio-*`, or `gemini-2.0-flash-live-001`).
- **Audio format contract:** Input `audio/pcm;rate=16000` (16-bit LE mono PCM); output 24 kHz 16-bit LE mono PCM.
- **Idle timeout rule:** Gemini Live closes idle sessions after **120 seconds** (`1008` / `409 ABORTED`, no `GoAway`). On mute/pause/disconnect, always close upstream session cleanly and reconnect on resume.
- **No `media` key:** always pass explicit `audio=`, `video=`, or `text=` to `send_realtime_input`.
- **Background reasoning rule:** if `thinking_level` is `"low" | "medium" | "high"`, every function declaration must use `behavior="NON_BLOCKING"` and clients must track `server_content.interaction_status` (`IN_PROGRESS` vs `IDLE`). Omit `thinking_level` (or `"minimal"`) for fastest default latency.
- **Zero raw secrets in browser/LLM/logs:** `GEMINI_API_KEY` stays in `WinVaultKeyring` / `personal/secrets/.env.local`; never expose raw passwords, API keys, refresh tokens, or cookies to Live tool responses or artifacts.
- **Safety invariants preserved:** `NEXUS` still starts in `Preview / Guide Mode` by default, blocks elevated/UAC windows, passwords, 2FA/OTP, payments, deletion, shell escalation, and external Submit/Send actions unless explicitly confirmed.

## Review Focus

1. **Self-echo / runaway barge-in:** Speaker audio bleeding back into the mic triggers `interrupted=True` in a loop — mitigated with echo-cancellation constraints (`echoCancellation: true`), headphone hint, and immediate playback queue flush (`AudioWorklet` reset message).
2. **Idle 120s timeout / dropped WebSocket:** User pauses speaking for >2 min or client tab closes abruptly — backend must close upstream `gemini-4-live` session immediately on disconnect/mute and emit clear reconnect state instead of hanging or burning silent quota.
3. **AI-vs-human mouse takeover race:** Moving the cursor during an AI `SendInput` click must NOT falsely self-trigger takeover — `TakeoverGuard` must track last AI-dispatched `(x, y, monotonic_ts)` and ignore deltas within 120 ms / 10 px of its own move, while halting instantly on real human motion (>25 px) or system-wide double-`Esc`.
4. **Overlay appearing in screen capture (feedback loop):** If the annotation overlay shows up inside captured frames, Gemini sees its own arrows and loops — overlay window must call `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)` (`0x11`) and never be targeted by `PrintWindow`.
5. **Unbounded hotkey / drag safety:** `hotkey` or `drag` actions could bypass single-click restrictions (`Win+R`, `Ctrl+Alt+Del`, `Alt+F4`, dragging secrets) — `policy.py` and `crates/nexus-policy` must enforce a strict safe-hotkey allowlist and block elevated windows and sensitive keywords across all new actions.

---

### File Structure

| File | Action | Responsibility |
| :--- | :--- | :--- |
| `apps/api/app/desktop/policy.py` | Modify | Extend strict action contract with `double_click`, `right_click`, `drag`, `hotkey`, `annotate`, safe-hotkey allowlist, and mode-aware gating (`guide` / `step_approve` / `copilot`) |
| `crates/nexus-policy/src/lib.rs` | Modify | Mirror new action types & safe-hotkey allowlist in safe Rust (`#![forbid(unsafe_code)]`) |
| `apps/api/app/desktop/win_input.py` | Modify | Add `send_double_click`, `send_right_click`, `send_drag`, `send_hotkey`, and notify `TakeoverGuard` of AI-dispatched cursor moves |
| `apps/api/app/desktop/takeover.py` | Create | Background global double-`Esc` / `Ctrl+Shift+Space` hotkey + physical mouse-move takeover detector |
| `apps/api/app/desktop/capture.py` | Modify | Add fast JPEG resizing/encoding helper (`capture_window_jpeg`) for 1–2 fps streaming + frame-diff skip |
| `apps/api/app/desktop/overlay.py` | Create | Capture-excluded (`WDA_EXCLUDEFROMCAPTURE`) transparent topmost click-through Win32 overlay for pointers, boxes, labels, and floating Stop pill |
| `apps/api/app/live/__init__.py` | Create | Package init |
| `apps/api/app/live/tools.py` | Create | `NON_BLOCKING` Gemini Live tool declarations bridging desktop actions, overlay annotations, and safe `NEXUS Universal MCP` read/propose calls |
| `apps/api/app/live/session.py` | Create | `LiveCopilotSession` wrapping `client.aio.live.connect(model="gemini-4-live")` (`v1beta`), concurrent audio/video/text send, `while True: session.receive()`, `interrupted`, `interaction_status`, `GoAway` resumption, 120s mute-close, voice listing, and usage tracking |
| `apps/api/app/routers/live_router.py` | Create | `WS /api/live/ws`, `GET /api/live/voices`, `GET /api/live/status`, `POST /api/live/stop` (all guarded by `NEXUS_REMOTE_TOKEN` when set) |
| `apps/api/app/core/config.py` | Modify | Add `gemini_live_model="gemini-4-live"`, `nexus_live_voice="Kore"`, `nexus_live_fps=1.0`, `nexus_live_thinking_level="minimal"` |
| `apps/api/app/main.py` | Modify | Register `live_router` |
| `apps/web/public/audio-processor.js` | Create | `AudioWorkletProcessor` downsampling mic input to 16 kHz 16-bit LE PCM chunks (100 ms) |
| `apps/web/src/hooks/useLiveSession.ts` | Create | React hook managing WS `/api/live/ws`, mic streaming, 24 kHz PCM playback queue, instant barge-in flush, `Ctrl+D` voice/text toggle, reconnect, live transcripts, and session timer |
| `apps/web/src/pages/LiveCopilotPage.tsx` | Create | Full Skydive-style UI: mode selector (`Guide` / `Step-Approve` / `Co-Pilot`), voice picker, Start/Mute/Stop, live transcripts, action feed, frame preview + live quota/usage meter |
| `apps/web/src/App.tsx` | Modify | Add **Live Co-Pilot** tab to sidebar |
| `apps/api/tests/test_skydive_parity.py` | Create | Unit & integration tests covering all new contracts, Review Focus cases, takeover race, JPEG streaming, overlay config, tool dispatch, and mocked `gemini-4-live` WebSocket lifecycle |

---

### Task 1: Extend Desktop Action Contract & Safe Hotkey Policy (`policy.py` + `crates/nexus-policy`)

**Files:**
- Modify: `apps/api/app/desktop/policy.py`
- Modify: `crates/nexus-policy/src/lib.rs`
- Test: `apps/api/tests/test_skydive_parity.py`

**Interfaces:**
- Produces: `ALLOWED_ACTIONS` extended with `double_click`, `right_click`, `drag`, `hotkey`, `annotate`; `SAFE_HOTKEYS: set[str]`; `verify_desktop_action(raw_action, *, mode="step_approve", ...)` returning `{"allowed": bool, "requires_confirmation": bool, "reason": str, "blocked_rule": Optional[str], "payload_sha256": str, "engine": str}`.

- [ ] **Step 1: Write failing tests in `apps/api/tests/test_skydive_parity.py`**

```python
from app.desktop.policy import verify_desktop_action

def test_new_actions_and_safe_hotkey_allowlist():
    assert verify_desktop_action({"action": "double_click", "target": "Icon", "x": 0.4, "y": 0.5, "expected_change": "Opens", "reason": "Open"})["allowed"] is True
    assert verify_desktop_action({"action": "right_click", "target": "File", "x": 0.4, "y": 0.5, "expected_change": "Menu", "reason": "Context menu"})["allowed"] is True
    assert verify_desktop_action({"action": "drag", "target": "Slider", "x": 0.2, "y": 0.5, "to_x": 0.7, "to_y": 0.5, "expected_change": "Moves", "reason": "Drag"})["allowed"] is True
    assert verify_desktop_action({"action": "drag", "target": "Slider", "x": 0.2, "y": 0.5, "to_x": 1.4, "to_y": 0.5, "expected_change": "Moves", "reason": "Bad"})["allowed"] is False
    assert verify_desktop_action({"action": "hotkey", "target": "Copy", "keys": ["ctrl", "c"], "expected_change": "Copied", "reason": "Copy text"})["allowed"] is True
    assert verify_desktop_action({"action": "hotkey", "target": "Run", "keys": ["win", "r"], "expected_change": "Shell", "reason": "Blocked"})["allowed"] is False
    assert verify_desktop_action({"action": "hotkey", "target": "CAD", "keys": ["ctrl", "alt", "delete"], "expected_change": "Lock", "reason": "Blocked"})["allowed"] is False

def test_guide_mode_blocks_input_but_allows_annotate():
    ann = verify_desktop_action({"action": "annotate", "target": "Settings button", "x": 0.8, "y": 0.1, "label": "Click here", "expected_change": "Shown", "reason": "Guide"}, mode="guide")
    assert ann["allowed"] is True
    clk = verify_desktop_action({"action": "click", "target": "Button", "x": 0.5, "y": 0.5, "expected_change": "Opens", "reason": "Click"}, mode="guide")
    assert clk["allowed"] is False and clk["blocked_rule"] == "guide_mode_no_input"

def test_copilot_mode_still_requires_confirmation_for_sensitive_actions():
    res = verify_desktop_action({"action": "click", "target": "Submit application", "x": 0.5, "y": 0.8, "expected_change": "Sent", "reason": "Submit"}, mode="copilot")
    assert res["allowed"] is True and res["requires_confirmation"] is True
```

- [ ] **Step 2: Run test to verify it fails**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -v`
Expected: FAIL (`Disallowed action 'double_click'` / unexpected keyword `mode`).

- [ ] **Step 3: Implement extended contract in `apps/api/app/desktop/policy.py` and mirror in `crates/nexus-policy/src/lib.rs`**
Add optional fields `to_x: Optional[float]`, `to_y: Optional[float]`, `keys: Optional[List[str]]`, `label: Optional[str]`, `width: Optional[float]`, `height: Optional[float]` to `DesktopActionContract`; define `SAFE_HOTKEYS` (`ctrl+c`, `ctrl+v`, `ctrl+x`, `ctrl+z`, `ctrl+y`, `ctrl+a`, `ctrl+f`, `ctrl+s`, `ctrl+tab`, `ctrl+shift+tab`, `alt+tab`, `enter`, `escape`, `tab`, `backspace`, `up`, `down`, `left`, `right`, `home`, `end`, `pageup`, `pagedown`); add `CONFIRM_REQUIRED_KEYWORDS` (`submit`, `send`, `publish`, `delete`, `purchase`, `pay`, `checkout`, `transfer`, `confirm order`); enforce `mode` (`guide` blocks input actions, `step_approve` sets `requires_confirmation=True` on all input, `copilot` sets `requires_confirmation=True` only on confirm-required keywords).

- [ ] **Step 4: Run test to verify it passes**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py apps/api/tests/test_nexus_v2.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**
`git add apps/api/app/desktop/policy.py crates/nexus-policy/src/lib.rs apps/api/tests/test_skydive_parity.py && git commit -m "feat(policy): add drag, hotkey allowlist, annotate, and guide/copilot modes"`

---

### Task 2: Extend Win32 Input Driver & Add Physical Takeover / Global Double-`Esc` Guard

**Files:**
- Modify: `apps/api/app/desktop/win_input.py`
- Create: `apps/api/app/desktop/takeover.py`
- Test: `apps/api/tests/test_skydive_parity.py`

**Interfaces:**
- Produces in `takeover.py`: `class TakeoverGuard`:
  - `record_ai_move(x: int, y: int) -> None`
  - `should_ignore_cursor_delta(x: int, y: int, now_mono: float) -> bool`
  - `check_double_esc(now_mono: float) -> bool` (returns `True` if two `Esc` presses within `0.45s`)
  - `start(on_takeover: Callable[[str], None]) -> None`
  - `stop() -> None`
- Produces in `win_input.py`: `send_double_click(x, y, expected_hwnd=None, guard=None)`, `send_right_click(x, y, expected_hwnd=None, guard=None)`, `send_drag(x1, y1, x2, y2, steps=12, expected_hwnd=None, should_abort=None, guard=None)`, `send_hotkey(keys: List[str], expected_hwnd=None)`.

- [ ] **Step 1: Write failing tests for takeover race & double-`Esc` detection**

```python
from app.desktop.takeover import TakeoverGuard

def test_takeover_ignores_own_ai_moves_and_triggers_on_human_delta():
    g = TakeoverGuard()
    g.record_ai_move(500, 300, now_mono=10.0)
    assert g.should_ignore_cursor_delta(504, 303, now_mono=10.05) is True
    assert g.is_human_takeover(560, 300, last_pos=(504, 303), now_mono=10.05) is False
    assert g.is_human_takeover(560, 300, last_pos=(504, 303), now_mono=10.50) is True

def test_double_esc_window():
    g = TakeoverGuard()
    assert g.check_double_esc(1.0) is False
    assert g.check_double_esc(1.3) is True
    assert g.check_double_esc(2.5) is False
```

- [ ] **Step 2: Run test to verify it fails**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k takeover -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'app.desktop.takeover'`).

- [ ] **Step 3: Implement `takeover.py` and extend `win_input.py`**
In `takeover.py`, poll `GetCursorPos` + `GetAsyncKeyState(VK_ESCAPE)` in a daemon thread every 40 ms on Windows (clean no-op on non-Windows tests); trigger `on_takeover("double_esc")` or `on_takeover("mouse_move")`. In `win_input.py`, add `send_double_click`, `send_right_click`, `send_drag` (linear interpolation with per-step `should_abort()`), and `send_hotkey` (maps `ctrl`, `alt`, `shift`, `win`, letters, arrows, function keys; releases in reverse order in `finally:`).

- [ ] **Step 4: Run tests to verify pass**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k "takeover or double_esc" -v`
Expected: PASS.

- [ ] **Step 5: Commit**
`git add apps/api/app/desktop/takeover.py apps/api/app/desktop/win_input.py apps/api/tests/test_skydive_parity.py && git commit -m "feat(desktop): add global double-Esc/mouse takeover guard and drag/hotkey input"`

---

### Task 3: Fast Adaptive JPEG Capture Pipeline (`capture.py`)

**Files:**
- Modify: `apps/api/app/desktop/capture.py`
- Test: `apps/api/tests/test_skydive_parity.py`

**Interfaces:**
- Produces: `encode_frame_jpeg(png_or_rgb_bytes: bytes, max_width: int = 1280, quality: int = 70) -> bytes` and `capture_window_jpeg(hwnd: str, practice_renderer=None, max_width: int = 1280, quality: int = 70) -> Tuple[bytes, Dict[str, Any]]`.

- [ ] **Step 1: Write failing test for JPEG resizing, compression, and frame-skip hash**

```python
from app.desktop.capture import encode_frame_jpeg, render_practice_window_image

def test_encode_frame_jpeg_resizes_and_outputs_jpeg_header():
    png_bytes, _ = render_practice_window_image("Hello Live", 0)
    jpg = encode_frame_jpeg(png_bytes, max_width=480, quality=65)
    assert jpg[:2] == b"\xff\xd8"
    assert len(jpg) < len(png_bytes) * 1.5
```

- [ ] **Step 2: Run test to verify it fails**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k jpeg -v`
Expected: FAIL (`ImportError: cannot import name 'encode_frame_jpeg'`).

- [ ] **Step 3: Implement `encode_frame_jpeg` and `capture_window_jpeg` in `capture.py`**
Use Pillow `thumbnail((max_width, max_width))` with `Image.Resampling.LANCZOS`, save as JPEG with `optimize=True`, and expose `capture_window_jpeg` calling `render_practice_window_image` or `capture_window_client_area`.

- [ ] **Step 4: Run test to verify pass**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k jpeg -v`
Expected: PASS.

- [ ] **Step 5: Commit**
`git add apps/api/app/desktop/capture.py apps/api/tests/test_skydive_parity.py && git commit -m "feat(capture): add fast JPEG encoding for Gemini Live streaming"`

---

### Task 4: Capture-Excluded Native On-Screen Annotation Overlay (`overlay.py`)

**Files:**
- Create: `apps/api/app/desktop/overlay.py`
- Test: `apps/api/tests/test_skydive_parity.py`

**Interfaces:**
- Produces: `class ScreenOverlay`:
  - `WDA_EXCLUDEFROMCAPTURE = 0x00000011`
  - `show_annotation(kind: str, screen_x: int, screen_y: int, label: str = "", width: int = 0, height: int = 0, ttl_ms: int = 3500) -> Dict[str, Any]`
  - `set_status_pill(text: str, state: str = "idle") -> None`
  - `clear() -> None`
  - `snapshot_state() -> Dict[str, Any]` (also feeds the in-browser preview fallback)

- [ ] **Step 1: Write failing test for annotation state & TTL expiry (OS-independent)**

```python
from app.desktop.overlay import ScreenOverlay, WDA_EXCLUDEFROMCAPTURE

def test_overlay_annotation_lifecycle_and_capture_exclusion_flag():
    assert WDA_EXCLUDEFROMCAPTURE == 0x11
    ov = ScreenOverlay(headless=True)
    rec = ov.show_annotation("box", 100, 120, label="Click Settings", width=80, height=32, ttl_ms=1000)
    assert rec["label"] == "Click Settings"
    assert len(ov.snapshot_state()["annotations"]) == 1
    ov.clear()
    assert len(ov.snapshot_state()["annotations"]) == 0
```

- [ ] **Step 2: Run test to verify it fails**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k overlay -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'app.desktop.overlay'`).

- [ ] **Step 3: Implement `overlay.py`**
Run a lightweight Win32 layered topmost click-through window (`WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_TOOLWINDOW`) using `tkinter` / `ctypes` in a background thread when `headless=False` on Windows, immediately calling `SetWindowDisplayAffinity(hwnd, WDA_EXCLUDEFROMCAPTURE)`. Keep an in-memory thread-safe `snapshot_state()` so non-Windows/tests and the Web UI preview always stay in sync.

- [ ] **Step 4: Run test to verify pass**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k overlay -v`
Expected: PASS.

- [ ] **Step 5: Commit**
`git add apps/api/app/desktop/overlay.py apps/api/tests/test_skydive_parity.py && git commit -m "feat(overlay): add capture-excluded live annotation HUD and status pill"`

---

### Task 5: Gemini 4 Live Engine, `NON_BLOCKING` Tools & WebSocket Proxy

**Files:**
- Modify: `apps/api/app/core/config.py`
- Create: `apps/api/app/live/__init__.py`
- Create: `apps/api/app/live/tools.py`
- Create: `apps/api/app/live/session.py`
- Create: `apps/api/app/routers/live_router.py`
- Modify: `apps/api/app/main.py`
- Test: `apps/api/tests/test_skydive_parity.py`

**Interfaces:**
- Produces in `live/tools.py`: `build_live_tool_declarations() -> list[dict]` (all `behavior="NON_BLOCKING"`: `desktop_act`, `overlay_annotate`, `nexus_account_read`, `nexus_propose_action`, `session_pause`) and `execute_live_tool(name: str, args: dict, container, mode: str, hwnd: str) -> dict`.
- Produces in `live/session.py`: `class LiveCopilotSession` wrapping `genai.Client(api_key=..., http_options={"api_version": "v1beta"})` and `client.aio.live.connect(model="gemini-4-live", config=...)` with:
  - `send_audio(pcm16k_bytes: bytes)`
  - `send_frame(jpeg_bytes: bytes)` (skips identical SHA-256 frames)
  - `send_text(text: str)`
  - `update_mode(mode: str)` (mid-session `send_context_update`)
  - `handle_server_event(msg)` forwarding ALL parts (`inline_data` 24 kHz PCM, `input_transcription`, `output_transcription`, `interrupted`, `interaction_status`, `tool_call`, `go_away`, `usage_metadata`)
  - `close()` (always called on client disconnect or mute >0s)
- Produces in `live_router.py`: `WS /api/live/ws`, `GET /api/live/voices`, `GET /api/live/status`, `POST /api/live/stop`.

- [ ] **Step 1: Write failing tests for Live tool declarations, `NON_BLOCKING` contract, and event multiplexing**

```python
from app.live.tools import build_live_tool_declarations, execute_live_tool

def test_all_live_tools_are_non_blocking():
    decls = build_live_tool_declarations()
    names = {d["name"] for d in decls}
    assert {"desktop_act", "overlay_annotate", "nexus_account_read", "nexus_propose_action", "session_pause"} <= names
    assert all(d.get("behavior") == "NON_BLOCKING" for d in decls)

def test_live_tool_respects_guide_mode_and_never_leaks_secrets(tmp_path):
    from app.core.config import Settings
    from app.deps import AppContainer
    c = AppContainer(Settings(nexus_data_dir=str(tmp_path / "p"), nexus_use_keyring=False, nexus_scheduler_enabled=False))
    c.secrets.set_credentials("github", {"access_token": "ghp_TOPSECRET1234567890"})
    blocked = execute_live_tool("desktop_act", {"action": "click", "target": "Btn", "x": 0.5, "y": 0.5, "expected_change": "x", "reason": "y"}, c, mode="guide", hwnd="practice://window")
    assert blocked["allowed"] is False
    meta = execute_live_tool("nexus_account_read", {"platform": "github", "resource": "credentials_meta"}, c, mode="guide", hwnd="practice://window")
    assert "TOPSECRET" not in str(meta)
```

- [ ] **Step 2: Run test to verify it fails**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -k live_tool -v`
Expected: FAIL (`ModuleNotFoundError: No module named 'app.live'`).

- [ ] **Step 3: Implement `config.py` additions, `live/tools.py`, `live/session.py`, `routers/live_router.py`, and wire into `main.py`**
Key exact API details:
- `genai.Client(api_key=settings.gemini_api_key, http_options={"api_version": "v1beta"})`
- `types.LiveConnectConfig(response_modalities=[types.Modality.AUDIO], proactivity=types.ProactivityConfig(proactive_video=True), input_audio_transcription=types.AudioTranscriptionConfig(), output_audio_transcription=types.AudioTranscriptionConfig(), speech_config=..., tools=[...])`
- Include `session_resumption=types.SessionResumptionConfig()` and handle `msg.go_away` cleanly.
- If `thinking_level` in `{"low", "medium", "high"}`, set `thinking_config=types.ThinkingConfig(thinking_level=...)` and expose `interaction_status`.
- On `WS` auth: if `settings.nexus_remote_token` is set, require `?token=<token>` or `Authorization: Bearer <token>` before accepting.
- Always run `try: ... finally: await live_session.close()` and stop `TakeoverGuard` when WS closes.

- [ ] **Step 4: Run test suite to verify pass**
Run: `.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests/test_skydive_parity.py -v`
Expected: PASS.

- [ ] **Step 5: Commit**
`git add apps/api/app/core/config.py apps/api/app/live/ apps/api/app/routers/live_router.py apps/api/app/main.py apps/api/tests/test_skydive_parity.py && git commit -m "feat(live): add Gemini 4 Live WebSocket proxy with proactive video and non-blocking tools"`

---

### Task 6: Browser `AudioWorklet` (16 kHz PCM Mic + 24 kHz Playback Barge-In) & Live Co-Pilot UI

**Files:**
- Create: `apps/web/public/audio-processor.js`
- Create: `apps/web/src/hooks/useLiveSession.ts`
- Create: `apps/web/src/pages/LiveCopilotPage.tsx`
- Modify: `apps/web/src/App.tsx`

**Interfaces:**
- Produces in `useLiveSession.ts`: `useLiveSession()` returning `{ connected, listening, muted, mode, voice, status, inputTranscript, outputTranscript, events, elapsedSec, usageTokens, previewUrl, connect, disconnect, toggleMute, sendText, setMode, setVoice }`.
- Keyboard shortcuts in `LiveCopilotPage.tsx`: `Ctrl+D` toggles voice/text input; `Esc` twice stops session immediately.

- [ ] **Step 1: Create `apps/web/public/audio-processor.js`**
An `AudioWorkletProcessor` that buffers mono Float32 mic samples, downsamples from AudioContext rate to `16000 Hz`, converts to Int16 LE PCM, and posts ~100 ms (`1600` sample) `ArrayBuffer` chunks to the main thread.

- [ ] **Step 2: Create `apps/web/src/hooks/useLiveSession.ts`**
Connects to `ws://<host>/api/live/ws` (attaching Bearer token query param if present); requests `getUserMedia({ audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true } })`; streams base64 PCM chunks (`type: "audio"`); plays received 24 kHz Int16 PCM via scheduled `AudioBufferSourceNode`s; **immediately stops & clears all queued sources on `type: "interrupted"`**; **closes WS on mute** (so idle silent mic never hits 120s timeout or burns tokens) and reconnects cleanly on unmute.

- [ ] **Step 3: Create `apps/web/src/pages/LiveCopilotPage.tsx` and wire tab into `apps/web/src/App.tsx`**
Includes:
- Mode switcher: **`Guide Mode`** (annotations + voice, zero OS input) · **`Step-Approve`** (default) · **`Co-Pilot Live`** (opt-in continuous low-risk loop)
- Voice picker populated from `GET /api/live/voices` (preset voices) + Thinking mode toggle (`Fast / minimal` vs `Background Reasoning / low`)
- Start / Mute / Stop buttons, `Ctrl+D` voice/text input bar, live transcripts (User + NEXUS), live action/annotation event log, session duration & token counter, and headphone echo-warning badge.

- [ ] **Step 4: Build frontend to verify TypeScript & Vite**
Run: `Push-Location f:\NexusOS\apps\web; npm run build; Pop-Location`
Expected: `built in ~2s` with `0` errors.

- [ ] **Step 5: Commit**
`git add apps/web/public/audio-processor.js apps/web/src/hooks/useLiveSession.ts apps/web/src/pages/LiveCopilotPage.tsx apps/web/src/App.tsx && git commit -m "feat(web): add AudioWorklet live voice/video Co-Pilot tab"`

---

### Task 7: End-to-End Parity Verification & Privacy Audit

**Files:**
- Modify: `apps/api/tests/test_skydive_parity.py` (add WebSocket smoke test with mocked Live session)

- [ ] **Step 1: Add WebSocket disconnect cleanup & `GET /api/live/status` smoke test**
Assert `GET /api/live/status` returns `model: "gemini-4-live"`, `api_version: "v1beta"`, `overlay_capture_excluded: True`, and closing a WS client triggers upstream session cleanup.

- [ ] **Step 2: Run full test suite, frontend build, and git privacy check**
Run:
```powershell
.\apps\api\.venv\Scripts\python.exe -m pytest apps/api/tests -v
Push-Location apps/web; npm run build; Pop-Location
.\scripts\verify_gitignore.ps1
```
Expected: All pytest tests PASS, `vite build` exits `0`, `verify_gitignore.ps1` reports zero tracked secrets/personal files.

- [ ] **Step 3: Live manual smoke test (once user sets `GEMINI_API_KEY` in `personal/secrets/.env.local`)**
Test headphones + **Guide Mode** on Practice Window → confirm spoken voice reply, live annotation drawn **outside** captured frames, verbal barge-in stops audio instantly, physical mouse move / double-`Esc` pauses immediately, and silent mute cleanly closes session.

- [ ] **Step 4: Commit**
`git add apps/api/tests/test_skydive_parity.py && git commit -m "test: verify Skydive-parity live contracts and cleanup"`
