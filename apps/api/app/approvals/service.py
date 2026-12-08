from __future__ import annotations

import json
from typing import Any, Dict, List, Optional
from sqlmodel import Session, select

from app.connectors.registry import ConnectorRegistry
from app.core.security import compute_payload_hash
from app.core.vault import VaultManager
from app.models.db import ApprovalItem, ShareItem, utc_now_iso


class ApprovalService:
    """Queues external side effects and executes only after explicit payload-bound approval."""

    def __init__(self, vault: VaultManager, registry: ConnectorRegistry) -> None:
        self.vault = vault
        self.registry = registry

    def enqueue(
        self,
        session: Session,
        action_type: str,
        target_platform: str,
        summary: str,
        payload: Dict[str, Any],
        target_account: str = "",
        source_refs: Optional[List[str]] = None,
    ) -> ApprovalItem:
        payload_hash = compute_payload_hash(payload)
        item = ApprovalItem(
            action_type=action_type,
            target_platform=target_platform,
            target_account=target_account,
            summary=summary,
            payload_json=json.dumps(payload, ensure_ascii=False),
            payload_hash=payload_hash,
            source_refs_json=json.dumps(source_refs or [], ensure_ascii=False),
            status="pending",
        )
        session.add(item)
        session.commit()
        session.refresh(item)
        self.vault.append_audit(
            "approval_queued",
            {
                "approval_id": item.id,
                "action_type": action_type,
                "target_platform": target_platform,
                "payload_hash": payload_hash,
            },
        )
        return item

    def decide(
        self,
        session: Session,
        approval_id: int,
        decision: str,
        edited_payload: Optional[Dict[str, Any]] = None,
    ) -> ApprovalItem:
        item = session.get(ApprovalItem, approval_id)
        if not item:
            raise ValueError(f"Approval item {approval_id} not found.")
        if item.status != "pending":
            raise ValueError(f"Approval item {approval_id} is already '{item.status}'.")

        decision = decision.lower().strip()
        if decision in {"reject", "cancel"}:
            item.status = "rejected" if decision == "reject" else "cancelled"
            item.decided_at = utc_now_iso()
            session.add(item)
            session.commit()
            session.refresh(item)
            self._sync_share_item(session, item, status=item.status)
            self.vault.append_audit(
                f"approval_{item.status}",
                {"approval_id": item.id, "target_platform": item.target_platform},
            )
            return item

        if decision != "approve":
            raise ValueError("Decision must be 'approve', 'reject', or 'cancel'.")

        payload = json.loads(item.payload_json)
        if edited_payload is not None:
            new_hash = compute_payload_hash(edited_payload)
            if new_hash != item.payload_hash:
                # Re-bind payload cleanly when user explicitly edits during review
                item.payload_json = json.dumps(edited_payload, ensure_ascii=False)
                item.payload_hash = new_hash
                payload = edited_payload

        connector = self.registry.get(item.target_platform)
        result = connector.execute_approved_action(item.action_type, payload)

        item.status = "executed"
        item.decided_at = utc_now_iso()
        item.result_json = json.dumps(result, ensure_ascii=False)
        session.add(item)
        session.commit()
        session.refresh(item)

        self._sync_share_item(
            session,
            item,
            status=result.get("status", "published"),
            published_url=result.get("published_url", ""),
        )
        self.vault.append_audit(
            "approval_executed",
            {
                "approval_id": item.id,
                "action_type": item.action_type,
                "target_platform": item.target_platform,
                "result_status": result.get("status", "unknown"),
            },
        )
        return item

    def _sync_share_item(
        self,
        session: Session,
        approval: ApprovalItem,
        status: str,
        published_url: str = "",
    ) -> None:
        if approval.action_type != "publish_share":
            return
        payload = json.loads(approval.payload_json)
        share_item_id = payload.get("share_item_id")
        if not share_item_id:
            return
        share_item = session.get(ShareItem, share_item_id)
        if not share_item:
            return
        share_item.status = status
        if published_url:
            share_item.published_url = published_url
        share_item.updated_at = utc_now_iso()
        session.add(share_item)
        session.commit()

    def list_all(self, session: Session, status: Optional[str] = None) -> List[ApprovalItem]:
        stmt = select(ApprovalItem).order_by(ApprovalItem.id.desc())
        if status:
            stmt = stmt.where(ApprovalItem.status == status)
        return list(session.exec(stmt).all())
