from __future__ import annotations

import logging
import os
import threading
from typing import Any

import httpx

logger = logging.getLogger(__name__)

NOTIFY_EVENTS = frozenset(
    {"proposed", "approved", "rejected", "failed", "rolled_back", "succeeded", "expired", "superseded"}
)


def notify_plan_event(plan_id: str, event_type: str, payload: dict[str, Any] | None) -> None:
    url = os.getenv("CAUSA_NOTIFY_WEBHOOK_URL", "").strip()
    if not url or event_type not in NOTIFY_EVENTS:
        return
    body = {
        "text": f"Causa remediation plan {plan_id}: {event_type}",
        "plan_id": plan_id,
        "event": event_type,
        "detail": payload or {},
    }
    threading.Thread(target=_post, args=(url, body), daemon=True).start()


def _post(url: str, body: dict[str, Any]) -> None:
    try:
        httpx.post(url, json=body, timeout=3.0).raise_for_status()
    except Exception:
        logger.warning("remediation notification failed", exc_info=True)
