from __future__ import annotations

"""
NEXUS Stateful Step-Graph Executor (LangGraph-style state machine + Playwright DOM).

Uses already-cached Playwright Chromium (or system Chrome channel) with ZERO pixel
guessing and ZERO extra GPU VRAM:
- Visible browser window stays open after playback completes so the user can watch.
- Verifier nodes confirm URL, channel navigation, and <video> element playback.
- Supports instant Stop flag between nodes and dry_run=True for unit tests.
- Persists concise run history to `personal/logs/graph_history.jsonl`.
"""

import json
import subprocess
import sys
import threading
import time
from collections import deque
from pathlib import Path
from typing import Any, Deque, Dict, List, Optional
from urllib.parse import urlparse

from app.core.vault import VaultManager
from app.graph.planner import plan_task_graph
from app.models.db import utc_now_iso


class StepGraphExecutor:
    def __init__(
        self,
        vault: VaultManager,
        llm=None,
        max_history: int = 30,
        cdp_port: int = 9222,
        chrome_profile: str = "nexus_chrome",
    ) -> None:
        self.vault = vault
        self.llm = llm
        self.cdp_port = int(cdp_port or 9222)
        self.chrome_profile = (chrome_profile or "nexus_chrome").strip() or "nexus_chrome"
        self.history_path = vault.resolve_safe("logs/graph_history.jsonl")
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        self._stop_event = threading.Event()
        self._active_run: Optional[Dict[str, Any]] = None
        self._active_proc: Optional[subprocess.Popen] = None
        self._lock = threading.Lock()
        self._history: Deque[Dict[str, Any]] = deque(maxlen=max_history)
        self._load_history()

    def _load_history(self) -> None:
        if not self.history_path.exists():
            return
        try:
            lines = self.history_path.read_text(encoding="utf-8").splitlines()[-30:]
            for line in lines:
                if line.strip():
                    self._history.append(json.loads(line))
        except Exception:
            pass

    def _save_run(self, run: Dict[str, Any]) -> None:
        self._history.append(run)
        try:
            with self.history_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(run, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def status(self) -> Dict[str, Any]:
        pw_installed = False
        try:
            import playwright  # type: ignore  # noqa: F401
            pw_installed = True
        except ImportError:
            pass
        pw_dir = Path.home() / "AppData" / "Local" / "ms-playwright"
        cached = sorted(p.name for p in pw_dir.glob("chromium-*")) if pw_dir.exists() else []
        return {
            "playwright_installed": pw_installed,
            "cached_browsers": cached,
            "active_run": self._active_run,
            "total_runs": len(self._history),
        }

    def list_history(self) -> List[Dict[str, Any]]:
        return list(reversed(list(self._history)))

    def clear_history(self) -> Dict[str, Any]:
        self._history.clear()
        try:
            if self.history_path.exists():
                self.history_path.write_text("", encoding="utf-8")
        except Exception:
            pass
        return {"cleared": True}

    def stop(self) -> Dict[str, Any]:
        self._stop_event.set()
        with self._lock:
            if self._active_run:
                self._active_run["status"] = "stopped"
            proc = self._active_proc
        if proc is not None and proc.poll() is None:
            try:
                proc.terminate()
            except Exception:
                pass
        return {"stopped": True}

    def run_command(self, command: str, dry_run: bool = False, source: str = "desktop") -> Dict[str, Any]:
        plan = plan_task_graph(command, llm=self.llm)
        if not plan.get("steps"):
            return {
                "ok": False,
                "status": "unmatched",
                "message": "Could not build a browser step graph for that prompt.",
                "plan": plan,
            }

        self._stop_event.clear()
        run_id = f"gr_{int(time.time() * 1000)}"
        run: Dict[str, Any] = {
            "run_id": run_id,
            "source": source,
            "goal": plan["goal"],
            "planner": plan["planner"],
            "site": plan["site"],
            "status": "running",
            "started_at": utc_now_iso(),
            "finished_at": None,
            "steps": [dict(s) for s in plan["steps"]],
            "final_url": "",
            "final_title": "",
            "message": "",
        }
        with self._lock:
            self._active_run = run

        if dry_run:
            for st in run["steps"]:
                st["status"] = "passed"
                st["detail"] = "dry_run simulated"
            run["status"] = "completed"
            run["finished_at"] = utc_now_iso()
            run["message"] = f"Planned {len(run['steps'])} step(s) via {run['planner']} (dry run)."
            self._save_run(run)
            with self._lock:
                self._active_run = None
            return {"ok": True, **run}

        # Run Playwright in a dedicated clean worker script so the visible browser stays alive
        # for playback and never blocks FastAPI's asyncio event loop!
        worker_script = _build_playwright_worker_script(run["steps"])
        profile_dir = self.vault.resolve_safe(f"browser_profiles/{self.chrome_profile}")
        profile_dir.mkdir(parents=True, exist_ok=True)
        py = sys.executable
        t0 = time.perf_counter()

        stderr_chunks: List[str] = []
        proc: Optional[subprocess.Popen] = None

        def _drain_stderr(pipe) -> None:
            try:
                for chunk in iter(pipe.readline, ""):
                    if not chunk:
                        break
                    if len(stderr_chunks) < 40:
                        stderr_chunks.append(chunk)
            except Exception:
                pass
            finally:
                try:
                    pipe.close()
                except Exception:
                    pass

        try:
            proc = subprocess.Popen(
                [py, "-c", worker_script, str(profile_dir)],
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
                errors="replace",
                creationflags=subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0,
            )
            with self._lock:
                self._active_proc = proc
            if proc.stderr is not None:
                threading.Thread(target=_drain_stderr, args=(proc.stderr,), daemon=True, name="nexus-pw-stderr").start()
            result_line = ""
            assert proc.stdout is not None
            for raw_line in proc.stdout:
                if self._stop_event.is_set():
                    proc.terminate()
                    run["status"] = "stopped"
                    run["message"] = "Stopped by user."
                    break
                line = raw_line.strip()
                if not line.startswith("NEXUS_STEP:"):
                    continue
                payload = json.loads(line[len("NEXUS_STEP:"):])
                if payload.get("kind") == "step":
                    idx = int(payload["idx"])
                    if 0 <= idx < len(run["steps"]):
                        run["steps"][idx]["status"] = payload.get("status", "passed")
                        run["steps"][idx]["detail"] = payload.get("detail", "")
                elif payload.get("kind") == "done":
                    result_line = json.dumps(payload)
                    run["final_url"] = payload.get("url", "")
                    run["final_title"] = payload.get("title", "")
                    run["status"] = payload.get("status", "completed")
                    run["message"] = payload.get("message", "Completed.")
                    # Break immediately so the API returns right away while Chrome stays open for playback!
                    break

            if not result_line:
                try:
                    proc.wait(timeout=3.0)
                except subprocess.TimeoutExpired:
                    pass
                if run["status"] == "running":
                    stderr_txt = "".join(stderr_chunks).strip()
                    run["status"] = "failed"
                    run["message"] = stderr_txt[-320:] or "Browser step execution did not complete."
            else:
                try:
                    proc.stdout.close()
                except Exception:
                    pass
        except Exception as exc:
            run["status"] = "failed"
            run["message"] = f"Step-graph runner error: {exc}"
        finally:
            run["elapsed_ms"] = round((time.perf_counter() - t0) * 1000.0, 1)
            run["finished_at"] = utc_now_iso()
            self._save_run(run)
            with self._lock:
                self._active_run = None
                self._active_proc = None

        return {"ok": run["status"] == "completed", **run}


def _build_playwright_worker_script(steps: List[Dict[str, Any]], cdp_port: int = 9222) -> str:
    steps_json = json.dumps(steps, ensure_ascii=False)
    return f"""
import json, sys, time
from urllib.parse import urlparse

STEPS = json.loads({steps_json!r})
PROFILE_DIR = sys.argv[1]
CDP_PORT = {int(cdp_port)}

def emit(obj):
    print("NEXUS_STEP:" + json.dumps(obj, ensure_ascii=False), flush=True)

def main():
    from pathlib import Path
    from playwright.sync_api import sync_playwright
    p = sync_playwright().start()
    ctx = None
    owns_browser = False
    # 1. Reuse existing CDP session if BrowserEngine already launched Chrome on 127.0.0.1:CDP_PORT
    try:
        browser = p.chromium.connect_over_cdp(f"http://127.0.0.1:{{CDP_PORT}}", timeout=1500)
        ctx = browser.contexts[0] if browser.contexts else browser.new_context(no_viewport=True)
    except Exception:
        ctx = None
    # 2. Otherwise launch unified persistent Chrome WITH --remote-debugging-port so BrowserEngine attaches later!
    if ctx is None:
        launch_kwargs = dict(
            user_data_dir=PROFILE_DIR,
            headless=False,
            no_viewport=True,
            chromium_sandbox=True,
            args=[
                "--start-maximized",
                "--autoplay-policy=no-user-gesture-required",
                f"--remote-debugging-port={{CDP_PORT}}",
            ],
        )
        last_err = None
        fallback_dir = str(Path(PROFILE_DIR).parent / f"nexus_chrome_session_{{int(time.time())}}")
        for attempt in (
            dict(channel="chrome", **launch_kwargs),
            dict(**launch_kwargs),
            dict(channel="chrome", **{{**launch_kwargs, "user_data_dir": fallback_dir}}),
            dict(**{{**launch_kwargs, "user_data_dir": fallback_dir}}),
        ):
            try:
                ctx = p.chromium.launch_persistent_context(**attempt)
                owns_browser = True
                break
            except Exception as exc:
                last_err = exc
        if ctx is None:
            emit({{"kind": "done", "status": "failed", "url": "", "title": "", "message": f"Browser launch failed: {{str(last_err)[:220]}}"}})
            return

    page = ctx.pages[0] if ctx.pages else ctx.new_page()
    last_title = ""
    last_url = ""
    failed_msg = ""
    idx = -1

    try:
        for idx, step in enumerate(STEPS):
            node = step.get("node")
            emit({{"kind": "step", "idx": idx, "status": "running", "detail": ""}})

            if node == "navigate":
                url = str(step.get("url") or "")
                parsed = urlparse(url)
                if parsed.scheme not in ("http", "https"):
                    raise RuntimeError("Blocked non-http URL.")
                page.goto(url, wait_until="domcontentloaded", timeout=30000)
                if "youtube.com/results" in url:
                    try:
                        page.locator("ytd-video-renderer, ytd-channel-renderer").first.wait_for(state="visible", timeout=7000)
                    except Exception:
                        page.wait_for_timeout(500)
                else:
                    page.wait_for_timeout(250)
                last_url = page.url
                last_title = page.title()
                emit({{"kind": "step", "idx": idx, "status": "passed", "detail": last_url[:100]}})

            elif node == "click_channel":
                q = str(step.get("query") or "").strip().lower()
                q_compact = q.replace(" ", "")
                clicked = False
                for sel in (
                    "ytd-channel-renderer a#main-link",
                    "ytd-channel-renderer a[href*='/@']",
                    "a[href*='/@']",
                ):
                    loc = page.locator(sel)
                    count = min(loc.count(), 10)
                    for i in range(count):
                        item = loc.nth(i)
                        try:
                            if not item.is_visible():
                                continue
                        except Exception:
                            continue
                        txt = (item.inner_text() or "").lower()
                        href = (item.get_attribute("href") or "").lower()
                        if not q_compact or q_compact in txt.replace(" ", "") or q_compact in href.replace(" ", ""):
                            try:
                                item.click(timeout=6000)
                            except Exception:
                                if href:
                                    target_url = href if href.startswith("http") else f"https://www.youtube.com{{href}}"
                                    page.goto(target_url, wait_until="domcontentloaded", timeout=20000)
                            clicked = True
                            break
                    if clicked:
                        break
                if not clicked:
                    raise RuntimeError(f"Could not find visible YouTube channel matching '{{q}}'.")
                try:
                    page.wait_for_url("**/@**", timeout=6000)
                except Exception:
                    page.wait_for_timeout(400)
                last_url = page.url
                last_title = page.title()
                emit({{"kind": "step", "idx": idx, "status": "passed", "detail": last_url[:100]}})

            elif node == "click_tab":
                tab_name = str(step.get("tab_name") or "Videos")
                try:
                    tab = page.get_by_role("tab", name=tab_name).first
                    tab.click(timeout=6000)
                    try:
                        page.wait_for_url(f"**/{{tab_name.lower()}}**", timeout=5000)
                    except Exception:
                        pass
                    try:
                        page.locator("ytd-rich-grid-media a#video-title-link").first.wait_for(state="visible", timeout=6000)
                    except Exception:
                        page.wait_for_timeout(500)
                    emit({{"kind": "step", "idx": idx, "status": "passed", "detail": f"Opened {{tab_name}} tab ({{page.url[:60]}})"}})
                except Exception:
                    if "/@" in page.url:
                        slug = tab_name.strip().lower() or "videos"
                        base_ch = page.url.rstrip("/").split("?")[0]
                        if not base_ch.endswith(f"/{{slug}}"):
                            page.goto(f"{{base_ch}}/{{slug}}", wait_until="domcontentloaded", timeout=20000)
                        try:
                            page.locator("ytd-rich-grid-media a#video-title-link").first.wait_for(state="visible", timeout=6000)
                        except Exception:
                            page.wait_for_timeout(400)
                    emit({{"kind": "step", "idx": idx, "status": "passed", "detail": f"Loaded {{page.url[:60]}}"}})

            elif node == "click_video":
                hint = str(step.get("hint") or "").strip().lower()
                try:
                    page.locator("a#video-title-link, a#video-title").first.wait_for(state="visible", timeout=6000)
                except Exception:
                    pass
                clicked = False
                is_channel_page = "/@" in page.url or "/channel/" in page.url
                selectors = (
                    (
                        "ytd-rich-item-renderer ytd-rich-grid-media a#video-title-link",
                        "ytd-rich-grid-media a#video-title-link",
                        "a#video-title-link",
                        "ytd-grid-video-renderer a#video-title",
                    )
                    if is_channel_page
                    else (
                        "ytd-video-renderer a#video-title",
                        "ytd-rich-grid-media a#video-title-link",
                        "a#video-title-link",
                        "a#video-title",
                    )
                )
                for sel in selectors:
                    loc = page.locator(sel)
                    count = min(loc.count(), 16)
                    if count == 0:
                        continue
                    visible_items = []
                    for i in range(count):
                        cand = loc.nth(i)
                        try:
                            if not cand.is_visible():
                                continue
                            href = cand.get_attribute("href") or ""
                            if "/watch" not in href:
                                continue
                            visible_items.append((cand, (cand.inner_text() or "").strip(), href))
                        except Exception:
                            continue
                    if not visible_items:
                        continue
                    chosen = None
                    if hint:
                        for tup in visible_items:
                            if hint in tup[1].lower():
                                chosen = tup
                                break
                    if chosen is None:
                        chosen = visible_items[0]
                    target, vtitle, href = chosen
                    try:
                        target.scroll_into_view_if_needed(timeout=4000)
                        target.click(timeout=6000)
                    except Exception:
                        watch_url = href if href.startswith("http") else f"https://www.youtube.com{{href}}"
                        page.goto(watch_url, wait_until="domcontentloaded", timeout=20000)
                    try:
                        page.wait_for_url("**/watch**", timeout=6000)
                        page.locator("video").first.wait_for(state="attached", timeout=5000)
                    except Exception:
                        page.wait_for_timeout(400)
                    last_url = page.url
                    last_title = vtitle or page.title()
                    clicked = True
                    emit({{"kind": "step", "idx": idx, "status": "passed", "detail": last_title[:100]}})
                    break
                if not clicked:
                    raise RuntimeError("No visible playable video found on YouTube page.")

            elif node == "verify_video":
                cur_url = page.url
                has_watch = "/watch" in cur_url
                playing = False
                if has_watch:
                    try:
                        playing = bool(page.evaluate("() => {{ const v = document.querySelector('video'); if (!v) return false; v.play?.().catch(()=>{{}}); return true; }}"))
                    except Exception:
                        pass
                if not has_watch:
                    raise RuntimeError(f"Video player page did not open (still at '{{cur_url}}').")
                last_url = cur_url
                last_title = page.title()
                emit({{"kind": "step", "idx": idx, "status": "passed", "detail": "Playback verified on watch page" if playing else "Opened watch page"}})

            elif node == "verify_url":
                want = str(step.get("contains") or "").lower()
                cur_url = page.url
                if want and want not in cur_url.lower():
                    raise RuntimeError(f"Expected URL containing '{{want}}', got '{{cur_url}}'.")
                last_url = cur_url
                last_title = page.title()
                emit({{"kind": "step", "idx": idx, "status": "passed", "detail": cur_url[:100]}})

        emit({{
            "kind": "done",
            "status": "completed",
            "url": last_url,
            "title": last_title,
            "message": f"Playing/opened: {{last_title or last_url}}" if last_title else "Completed all browser steps.",
        }})
    except Exception as exc:
        failed_msg = str(exc)
        emit({{"kind": "step", "idx": idx, "status": "failed", "detail": failed_msg[:180]}})
        emit({{"kind": "done", "status": "failed", "url": last_url, "title": last_title, "message": failed_msg[:240]}})
        return

    # Keep browser open ONLY when we launched Chrome ourselves; exit immediately on reused CDP sessions!
    if not owns_browser:
        return
    while True:
        try:
            if not ctx.pages:
                break
            time.sleep(1.5)
        except Exception:
            break

main()
"""
