from __future__ import annotations

"""
Side-by-side read-only web research benchmark comparing:
- Obscura v0.3.0 (`vendor/obscura/obscura.exe`, Rust/V8 headless)
- `httpx` + `BeautifulSoup` fallback

Measures elapsed_ms, ok rate, extracted chars, and thin-SPA detections.
"""

import argparse
import json
import sys
from pathlib import Path
from typing import Any, Dict, List

REPO_ROOT = Path(__file__).resolve().parents[1]
API_DIR = REPO_ROOT / "apps" / "api"
if str(API_DIR) not in sys.path:
    sys.path.insert(0, str(API_DIR))

from unittest.mock import patch

from app.agent import obscura_fetcher
from app.agent.obscura_fetcher import locate_obscura_bin, research_fetch

DEFAULT_URLS = [
    "https://example.com/",
    "https://docs.python.org/3/library/asyncio.html",
    "https://fastapi.tiangolo.com/tutorial/background-tasks/",
    "https://raw.githubusercontent.com/ggml-org/llama.cpp/master/README.md",
    "https://www.rust-lang.org/",
]


def main() -> int:
    ap = argparse.ArgumentParser(description="Benchmark Obscura vs httpx fallback on public docs URLs")
    ap.add_argument("--out", type=Path, default=None)
    args = ap.parse_args()

    obs_bin = locate_obscura_bin()
    rows: List[Dict[str, Any]] = []
    for url in DEFAULT_URLS:
        with patch.object(obscura_fetcher, "locate_obscura_bin", return_value=None):
            r_http = research_fetch(url, max_chars=2200, timeout_sec=15.0)
        row: Dict[str, Any] = {
            "url": url,
            "httpx_ok": r_http["ok"],
            "httpx_ms": r_http["elapsed_ms"],
            "httpx_chars": r_http["chars"],
            "httpx_err": r_http.get("error"),
        }
        if obs_bin is not None:
            r_obs = research_fetch(url, max_chars=2200, timeout_sec=15.0, obscura_bin=str(obs_bin))
            row.update({
                "obscura_ok": r_obs["ok"],
                "obscura_ms": r_obs["elapsed_ms"],
                "obscura_chars": r_obs["chars"],
                "obscura_fallback": r_obs.get("fallback_recommended"),
                "obscura_err": r_obs.get("error"),
            })
        rows.append(row)

    payload = {"obscura_bin": str(obs_bin) if obs_bin else None, "results": rows}
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        args.out.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    print(json.dumps(payload, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
