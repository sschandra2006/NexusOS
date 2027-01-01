from __future__ import annotations

import json
from typing import Any, Dict, List, Optional
from sqlmodel import Session, select

from app.connectors.registry import ConnectorRegistry
from app.core.security import (
    SENSITIVE_TEXT_KEYWORDS,
    classify_risk_tier,
    compute_expiry_iso,
    compute_payload_hash,
    is_expired_iso,
    is_remote_approvable,
    redact_dict,
)
from app.core.vault import VaultManager
from app.models.db import ApprovalItem, ConnectedAccount, ShareItem, utc_now_iso


class ApprovalService:
    """Queues external side effects and executes only after explicit payload/frame/expiry-bound approval."""

    def __init__(self, vault: VaultManager, registry: ConnectorRegistry, default_ttl_sec: int = 300) -> None:
        self.vault = vault
        self.registry = registry
        self.default_ttl_sec = default_ttl_sec

    def enqueue(
        self,
        session: Session,
        action_type: str,
        target_platform: str,
        summary: str,
        payload: Dict[str, Any],
        target_account: str = "",
        account_id: str = "",
        source_refs: Optional[List[str]] = None,
        window_hwnd: str = "",
        frame_sha256: str = "",
        dpi_scale: float = 1.0,
        crop_rect: Optional[Dict[str, Any]] = None,
        ttl_sec: Optional[int] = None,
    ) -> ApprovalItem:
        payload_hash = compute_payload_hash(payload)
        risk_tier = classify_risk_tier(action_type, target_platform)
        item = ApprovalItem(
            action_type=action_type,
            target_platform=target_platform,
            target_account=target_account,
            account_id=account_id,
            risk_tier=risk_tier,
            summary=summary,
            payload_json=json.dumps(payload, ensure_ascii=False),
            payload_hash=payload_hash,
            source_refs_json=json.dumps(source_refs or [], ensure_ascii=False),
            window_hwnd=window_hwnd,
            frame_sha256=frame_sha256,
            dpi_scale=dpi_scale,
            crop_rect_json=json.dumps(crop_rect or {}, ensure_ascii=False),
            expires_at=compute_expiry_iso(ttl_sec or self.default_ttl_sec),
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
                "account_id": account_id,
                "risk_tier": risk_tier,
                "payload_hash": payload_hash,
            },
        )
        return item

    def _log_preference_pair(
        self,
        item: ApprovalItem,
        decision: str,
        draft_before: Dict[str, Any],
        final_payload: Optional[Dict[str, Any]] = None,
        channel: str = "local",
    ) -> None:
        """Append redacted (draft_before, final_edit) feedback pairs for weekly LoRA/DPO refresh."""
        try:
            pref_path = self.vault.root / "training" / "preferences.jsonl"
            pref_path.parent.mkdir(parents=True, exist_ok=True)
            row = {
                "ts": utc_now_iso(),
                "approval_id": item.id,
                "action_type": item.action_type,
                "target_platform": item.target_platform,
                "risk_tier": item.risk_tier,
                "decision": decision,
                "channel": channel,
                "summary": item.summary,
                "draft_before": redact_dict(draft_before),
                "final_edit": redact_dict(final_payload) if final_payload is not None else None,
            }
            with pref_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(row, ensure_ascii=False) + "\n")
        except Exception:
            pass

    def decide(
        self,
        session: Session,
        approval_id: int,
        decision: str,
        edited_payload: Optional[Dict[str, Any]] = None,
        channel: str = "local",
    ) -> ApprovalItem:
        item = session.get(ApprovalItem, approval_id)
        if not item:
            raise ValueError(f"Approval item {approval_id} not found.")
        if item.status != "pending":
            raise ValueError(f"Approval item {approval_id} is already '{item.status}'.")

        decision = decision.lower().strip()
        original_payload = json.loads(item.payload_json or "{}")
        if decision in {"reject", "cancel"}:
            item.status = "rejected" if decision == "reject" else "cancelled"
            item.decided_at = utc_now_iso()
            session.add(item)
            session.commit()
            session.refresh(item)
            if decision == "reject":
                self._log_preference_pair(item, "rejected", original_payload, None, channel=channel)
            self._sync_share_item(session, item, status=item.status)
            self.vault.append_audit(
                f"approval_{item.status}",
                {"approval_id": item.id, "target_platform": item.target_platform, "channel": channel},
            )
            return item

        if decision != "approve":
            raise ValueError("Decision must be 'approve', 'reject', or 'cancel'.")

        # Expiry guard
        if item.expires_at and is_expired_iso(item.expires_at):
            item.status = "expired"
            item.decided_at = utc_now_iso()
            session.add(item)
            session.commit()
            raise ValueError(f"Approval item {approval_id} has expired and must be re-queued.")

        # Critical risk guard — cannot be bypassed from remote/phone channel
        if channel == "remote" and not is_remote_approvable(item.risk_tier):
            raise ValueError(
                f"Action risk tier '{item.risk_tier}' requires physical local confirmation on your PC."
            )

        # Frozen account guard
        if item.account_id:
            acc = session.exec(
                select(ConnectedAccount).where(ConnectedAccount.account_id == item.account_id)
            ).first()
            if acc and acc.is_frozen:
                raise ValueError(f"Account '{item.account_id}' is frozen. Unfreeze before approving.")

        payload = dict(original_payload)
        was_edited = False
        if edited_payload is not None:
            if not isinstance(edited_payload, dict):
                raise ValueError("Edited payload must be a JSON object.")
            serialized_edit = json.dumps(edited_payload, ensure_ascii=False).lower()
            for kw in SENSITIVE_TEXT_KEYWORDS:
                if kw in serialized_edit:
                    raise ValueError(f"Edited payload blocked by safety policy (sensitive keyword: '{kw}').")
            new_hash = compute_payload_hash(edited_payload)
            if new_hash != item.payload_hash:
                item.payload_json = json.dumps(edited_payload, ensure_ascii=False)
                item.payload_hash = new_hash
                payload = edited_payload
                was_edited = True

        if item.account_id and "account_id" not in payload:
            payload["account_id"] = item.account_id

        # Atomically claim pending row (persisting any edited payload) BEFORE calling external connector API (prevents TOCTOU double-execution)
        from sqlalchemy import update

        claim_values: Dict[str, Any] = {"status": "executing", "decided_at": utc_now_iso()}
        if was_edited:
            claim_values["payload_json"] = item.payload_json
            claim_values["payload_hash"] = item.payload_hash

        claim_res = session.exec(
            update(ApprovalItem)
            .where(ApprovalItem.id == approval_id, ApprovalItem.status == "pending")
            .values(**claim_values)
        )
        session.commit()
        if (claim_res.rowcount or 0) == 0:
            raise ValueError(f"Approval item {approval_id} is no longer pending.")
        session.refresh(item)

        connector = self.registry.get(item.target_platform)
        try:
            result = connector.execute_approved_action(item.action_type, payload)
        except Exception as exc:
            item.status = "failed"
            item.result_json = json.dumps({"status": "error", "error": str(exc)[:300]}, ensure_ascii=False)
            session.add(item)
            session.commit()
            raise

        if was_edited:
            self._log_preference_pair(item, "edited_approve", original_payload, payload, channel=channel)

        res_status = str(result.get("status") or "").lower() if isinstance(result, dict) else ""
        is_failed = isinstance(result, dict) and (result.get("ok") is False or res_status in {"error", "failed"})
        item.status = "failed" if is_failed else "executed"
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
                "risk_tier": item.risk_tier,
                "channel": channel,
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
