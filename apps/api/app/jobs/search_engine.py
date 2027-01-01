from __future__ import annotations

import logging
import re
from typing import Any, Dict, List
from urllib.parse import parse_qs, unquote, urlparse
import httpx
from bs4 import BeautifulSoup

from app.core.config import Settings
from app.core.security import sanitize_untrusted_text

logger = logging.getLogger(__name__)

_HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) NexusOS/0.1 (Personal Job Search Assistant)"
}

# Curated starter public ATS boards for instant, high-signal engineering/AI discovery
DEFAULT_GREENHOUSE_BOARDS = ["anthropic", "openai", "scaleai", "figma", "databricks", "stripe"]
DEFAULT_LEVER_BOARDS = ["mistral", "cohere", "palantir", "plaid"]


def extract_skills_from_text(text: str) -> List[str]:
    catalog = [
        "python", "typescript", "javascript", "react", "node.js", "fastapi", "django",
        "flask", "next.js", "sql", "postgresql", "mongodb", "sqlite", "redis", "docker",
        "kubernetes", "aws", "gcp", "azure", "pytorch", "tensorflow", "langchain",
        "langgraph", "rag", "llm", "generative ai", "machine learning", "nlp",
        "computer vision", "git", "github", "rest api", "graphql", "c++", "java", "go",
        "rust", "tailwind", "vite", "linux", "ci/cd",
    ]
    lower = (text or "").lower()
    found: List[str] = []
    for skill in catalog:
        pattern = rf"(?<![a-z0-9]){re.escape(skill)}(?![a-z0-9])"
        if re.search(pattern, lower):
            found.append(skill)
    return found


def _clean_ddg_href(href: str) -> str:
    if "uddg=" in href:
        parsed = urlparse(href)
        qs = parse_qs(parsed.query)
        if "uddg" in qs and qs["uddg"]:
            return unquote(qs["uddg"][0])
    return href


