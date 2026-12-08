from __future__ import annotations

from typing import Dict

from app.connectors.base import PlatformConnector
from app.connectors.github import GitHubConnector
from app.connectors.google_suite import GmailConnector, GoogleCalendarConnector
from app.connectors.linkedin import LinkedInConnector
from app.connectors.x_platform import XPlatformConnector
from app.core.security import SecretVault


class ConnectorRegistry:
    """Central registry for all personal account connectors."""

    def __init__(self, secrets: SecretVault) -> None:
        self._connectors: Dict[str, PlatformConnector] = {
            "github": GitHubConnector(secrets),
            "linkedin": LinkedInConnector(secrets),
            "gmail": GmailConnector(secrets),
            "calendar": GoogleCalendarConnector(secrets),
            "x": XPlatformConnector(secrets),
        }

    def get(self, platform: str) -> PlatformConnector:
        key = platform.lower().strip()
        if key not in self._connectors:
            raise KeyError(f"Unknown connector platform: {platform}")
        return self._connectors[key]

    def all(self) -> Dict[str, PlatformConnector]:
        return dict(self._connectors)
