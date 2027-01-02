from __future__ import annotations

"""
NEXUS Persistent Chrome CDP BrowserEngine + Playwright `aria_snapshot(mode='ai')`.

Gives any tool-calling LLM a compact semantic text view of ANY webpage (~5-20x smaller
than raw HTML, 0 extra GPU VRAM) with deterministic element refs (`e1`, `e2`, ...):
- Reuses one Chrome/Chromium session over CDP (--remote-debugging-port) instead of
  cold-launching a new browser process per command.
- Blocks non-http(s) URLs and refuses to type into password inputs.
- Pauses cleanly on CAPTCHA / 2FA / checkout pages via BrowserSessionManager.
"""

import re
import shutil
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import urlparse

from app.browser.session_manager import BrowserSessionManager
from app.core.vault import VaultManager

_INTERACTIVE_ROLES = frozenset({
    "link", "button", "textbox", "searchbox", "combobox",
    "tab", "checkbox", "radio", "menuitem", "switch", "option",
})

_ARIA_LINE_RE = re.compile(
    r'^(\s*-\s+)([a-z]+)(?:\s+"([^"]*)")?(.*)$'
)


def parse_aria_snapshot_with_refs(
    raw_yaml: str,
    max_refs: int = 80,
    max_chars: int = 4500,
) -> Tuple[str, Dict[str, Dict[str, str]]]:
    """
    Annotate Playwright's `aria_snapshot(mode='ai')` YAML lines with short deterministic
    refs (`[e1]`, `[e2]`, ...) for interactive roles so small local LLMs can act accurately.
    """
    refs: Dict[str, Dict[str, str]] = {}
    out_lines: List[str] = []
    idx = 0
    total_chars = 0

    for line in (raw_yaml or "").splitlines():
        if not line.strip():
            continue
        m = _ARIA_LINE_RE.match(line)
        annotated = line
        if m and idx < max_refs:
            prefix, role, name, rest = m.group(1), m.group(2), m.group(3) or "", m.group(4) or ""
            if role in _INTERACTIVE_ROLES and (name or role in {"textbox", "searchbox", "combobox"}):
                idx += 1
                ref_id = f"e{idx}"
                refs[ref_id] = {"role": role, "name": name}
                annotated = f"{prefix}[{ref_id}] {role}" + (f' "{name}"' if name else "") + rest
        if total_chars + len(annotated) + 1 > max_chars:
            out_lines.append("... (truncated)")
            break
        out_lines.append(annotated)
        total_chars += len(annotated) + 1

    return "\n".join(out_lines), refs


def _validate_http_url(url: str) -> str:
    cleaned = (url or "").strip()
    if not cleaned:
        raise ValueError("URL is required.")
    if not cleaned.startswith(("http://", "https://")) and "." in cleaned and "://" not in cleaned:
        cleaned = "https://" + cleaned
    parsed = urlparse(cleaned)
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise ValueError(f"Blocked non-http(s) URL: '{url}'.")
    # Reject truncated/malformed Google search URLs like "https://www.google.com/s"
    if "google." in parsed.netloc.lower() and parsed.path.rstrip("/") == "/s" and not parsed.query:
        raise ValueError(f"Rejected truncated Google URL: '{cleaned}'. Use https://www.google.com/search?q=...")
    return cleaned


def _find_chrome_exe() -> Optional[str]:
    candidates = [
        shutil.which("chrome"),
        shutil.which("google-chrome"),
        r"C:\Program Files\Google\Chrome\Application\chrome.exe",
        r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
        shutil.which("msedge"),
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
    ]
    for path in candidates:
        if path and Path(path).exists():
            return str(path)
    return None


