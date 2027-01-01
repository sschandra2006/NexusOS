from __future__ import annotations

import base64
from typing import Any, Dict, List
import httpx

from app.connectors.base import PlatformConnector
from app.core.security import SecretVault


class GitHubConnector(PlatformConnector):
    platform = "github"

    def __init__(self, secrets: SecretVault) -> None:
        self.secrets = secrets

    def get_capabilities(self) -> Dict[str, bool]:
        return {
            "read_profile": True,
            "read_repos": True,
            "publish_post": True,  # Can publish gist/release note or README update with approval
            "update_readme": True,
            "read_messages": False,
        }

    def _headers(self, token: str) -> Dict[str, str]:
        return {
            "Authorization": f"Bearer {token}",
            "Accept": "application/vnd.github+json",
            "X-GitHub-Api-Version": "2022-11-28",
        }

    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        token = (credentials.get("access_token") or "").strip()
        if not token:
            raise ValueError("GitHub Personal Access Token or OAuth token is required.")

        with httpx.Client(timeout=15.0) as client:
            resp = client.get("https://api.github.com/user", headers=self._headers(token))
            if resp.status_code == 401:
                raise ValueError("GitHub token is invalid or expired.")
            resp.raise_for_status()
            user = resp.json()

        login = user.get("login") or account_label
        scopes_header = resp.headers.get("x-oauth-scopes", "")
        scopes = [s.strip() for s in scopes_header.split(",") if s.strip()]
        self.secrets.set_credentials(
            (credentials.get("account_id") or "").strip() or self.platform,
            {
                "access_token": token,
                "login": login,
                "html_url": user.get("html_url", ""),
                "scopes": scopes,
            },
        )
        return {"status": "connected", "account_label": login, "scopes": scopes}

    def disconnect(self) -> Dict[str, Any]:
        self.secrets.delete_credentials(self.platform)
        return {"status": "disconnected"}

    def health_check(self) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            return {"status": "disconnected", "account_label": "", "scopes": []}
        try:
            with httpx.Client(timeout=10.0) as client:
                resp = client.get(
                    "https://api.github.com/user",
                    headers=self._headers(creds["access_token"]),
                )
                resp.raise_for_status()
                user = resp.json()
            return {
                "status": "connected",
                "account_label": user.get("login", creds.get("login", "")),
                "scopes": creds.get("scopes", []),
            }
        except Exception as exc:
            return {
                "status": "error",
                "account_label": creds.get("login", ""),
                "error": str(exc),
                "scopes": creds.get("scopes", []),
            }

    def read(self, resource: str = "repos", **kwargs: Any) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            raise ValueError("GitHub is not connected.")
        token = creds["access_token"]
        if resource == "repos":
            limit = int(kwargs.get("limit", 25))
            with httpx.Client(timeout=15.0) as client:
                resp = client.get(
                    "https://api.github.com/user/repos",
                    headers=self._headers(token),
                    params={"sort": "updated", "per_page": min(limit, 50)},
                )
                resp.raise_for_status()
                repos = resp.json()
            items: List[Dict[str, Any]] = []
            for r in repos:
                items.append(
                    {
                        "full_name": r.get("full_name"),
                        "name": r.get("name"),
                        "private": bool(r.get("private")),
                        "description": r.get("description") or "",
                        "language": r.get("language") or "",
                        "stars": r.get("stargazers_count", 0),
                        "html_url": r.get("html_url"),
                        "updated_at": r.get("updated_at"),
                        "topics": r.get("topics", []),
                    }
                )
            return {"platform": self.platform, "resource": "repos", "items": items}

        if resource == "readme":
            import re as _re

            repo_full_name = str(kwargs.get("repo_full_name", "")).strip()
            if not _re.fullmatch(r"[A-Za-z0-9._-]+/[A-Za-z0-9._-]+", repo_full_name) or ".." in repo_full_name:
                raise ValueError("repo_full_name must be a valid 'owner/repo' slug.")
            with httpx.Client(timeout=15.0) as client:
                resp = client.get(
                    f"https://api.github.com/repos/{repo_full_name}/readme",
                    headers=self._headers(token),
                )
                if resp.status_code == 404:
                    return {"platform": self.platform, "resource": "readme", "content": "", "sha": ""}
                resp.raise_for_status()
                data = resp.json()
            raw_b64 = data.get("content", "")
            decoded = base64.b64decode(raw_b64).decode("utf-8", errors="replace") if raw_b64 else ""
            return {
                "platform": self.platform,
                "resource": "readme",
                "repo_full_name": repo_full_name,
                "content": decoded,
                "sha": data.get("sha", ""),
                "html_url": data.get("html_url", ""),
            }

        return super().read(resource, **kwargs)

    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        creds = self.secrets.get_credentials(self.platform)
        if not creds or not creds.get("access_token"):
            return {
                "status": "manual_ready",
                "message": "GitHub is not connected; copy this content manually.",
                "manual_content": payload.get("content", ""),
            }
        token = creds["access_token"]

        if action_type == "update_github_readme":
            repo_full_name = payload["repo_full_name"]
            new_content = payload["content"]
            commit_msg = payload.get("commit_message", "docs: polish README via NexusOS")
            current = self.read("readme", repo_full_name=repo_full_name)
            body: Dict[str, Any] = {
                "message": commit_msg,
                "content": base64.b64encode(new_content.encode("utf-8")).decode("ascii"),
            }
            if current.get("sha"):
                body["sha"] = current["sha"]
            with httpx.Client(timeout=20.0) as client:
                resp = client.put(
                    f"https://api.github.com/repos/{repo_full_name}/contents/README.md",
                    headers=self._headers(token),
                    json=body,
                )
                resp.raise_for_status()
                data = resp.json()
            return {
                "status": "published",
                "published_url": data.get("content", {}).get("html_url", ""),
                "commit_sha": data.get("commit", {}).get("sha", ""),
            }

        if action_type == "publish_share":
            # Publish achievement/project highlight as a public GitHub Gist showcase note
            title = payload.get("title") or "NexusOS Achievement Highlight"
            content = payload.get("content", "")
            filename = f"{title.lower().replace(' ', '-')[:40]}.md" or "update.md"
            with httpx.Client(timeout=15.0) as client:
                resp = client.post(
                    "https://api.github.com/gists",
                    headers=self._headers(token),
                    json={
                        "description": title,
                        "public": True,
                        "files": {filename: {"content": content}},
                    },
                )
                resp.raise_for_status()
                data = resp.json()
            return {
                "status": "published",
                "published_url": data.get("html_url", ""),
            }

        raise ValueError(f"Unsupported GitHub action: {action_type}")
