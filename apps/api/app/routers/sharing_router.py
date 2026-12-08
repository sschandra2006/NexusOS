from __future__ import annotations

from typing import Any, Dict, List
from fastapi import APIRouter, Depends
from sqlmodel import Session, select

from app.deps import AppContainer, get_container, get_session
from app.models.db import ShareBatch, ShareItem
from app.models.schemas import ShareComposeRequest, ShareQueueRequest

router = APIRouter(prefix="/api", tags=["sharing"])


@router.post("/shares/compose")
def compose_cross_platform_share(
    payload: ShareComposeRequest,
    container: AppContainer = Depends(get_container),
) -> Dict[str, Any]:
    return container.share_composer.compose(
        source_type=payload.source_type,
        title=payload.title,
        details=payload.details,
        url=payload.url,
        platforms=payload.platforms,
    )


@router.post("/shares/queue")
def queue_cross_platform_share(
    payload: ShareQueueRequest,
    container: AppContainer = Depends(get_container),
    session: Session = Depends(get_session),
) -> Dict[str, Any]:
    batch = ShareBatch(
        source_type=payload.source_type,
        source_title=payload.source_title,
        raw_input=payload.raw_input,
        status="pending_approval",
    )
    session.add(batch)
    session.commit()
    session.refresh(batch)

    queued_items: List[Dict[str, Any]] = []
    for entry in payload.items:
        platform = entry.get("platform", "linkedin").lower().strip()
        title = entry.get("title", payload.source_title)
        content = entry.get("content", "")
        share_item = ShareItem(
            batch_id=batch.id,
            platform=platform,
            title=title,
            content=content,
            status="pending_approval",
        )
        session.add(share_item)
        session.commit()
        session.refresh(share_item)

        approval = container.approvals.enqueue(
            session=session,
            action_type="publish_share",
            target_platform=platform,
            summary=f"Share '{title}' on {platform.capitalize()}",
            payload={
                "share_batch_id": batch.id,
                "share_item_id": share_item.id,
                "title": title,
                "content": content,
            },
            source_refs=[f"share_batch:{batch.id}"],
        )
        queued_items.append(
            {
                "share_item_id": share_item.id,
                "approval_id": approval.id,
                "platform": platform,
                "status": share_item.status,
            }
        )

    return {"batch_id": batch.id, "queued": queued_items}


@router.get("/shares")
def list_shares(session: Session = Depends(get_session)) -> List[Dict[str, Any]]:
    batches = session.exec(select(ShareBatch).order_by(ShareBatch.id.desc())).all()
    out: List[Dict[str, Any]] = []
    for b in batches:
        items = session.exec(select(ShareItem).where(ShareItem.batch_id == b.id)).all()
        out.append(
            {
                "id": b.id,
                "source_type": b.source_type,
                "source_title": b.source_title,
                "status": b.status,
                "created_at": b.created_at,
                "items": [
                    {
                        "id": it.id,
                        "platform": it.platform,
                        "title": it.title,
                        "content": it.content,
                        "status": it.status,
                        "published_url": it.published_url,
                        "error": it.error,
                    }
                    for it in items
                ],
            }
        )
    return out
