"""Hand a conversation to a person: save it to a file and, optionally, ping a webhook.

Every handoff is appended to data/handoffs.jsonl (one JSON object per line).
If HANDOFF_WEBHOOK_URL is set, the same JSON is POSTed there (Slack incoming
webhook, Make, n8n, Zapier...). A webhook failure is logged, never shown to the
customer: the handoff is already saved in the file.
"""

from __future__ import annotations

import json
import logging
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, List, Optional

log = logging.getLogger("booking-agent.handoffs")


def _default_post(url: str, payload: dict) -> None:
    import httpx

    httpx.post(url, json=payload, timeout=5.0).raise_for_status()


class HandoffStore:
    def __init__(self, path: Path, webhook_url: str = "", post: Optional[Callable[[str, dict], Any]] = None):
        self.path = Path(path)
        self.webhook_url = (webhook_url or "").strip()
        self._post = post or _default_post
        self._lock = threading.Lock()

    def record(self, conversation_id: str, channel: str, reason: str, summary: str, customer_contact: str = "") -> dict:
        entry = {
            "id": uuid.uuid4().hex[:10],
            "created_at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            "conversation_id": conversation_id,
            "channel": channel,
            "reason": (reason or "")[:300],
            "summary": (summary or "")[:2000],
            "customer_contact": (customer_contact or "")[:200],
            "status": "open",
        }
        with self._lock:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + "\n")
        if self.webhook_url:
            try:
                payload = dict(entry)
                # Slack incoming webhooks display the "text" field; other tools ignore it.
                payload["text"] = f"Handoff from the booking assistant ({channel}): {entry['reason']}\n{entry['summary']}"
                self._post(self.webhook_url, payload)
            except Exception as exc:  # noqa: BLE001 - never break the chat because of a webhook
                log.warning("Handoff webhook failed: %s", type(exc).__name__)
        return entry

    def list(self, limit: int = 200) -> List[dict]:
        if not self.path.exists():
            return []
        with self._lock:
            lines = self.path.read_text(encoding="utf-8").splitlines()
        items = []
        for line in lines[-limit:]:
            try:
                items.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return list(reversed(items))