class BrowserEngine:
    """Thread-safe persistent Playwright CDP browser controller with ARIA snapshot refs."""

    def __init__(
        self,
        vault: VaultManager,
        cdp_port: int = 9222,
        chrome_profile: str = "nexus_chrome",
        chrome_profile_dir: str = "",
    ) -> None:
        self.vault = vault
        self.cdp_port = int(cdp_port or 9222)
        override_dir = (chrome_profile_dir or "").strip()
        if override_dir:
            self.profile_dir = Path(override_dir).expanduser().resolve()
        else:
            prof = (chrome_profile or "nexus_chrome").strip() or "nexus_chrome"
            self.profile_dir = vault.resolve_safe(f"browser_profiles/{prof}")
        self.profile_dir.mkdir(parents=True, exist_ok=True)
        self.session_mgr = BrowserSessionManager(vault)
        self._stop_event = threading.Event()
        self._refs: Dict[str, Dict[str, str]] = {}
        self._last_url: str = ""
        self._last_title: str = ""
        self._lock = threading.Lock()
        self.cleanup_stale_session_dirs()

    def cleanup_stale_session_dirs(self, max_age_hours: float = 24.0) -> int:
        """Delete orphaned `nexus_chrome_session_*` fallback profile folders older than max_age_hours."""
        parent = self.profile_dir.parent
        if not parent.exists():
            return 0
        cutoff = time.time() - (max_age_hours * 3600.0)
        removed = 0
        for d in parent.glob("nexus_chrome_session_*"):
            if not d.is_dir():
                continue
            try:
                if d.stat().st_mtime < cutoff:
                    shutil.rmtree(d, ignore_errors=True)
                    removed += 1
            except Exception:
                pass
        return removed

    def stop(self) -> None:
        self._stop_event.set()

    def reset_stop(self) -> None:
        self._stop_event.clear()

    def _cdp_endpoint(self) -> str:
        return f"http://127.0.0.1:{self.cdp_port}"

    def _is_cdp_alive(self) -> bool:
        import urllib.request

        try:
            with urllib.request.urlopen(f"{self._cdp_endpoint()}/json/version", timeout=0.6) as r:
                return r.status == 200
        except Exception:
            return False

    def _ensure_cdp_browser(self) -> bool:
        """Attach to existing Chrome CDP session or launch Chrome cleanly with remote debugging."""
        if self._is_cdp_alive():
            return True
        exe = _find_chrome_exe()
        if not exe:
            return False
        args = [
            exe,
            f"--remote-debugging-port={self.cdp_port}",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--start-maximized",
            "--autoplay-policy=no-user-gesture-required",
        ]
        try:
            creation = subprocess.CREATE_NO_WINDOW if sys.platform == "win32" else 0
            subprocess.Popen(
                args,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                close_fds=True,
                creationflags=creation,
            )
            deadline = time.monotonic() + 8.0
            while time.monotonic() < deadline:
                if self._stop_event.is_set():
                    return False
                if self._is_cdp_alive():
                    return True
                time.sleep(0.2)
        except Exception:
            return False
        return self._is_cdp_alive()

    def _with_page(self, fn):
        """Connect briefly via Playwright CDP (never leaves orphaned worker processes or pipe deadlocks)."""
        if self._stop_event.is_set():
            return {"ok": False, "status": "stopped", "error": "Stopped by user."}
        with self._lock:
            if not self._ensure_cdp_browser():
                return {"ok": False, "error": "Could not start or attach to Chrome CDP browser."}
            from playwright.sync_api import sync_playwright

            with sync_playwright() as p:
                browser = p.chromium.connect_over_cdp(self._cdp_endpoint(), timeout=6000)
                ctx = browser.contexts[0] if browser.contexts else browser.new_context(no_viewport=True)
                page = ctx.pages[-1] if ctx.pages else ctx.new_page()
                return fn(ctx, page)

    def _check_password_or_pause(self, page, locator=None) -> Optional[Dict[str, Any]]:
        url = str(getattr(page, "url", "") or "")
        if self.session_mgr.should_pause_for_human(url):
            return {
                "ok": False,
                "paused": True,
                "error": f"Paused for human takeover on sensitive page ({url[:80]}).",
            }
        if locator is not None:
            try:
                itype = (locator.get_attribute("type") or "").lower()
                if itype == "password":
                    return {
                        "ok": False,
                        "blocked": True,
                        "error": "Blocked by NEXUS safety policy: refusing to type into a password field.",
                    }
            except Exception:
                pass
        return None

    def open_url(self, url: str, new_tab: bool = False) -> Dict[str, Any]:
        safe_url = _validate_http_url(url)

        def _run(ctx, page):
            target = ctx.new_page() if new_tab else page
            target.goto(safe_url, wait_until="domcontentloaded", timeout=25000)
            target.bring_to_front()
            self._last_url = target.url
            self._last_title = target.title()
            return {"ok": True, "url": self._last_url, "title": self._last_title}

        return self._with_page(_run)

    def snapshot(self, max_chars: int = 4500) -> Dict[str, Any]:
        def _run(_ctx, page):
            raw = page.locator("body").aria_snapshot(mode="ai", timeout=5000)
            text, refs = parse_aria_snapshot_with_refs(raw, max_chars=max_chars)
            self._refs = refs
            self._last_url = page.url
            self._last_title = page.title()
            return {
                "ok": True,
                "url": self._last_url,
                "title": self._last_title,
                "ref_count": len(refs),
                "snapshot": text,
            }

        return self._with_page(_run)

    def act(
        self,
        action: str,
        *,
        ref: Optional[str] = None,
        text: Optional[str] = None,
        key: Optional[str] = None,
        delta: int = 0,
    ) -> Dict[str, Any]:
        act = (action or "").strip().lower()

        def _resolve_locator(page, ref_id: str):
            info = self._refs.get(ref_id)
            if not info:
                raise ValueError(f"Unknown ref '{ref_id}'. Call browser_snapshot first.")
            role = info["role"]
            name = info["name"]
            if name:
                return page.get_by_role(role, name=name).first
            return page.get_by_role(role).first

        def _run(ctx, page):
            guard = self._check_password_or_pause(page)
            if guard:
                return guard

            if act == "back":
                page.go_back(wait_until="domcontentloaded", timeout=15000)
            elif act == "forward":
                page.go_forward(wait_until="domcontentloaded", timeout=15000)
            elif act == "refresh":
                page.reload(wait_until="domcontentloaded", timeout=15000)
            elif act == "new_tab":
                p2 = ctx.new_page()
                p2.bring_to_front()
                page = p2
            elif act == "close_tab":
                if len(ctx.pages) > 1:
                    page.close()
                    page = ctx.pages[-1]
                else:
                    page.goto("about:blank")
            elif act == "scroll":
                step = (delta or -4) * 140
                page.mouse.wheel(0, -step if step else 500)
            elif act == "press":
                if not key:
                    return {"ok": False, "error": "key is required for press action."}
                page.keyboard.press(key)
            elif act == "pause_media":
                toggled = page.evaluate(
                    "() => { const v = document.querySelector('video, audio'); if (!v) return false; "
                    "if (v.paused) { v.play?.().catch(()=>{}); return 'playing'; } else { v.pause(); return 'paused'; } }"
                )
                return {"ok": bool(toggled), "media_state": toggled or "none", "url": page.url}
            elif act in {"click", "fill", "type"}:
                if not ref:
                    return {"ok": False, "error": f"ref is required for '{act}' action."}
                loc = _resolve_locator(page, ref)
                pw_guard = self._check_password_or_pause(page, loc)
                if pw_guard:
                    return pw_guard
                if act == "click":
                    loc.click(timeout=6000)
                elif act == "fill":
                    loc.fill(str(text or ""), timeout=6000)
                else:
                    loc.type(str(text or ""), delay=10, timeout=8000)
            else:
                return {"ok": False, "error": f"Unsupported browser action: '{act}'."}

            self._last_url = page.url
            self._last_title = page.title()
            return {"ok": True, "action": act, "url": self._last_url, "title": self._last_title}

        try:
            return self._with_page(_run)
        except Exception as exc:
            return {"ok": False, "error": str(exc)[:240]}

    def extract_text(self, max_chars: int = 4000) -> Dict[str, Any]:
        def _run(_ctx, page):
            txt = page.evaluate(
                "() => { const clone = document.body.cloneNode(true); "
                "clone.querySelectorAll('script,style,noscript,svg').forEach(n => n.remove()); "
                "return (clone.innerText || '').replace(/\\n{3,}/g, '\\n\\n').trim(); }"
            )
            self._last_url = page.url
            self._last_title = page.title()
            return {
                "ok": True,
                "url": self._last_url,
                "title": self._last_title,
                "text": str(txt or "")[:max_chars],
            }

        return self._with_page(_run)

    def list_tabs(self) -> Dict[str, Any]:
        def _run(ctx, _page):
            tabs = [
                {"index": i, "url": pg.url, "title": pg.title()[:80]}
                for i, pg in enumerate(ctx.pages)
            ]
            return {"ok": True, "tabs": tabs}

        return self._with_page(_run)

    def play_matching_media(self, title_query: str) -> Dict[str, Any]:
        """
        Find and play matching media/video/song/episode/movie on ANY website open in Chrome.
        - On YouTube: uses optimized YouTube selectors + `/watch` verification.
        - On ANY other website (Spotify, Netflix, SoundCloud, Vimeo, Twitch, Prime, Hotstar,
          news/course/generic HTML5 sites): stays on the current site, searches visible
          interactive elements & media cards, clicks the best match (or its play button),
          and falls back to the site's own search box if present.
        """
        q = (title_query or "").strip().lower()
        tokens = [t for t in re.findall(r"[a-z0-9]+", q) if len(t) >= 2]
        if not tokens:
            return {"ok": False, "error": "Media title query is required."}

        def _score_text(text_val: str, href_val: str = "", aria_val: str = "") -> int:
            t_low = (text_val or "").lower()
            h_low = (href_val or "").lower()
            a_low = (aria_val or "").lower()
            combined = f"{t_low} {a_low}"
            hits = sum(1 for tok in tokens if tok in combined)
            if hits == 0:
                return 0
            score = hits * 2
            if q in combined:
                score += 4
            if any(k in a_low for k in ("play", "watch", "listen")):
                score += 2
            if any(k in h_low for k in ("/watch", "/video", "/track", "/episode", "/movie", "/show", "/play", "/stream", "/listen")):
                score += 2
            return score

        def _try_play_dom_media(page) -> bool:
            try:
                return bool(
                    page.evaluate(
                        "() => { const list = Array.from(document.querySelectorAll('video, audio')); "
                        "let started = false; for (const m of list) { try { m.play?.().catch(()=>{}); started = true; } catch (e) {} } "
                        "return started; }"
                    )
                )
            except Exception:
                return False

        def _click_best_on_page(page, is_yt: bool) -> Optional[Dict[str, Any]]:
            selectors = (
                (
                    "ytd-rich-grid-media a#video-title-link",
                    "ytd-video-renderer a#video-title",
                    "a#video-title-link",
                    "a#video-title",
                    "a[href*='/watch?v=']",
                )
                if is_yt
                else (
                    "button[aria-label*='play' i]",
                    "a[aria-label*='play' i]",
                    "[data-testid*='play' i]",
                    "a[href*='/watch'], a[href*='/video'], a[href*='/track'], a[href*='/episode'], a[href*='/movie'], a[href*='/show']",
                    "a[href], button, [role='button'], [role='link']",
                )
            )
            candidates = []
            for sel in selectors:
                loc = page.locator(sel)
                count = min(loc.count(), 40 if not is_yt else 25)
                for i in range(count):
                    el = loc.nth(i)
                    try:
                        if not el.is_visible():
                            continue
                        href = el.get_attribute("href") or ""
                        if is_yt and "/watch" not in href:
                            continue
                        aria = el.get_attribute("aria-label") or ""
                        title_attr = el.get_attribute("title") or ""
                        inner = (el.inner_text() or "").strip()[:140]
                        if title_attr:
                            label = title_attr.strip()
                        elif aria and (not inner or inner.lower() in {"play", "watch", "listen", "open"} or len(aria) > len(inner)):
                            label = aria.strip()
                        else:
                            label = (inner or aria).strip()
                        if not label:
                            continue
                        sc = _score_text(label, href, aria)
                        if sc > 0:
                            candidates.append((sc, el, label, href))
                    except Exception:
                        continue
                if candidates and (is_yt or max(c[0] for c in candidates) >= 4):
                    break

            # Secondary generic card scan (finds a matching card container and clicks its play button/link)
            if not candidates and not is_yt:
                card_loc = page.locator("article, li, [role='listitem'], [class*='card' i], [class*='track' i], [class*='video' i], [class*='episode' i]")
                ccount = min(card_loc.count(), 35)
                for i in range(ccount):
                    card = card_loc.nth(i)
                    try:
                        if not card.is_visible():
                            continue
                        ctxt = (card.inner_text() or "").strip()[:180]
                        sc = _score_text(ctxt)
                        if sc <= 0:
                            continue
                        play_btn = card.locator("button[aria-label*='play' i], [data-testid*='play' i], a[href], button").first
                        if play_btn.count() > 0 and play_btn.is_visible():
                            href = play_btn.get_attribute("href") or ""
                            candidates.append((sc, play_btn, ctxt.splitlines()[0][:80], href))
                    except Exception:
                        continue

            if not candidates:
                return None

            candidates.sort(key=lambda x: x[0], reverse=True)
            _score, best_el, best_title, best_href = candidates[0]
            try:
                best_el.scroll_into_view_if_needed(timeout=4000)
                best_el.click(timeout=6000)
            except Exception:
                if best_href and best_href.startswith(("http://", "https://", "/")):
                    from urllib.parse import urljoin

                    page.goto(urljoin(page.url, best_href), wait_until="domcontentloaded", timeout=20000)
                else:
                    return None
            if is_yt:
                try:
                    page.wait_for_url("**/watch**", timeout=6000)
                except Exception:
                    pass
            else:
                page.wait_for_timeout(900)
            media_started = _try_play_dom_media(page)
            self._last_url = page.url
            self._last_title = best_title or page.title()
            if is_yt and "/watch" not in self._last_url:
                return {"ok": False, "url": self._last_url, "error": f"Clicked '{best_title}', but watch page did not open."}
            return {
                "ok": True,
                "url": self._last_url,
                "title": self._last_title,
                "media_started": media_started,
                "message": f"Playing: {self._last_title}",
            }

        def _try_in_site_search(page) -> bool:
            for sel in ("input[type='search']", "input[placeholder*='search' i]", "[role='searchbox']", "input[aria-label*='search' i]"):
                try:
                    sbox = page.locator(sel).first
                    if sbox.count() > 0 and sbox.is_visible():
                        sbox.click(timeout=3000)
                        sbox.fill(title_query, timeout=3000)
                        sbox.press("Enter", timeout=3000)
                        page.wait_for_timeout(1200)
                        return True
                except Exception:
                    continue
            return False

        def _run(_ctx, page):
            from urllib.parse import quote_plus

            cur_url = page.url or ""
            is_yt = "youtube.com" in cur_url.lower()

            # 1. Try clicking matching media directly on the current page (works on ANY website!)
            direct = _click_best_on_page(page, is_yt=is_yt)
            if direct is not None and direct.get("ok"):
                return direct

            # 2. Not visible on current page -> use the site's OWN search box (never kicks user to YouTube!)
            if not is_yt and _try_in_site_search(page):
                after_search = _click_best_on_page(page, is_yt=False)
                if after_search is not None:
                    return after_search

            # 3. YouTube-only URL search fallback when on YouTube or blank tab
            if is_yt or not cur_url or cur_url.startswith("about:"):
                page.goto(f"https://www.youtube.com/results?search_query={quote_plus(title_query)}", wait_until="domcontentloaded", timeout=20000)
                try:
                    page.locator("ytd-video-renderer a#video-title").first.wait_for(state="visible", timeout=7000)
                    retry = _click_best_on_page(page, is_yt=True)
                    if retry is not None:
                        return retry
                except Exception:
                    pass

            return {"ok": False, "url": page.url, "error": f"No playable item matching '{title_query}' found on {page.title() or page.url}."}

        return self._with_page(_run)

    def play_matching_video(self, title_query: str) -> Dict[str, Any]:
        """Backward-compatible wrapper delegating to universal `play_matching_media()`."""
        return self.play_matching_media(title_query)

    def switch_tab(self, index: int) -> Dict[str, Any]:
        def _run(ctx, _page):
            if not (0 <= index < len(ctx.pages)):
                return {"ok": False, "error": f"Tab index {index} out of range (0..{len(ctx.pages)-1})."}
            pg = ctx.pages[index]
            pg.bring_to_front()
            self._last_url = pg.url
            self._last_title = pg.title()
            return {"ok": True, "index": index, "url": self._last_url, "title": self._last_title}

        return self._with_page(_run)

    def download_attachment(
        self,
        *,
        click_selector: str = "",
        dest_dir: str | Path,
        allowed_extensions: Optional[List[str]] = None,
        max_mb: float = 25.0,
        timeout_ms: int = 15000,
    ) -> Dict[str, Any]:
        """Download an attachment into an isolated quarantine folder with extension & %PDF- checks."""
        from app.core.hooks import ALLOWED_DOWNLOAD_EXTENSIONS, BLOCKED_EXTENSIONS, sha256_file

        allow = {
            (e.lower() if e.lower().startswith(".") else f".{e.lower()}")
            for e in (allowed_extensions or [".pdf"])
        }
        if allow & BLOCKED_EXTENSIONS:
            return {"ok": False, "blocked": True, "error": "Blocked dangerous extension requested."}
        if not allow.issubset(ALLOWED_DOWNLOAD_EXTENSIONS):
            return {"ok": False, "blocked": True, "error": "Extension outside download allowlist."}

        dest = Path(dest_dir)
        dest.mkdir(parents=True, exist_ok=True)

        def _run(_ctx, page):
            if not click_selector:
                return {"ok": False, "error": "click_selector is required for download_attachment."}
            with page.expect_download(timeout=timeout_ms) as dl_info:
                page.locator(click_selector).first.click(timeout=5000)
            download = dl_info.value
            suggested = Path(download.suggested_filename or "attachment.bin").name
            ext = Path(suggested).suffix.lower()
            if ext in BLOCKED_EXTENSIONS or ext not in allow:
                try:
                    download.cancel()
                except Exception:
                    pass
                return {"ok": False, "blocked": True, "error": f"Rejected attachment extension '{ext}'."}
            target = dest / f"{int(time.time())}_{suggested}"
            download.save_as(str(target))
            size = target.stat().st_size
            if size == 0 or size > int(max_mb * 1024 * 1024):
                target.unlink(missing_ok=True)
                return {"ok": False, "blocked": True, "error": "Attachment empty or exceeds size limit."}
            if ext == ".pdf":
                with target.open("rb") as fh:
                    if fh.read(5) != b"%PDF-":
                        target.unlink(missing_ok=True)
                        return {"ok": False, "blocked": True, "error": "Rejected fake PDF (invalid magic header)."}
            return {
                "ok": True,
                "file_path": str(target),
                "filename": target.name,
                "bytes": size,
                "sha256": sha256_file(target),
            }

        return self._with_page(_run)

    def read_new_whatsapp_messages(self, seen_ids: Optional[set[str]] = None) -> Dict[str, Any]:
        """Read-only WhatsApp Web DOM observer (never sends replies, never feeds message text to LLM)."""
        seen = set(seen_ids or set())

        def _run(_ctx, page):
            if "web.whatsapp.com" not in (page.url or "").lower():
                return {"ok": False, "status": "wrong_site", "error": "Active tab is not WhatsApp Web."}
            # Pause cleanly on QR login screen
            try:
                if page.locator("canvas[aria-label*='Scan' i], div[data-ref]").count() > 0:
                    return {"ok": False, "status": "waiting_login", "error": "Scan WhatsApp Web QR code manually to continue."}
            except Exception:
                pass

            rows = page.locator("div[data-id]")
            count = min(rows.count(), 40)
            new_items: List[Dict[str, Any]] = []
            for idx in range(count):
                try:
                    el = rows.nth(idx)
                    msg_id = (el.get_attribute("data-id") or "").strip()
                    if not msg_id or msg_id in seen:
                        continue
                    has_pdf = el.locator("span[title$='.pdf' i], a[href$='.pdf' i], div[title*='.pdf' i]").count() > 0
                    new_items.append({
                        "id": msg_id,
                        "has_pdf": has_pdf,
                        "selector": f"div[data-id='{msg_id}'] span[title$='.pdf' i]",
                    })
                except Exception:
                    continue
            return {"ok": True, "status": "watching", "new_messages": new_items}

        return self._with_page(_run)

    def send_whatsapp_document(
        self,
        file_path: Path,
        *,
        self_chat_query: str = "Message yourself",
        caption: str = "",
        timeout_ms: int = 20000,
    ) -> Dict[str, Any]:
        """Attach & send a pre-validated document to the user's configured WhatsApp Web self-chat ONLY.

        Operates via Playwright DOM (`set_input_files`), so it works even if Windows is locked,
        and pauses cleanly with `status='waiting_login'` when WhatsApp shows the QR login screen.
        """
        target = Path(file_path).resolve()
        if not target.is_file():
            return {"ok": False, "status": "missing_file", "error": f"File not found: {target.name}"}
        chat_label = (self_chat_query or "Message yourself").strip()[:80]
        if not chat_label:
            return {"ok": False, "status": "blocked", "error": "NEXUS_WHATSAPP_SELF_CHAT must be configured."}
        safe_label = chat_label.replace("\\", "").replace("'", "").replace('"', "")
        if not safe_label:
            return {"ok": False, "status": "blocked", "error": "NEXUS_WHATSAPP_SELF_CHAT contains no valid characters."}

        def _run(ctx, page):
            # Reuse an existing WhatsApp Web tab so we never hijack other open tabs
            wa_page = None
            for p_item in getattr(ctx, "pages", []):
                try:
                    if "web.whatsapp.com" in (p_item.url or "").lower():
                        wa_page = p_item
                        break
                except Exception:
                    continue
            if wa_page is None:
                wa_page = ctx.new_page()
                wa_page.goto("https://web.whatsapp.com", wait_until="domcontentloaded", timeout=timeout_ms)
                wa_page.wait_for_timeout(1800)
            page = wa_page
            try:
                page.bring_to_front()
            except Exception:
                pass

            # Wait explicitly up to 8s for WhatsApp SPA to render either QR code or chat list
            try:
                page.wait_for_selector(
                    "canvas[aria-label*='Scan' i], div[data-ref], div[contenteditable='true'][data-tab='3'], #pane-side",
                    timeout=8000,
                )
            except Exception:
                pass

            # Check for QR login screen
            try:
                if page.locator("canvas[aria-label*='Scan' i], div[data-ref]").count() > 0:
                    return {
                        "ok": False,
                        "status": "waiting_login",
                        "error": "WhatsApp Web requires QR scan on laptop.",
                    }
            except Exception:
                pass

            # Find & open the configured self-chat strictly (Playwright text regex avoids CSS selector breakage)
            opened = False
            pat = re.compile(re.escape(chat_label), re.IGNORECASE)
            try:
                direct = page.get_by_text(pat).first
                if direct.count() > 0:
                    direct.click(timeout=5000)
                    opened = True
            except Exception:
                pass

            if not opened:
                try:
                    search_box = page.locator(
                        "div[contenteditable='true'][data-tab='3'], "
                        "div[contenteditable='true'][aria-label*='Search' i], "
                        "div[role='textbox'][title*='Search' i]"
                    ).first
                    if search_box.count() > 0:
                        search_box.click(timeout=5000)
                        search_box.fill(chat_label, timeout=5000)
                        page.wait_for_timeout(700)
                        hit = page.get_by_text(pat).first
                        if hit.count() > 0:
                            hit.click(timeout=5000)
                            opened = True
                except Exception:
                    pass

            if not opened:
                return {
                    "ok": False,
                    "status": "chat_not_found",
                    "error": f"Could not find WhatsApp self-chat matching '{chat_label}'.",
                }

            page.wait_for_timeout(400)

            # Open attach menu so document file input mounts cleanly
            try:
                attach_btn = page.locator(
                    "button[title*='Attach' i], button[aria-label*='Attach' i], "
                    "div[role='button'][title*='Attach' i], span[data-icon='plus']"
                ).first
                if attach_btn.count() > 0:
                    attach_btn.click(timeout=5000)
                    page.wait_for_timeout(400)
            except Exception:
                pass

            # Prefer document file input (accept='*'), else fall back to any non-image-only file input
            file_input = None
            for sel in (
                "input[type='file'][accept='*']",
                "input[type='file']:not([accept*='image'])",
                "input[type='file']",
            ):
                try:
                    loc = page.locator(sel).first
                    if loc.count() > 0:
                        file_input = loc
                        break
                except Exception:
                    continue

            if file_input is None:
                return {
                    "ok": False,
                    "status": "input_not_found",
                    "error": "Could not locate WhatsApp Web document upload input.",
                }

            file_input.set_input_files(str(target), timeout=10000)
            page.wait_for_timeout(900)

            # Optional short caption in preview screen
            if caption:
                try:
                    cap_box = page.locator(
                        "div[contenteditable='true'][aria-label*='caption' i], "
                        "div[contenteditable='true'][data-tab='10']"
                    ).first
                    if cap_box.count() > 0:
                        cap_box.fill(caption[:200], timeout=4000)
                except Exception:
                    pass

            # Click Send in document preview dialog
            sent = False
            for sel in (
                "div[role='button'][aria-label='Send']",
                "button[aria-label='Send']",
                "span[data-icon='send']",
            ):
                try:
                    btn = page.locator(sel).first
                    if btn.count() > 0:
                        btn.click(timeout=6000)
                        sent = True
                        break
                except Exception:
                    continue

            if not sent:
                return {
                    "ok": False,
                    "status": "send_button_not_found",
                    "error": "Attached file, but could not find WhatsApp Send button.",
                }

            page.wait_for_timeout(800)
            return {
                "ok": True,
                "status": "sent_whatsapp",
                "filename": target.name,
                "chat": chat_label,
            }

        return self._with_page(_run)