class JobSearchEngine:
    """Searches web search providers + public ATS boards and returns direct Apply Links."""

    def __init__(self, settings: Settings) -> None:
        self.settings = settings

    def search(
        self,
        query: str,
        location: str = "",
        remote_only: bool = False,
        limit: int = 15,
        boards: List[str] | None = None,
    ) -> List[Dict[str, Any]]:
        selected_boards = boards or ["web", "greenhouse", "lever", "ashby"]
        results: List[Dict[str, Any]] = []

        if "web" in selected_boards:
            results.extend(self._search_web(query, location, remote_only, limit=limit))
        if "greenhouse" in selected_boards:
            results.extend(self._search_greenhouse(query, location, remote_only, limit=max(5, limit // 2)))
        if "lever" in selected_boards:
            results.extend(self._search_lever(query, location, remote_only, limit=max(5, limit // 2)))

        # Deduplicate strictly by normalized apply_url
        seen_urls: set[str] = set()
        deduped: List[Dict[str, Any]] = []
        for item in results:
            url = (item.get("apply_url") or "").strip().rstrip("/")
            if not url or url in seen_urls:
                continue
            seen_urls.add(url)
            deduped.append(item)
            if len(deduped) >= limit:
                break
        return deduped

    def _search_web(
        self,
        query: str,
        location: str,
        remote_only: bool,
        limit: int = 12,
    ) -> List[Dict[str, Any]]:
        search_terms = f"{query} {location}".strip()
        if remote_only:
            search_terms += " remote"

        # 1) Tavily if API key provided
        if self.settings.tavily_api_key:
            try:
                return self._search_tavily(search_terms, limit)
            except Exception as exc:
                logger.warning("Tavily search failed: %s", exc)

        # 2) Serper if API key provided
        if self.settings.serper_api_key:
            try:
                return self._search_serper(search_terms, limit)
            except Exception as exc:
                logger.warning("Serper search failed: %s", exc)

        # 3) Zero-key DuckDuckGo HTML web search across job boards & career pages
        return self._search_duckduckgo(search_terms, limit)

    def _search_tavily(self, search_terms: str, limit: int) -> List[Dict[str, Any]]:
        ats_query = f"{search_terms} apply job (site:boards.greenhouse.io OR site:jobs.lever.co OR site:jobs.ashbyhq.com OR careers)"
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://api.tavily.com/search",
                json={
                    "api_key": self.settings.tavily_api_key,
                    "query": ats_query,
                    "max_results": limit,
                },
            )
            resp.raise_for_status()
            data = resp.json()
        out: List[Dict[str, Any]] = []
        for r in data.get("results", []):
            title = r.get("title", "Role")
            snippet = sanitize_untrusted_text(r.get("content", ""))
            out.append(
                {
                    "title": title.split(" - ")[0].strip()[:120],
                    "company": self._infer_company(title, r.get("url", "")),
                    "location": "See job posting",
                    "work_mode": "remote" if "remote" in snippet.lower() else "unspecified",
                    "employment_type": "internship" if "intern" in title.lower() else "full-time",
                    "source_name": "web_tavily",
                    "apply_url": r.get("url", ""),
                    "description": snippet,
                    "required_skills": extract_skills_from_text(f"{title} {snippet}"),
                }
            )
        return out

    def _search_serper(self, search_terms: str, limit: int) -> List[Dict[str, Any]]:
        with httpx.Client(timeout=15.0) as client:
            resp = client.post(
                "https://google.serper.dev/search",
                headers={"X-API-KEY": self.settings.serper_api_key},
                json={"q": f"{search_terms} apply careers jobs", "num": limit},
            )
            resp.raise_for_status()
            data = resp.json()
        out: List[Dict[str, Any]] = []
        for r in data.get("organic", []):
            title = r.get("title", "Role")
            snippet = sanitize_untrusted_text(r.get("snippet", ""))
            out.append(
                {
                    "title": title.split(" - ")[0].strip()[:120],
                    "company": self._infer_company(title, r.get("link", "")),
                    "location": "See job posting",
                    "work_mode": "remote" if "remote" in snippet.lower() else "unspecified",
                    "employment_type": "internship" if "intern" in title.lower() else "full-time",
                    "source_name": "web_serper",
                    "apply_url": r.get("link", ""),
                    "description": snippet,
                    "required_skills": extract_skills_from_text(f"{title} {snippet}"),
                }
            )
        return out

    def _search_duckduckgo(self, search_terms: str, limit: int) -> List[Dict[str, Any]]:
        q = f"{search_terms} job apply careers"
        out: List[Dict[str, Any]] = []
        try:
            with httpx.Client(timeout=15.0, headers=_HEADERS, follow_redirects=True) as client:
                resp = client.get("https://html.duckduckgo.com/html/", params={"q": q})
                resp.raise_for_status()
            soup = BeautifulSoup(resp.text, "html.parser")
            for card in soup.select(".result")[:limit]:
                link_el = card.select_one(".result__a")
                snip_el = card.select_one(".result__snippet")
                if not link_el:
                    continue
                href = _clean_ddg_href(link_el.get("href", ""))
                if not href.startswith("http"):
                    continue
                title = link_el.get_text(" ", strip=True)
                snippet = sanitize_untrusted_text(snip_el.get_text(" ", strip=True) if snip_el else "")
                out.append(
                    {
                        "title": title.split(" - ")[0].split(" | ")[0].strip()[:120],
                        "company": self._infer_company(title, href),
                        "location": "See job posting",
                        "work_mode": "remote" if "remote" in f"{title} {snippet}".lower() else "unspecified",
                        "employment_type": "internship" if "intern" in title.lower() else "full-time",
                        "source_name": "web_search",
                        "apply_url": href,
                        "description": snippet,
                        "required_skills": extract_skills_from_text(f"{title} {snippet}"),
                    }
                )
        except Exception as exc:
            logger.warning("DuckDuckGo search error: %s", exc)
        return out

    def _search_greenhouse(
        self,
        query: str,
        location: str,
        remote_only: bool,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1]
        loc_tokens = [t for t in re.findall(r"[a-z0-9]+", location.lower()) if len(t) > 1]
        out: List[Dict[str, Any]] = []
        with httpx.Client(timeout=10.0, headers=_HEADERS) as client:
            for board in DEFAULT_GREENHOUSE_BOARDS:
                if len(out) >= limit:
                    break
                try:
                    resp = client.get(f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs")
                    if resp.status_code != 200:
                        continue
                    jobs = resp.json().get("jobs", [])
                    for j in jobs:
                        title = j.get("title", "")
                        loc_name = (j.get("location") or {}).get("name", "")
                        hay = f"{title} {loc_name}".lower()
                        if tokens and not any(t in hay for t in tokens):
                            continue
                        if remote_only and "remote" not in hay:
                            continue
                        if loc_tokens and not any(lt in hay for lt in loc_tokens):
                            continue
                        out.append(
                            {
                                "title": title,
                                "company": board.capitalize(),
                                "location": loc_name or "See posting",
                                "work_mode": "remote" if "remote" in loc_name.lower() else "unspecified",
                                "employment_type": "internship" if "intern" in title.lower() else "full-time",
                                "source_name": "greenhouse",
                                "apply_url": j.get("absolute_url", ""),
                                "description": f"{title} at {board.capitalize()} ({loc_name}). Open apply link for full description.",
                                "required_skills": extract_skills_from_text(title),
                            }
                        )
                        if len(out) >= limit:
                            break
                except Exception:
                    continue
        return out

    def _search_lever(
        self,
        query: str,
        location: str,
        remote_only: bool,
        limit: int = 8,
    ) -> List[Dict[str, Any]]:
        tokens = [t for t in re.findall(r"[a-z0-9]+", query.lower()) if len(t) > 1]
        out: List[Dict[str, Any]] = []
        with httpx.Client(timeout=10.0, headers=_HEADERS) as client:
            for board in DEFAULT_LEVER_BOARDS:
                if len(out) >= limit:
                    break
                try:
                    resp = client.get(f"https://api.lever.co/v0/postings/{board}", params={"mode": "json"})
                    if resp.status_code != 200:
                        continue
                    jobs = resp.json()
                    for j in jobs:
                        title = j.get("text", "")
                        cats = j.get("categories") or {}
                        loc_name = cats.get("location", "")
                        desc = sanitize_untrusted_text(j.get("descriptionPlain", "")[:1500])
                        hay = f"{title} {loc_name} {desc}".lower()
                        if tokens and not any(t in hay for t in tokens):
                            continue
                        if remote_only and "remote" not in hay:
                            continue
                        if location and location.lower() not in hay:
                            continue
                        out.append(
                            {
                                "title": title,
                                "company": board.capitalize(),
                                "location": loc_name or "See posting",
                                "work_mode": "remote" if "remote" in hay else "unspecified",
                                "employment_type": "internship" if "intern" in title.lower() else "full-time",
                                "source_name": "lever",
                                "apply_url": j.get("hostedUrl", ""),
                                "description": desc,
                                "required_skills": extract_skills_from_text(f"{title} {desc}"),
                            }
                        )
                        if len(out) >= limit:
                            break
                except Exception:
                    continue
        return out

    def import_from_url(self, url: str, role_title: str = "", company: str = "") -> Dict[str, Any]:
        from app.agent.obscura_fetcher import validate_public_http_url

        cur_url = validate_public_http_url(url)
        with httpx.Client(timeout=15.0, headers=_HEADERS, follow_redirects=False) as client:
            resp = None
            for _ in range(5):
                resp = client.get(cur_url)
                if resp.status_code in {301, 302, 303, 307, 308} and resp.headers.get("location"):
                    cur_url = validate_public_http_url(str(httpx.URL(cur_url).join(resp.headers["location"])))
                    continue
                break
            assert resp is not None
            resp.raise_for_status()
        soup = BeautifulSoup(resp.text, "html.parser")
        for tag in soup(["script", "style", "noscript"]):
            tag.decompose()
        page_title = soup.title.get_text(" ", strip=True) if soup.title else "Imported Role"
        text = sanitize_untrusted_text(soup.get_text("\n", strip=True))
        clipped = "\n".join(line.strip() for line in text.splitlines() if line.strip())[:6000]
        final_title = role_title or page_title.split(" - ")[0].split(" | ")[0][:120]
        final_company = company or self._infer_company(page_title, url)
        return {
            "title": final_title,
            "company": final_company,
            "location": "See job posting",
            "work_mode": "remote" if "remote" in clipped.lower() else "unspecified",
            "employment_type": "internship" if "intern" in final_title.lower() else "full-time",
            "source_name": "manual_url",
            "apply_url": url,
            "description": clipped,
            "required_skills": extract_skills_from_text(f"{final_title}\n{clipped}"),
        }

    def _infer_company(self, title: str, url: str) -> str:
        parsed = urlparse(url)
        host = parsed.netloc.lower()
        parts = [p for p in parsed.path.split("/") if p]
        if ("greenhouse.io" in host or "lever.co" in host or "ashbyhq.com" in host) and parts:
            return parts[0].replace("-", " ").title()
        if " at " in title:
            return title.split(" at ", 1)[1].split(" - ")[0].strip()[:80]
        if " - " in title:
            return title.split(" - ")[-1].strip()[:80]
        return host.replace("www.", "").split(".")[0].title()
