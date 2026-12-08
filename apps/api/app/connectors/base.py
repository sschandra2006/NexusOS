from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any, Dict, List


class PlatformConnector(ABC):
    """Consistent contract for every external platform integration."""

    platform: str = ""

    @abstractmethod
    def get_capabilities(self) -> Dict[str, bool]:
        """Return supported read/publish/profile/messaging capabilities."""

    @abstractmethod
    def connect(self, account_label: str, credentials: Dict[str, Any]) -> Dict[str, Any]:
        """Store encrypted credentials and validate connection."""

    @abstractmethod
    def disconnect(self) -> Dict[str, Any]:
        """Revoke/delete stored credentials."""

    @abstractmethod
    def health_check(self) -> Dict[str, Any]:
        """Check connection status and token readiness."""

    def read(self, resource: str = "summary", **kwargs: Any) -> Dict[str, Any]:
        return {"platform": self.platform, "resource": resource, "items": []}

    def prepare_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        return {
            "platform": self.platform,
            "action_type": action_type,
            "payload": payload,
            "requires_approval": True,
        }

    @abstractmethod
    def execute_approved_action(self, action_type: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        """Execute an explicitly approved action or return a clean manual handoff."""
