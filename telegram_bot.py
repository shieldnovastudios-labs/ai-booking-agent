"""Optional Telegram adapter: the same agent, answering in a Telegram bot.

Uses the Telegram Bot API with long polling (no public server or webhook needed).
Run:  TELEGRAM_BOT_TOKEN=... python telegram_bot.py

Each Telegram private chat is one conversation ("tg-<chat id>").
"""

from __future__ import annotations

import logging
import os
import time
from typing import Any, Optional, Tuple

log = logging.getLogger("booking-agent.telegram")

API = "https://api.telegram.org/bot{token}/{method}"
MAX_TEXT = 1000
TELEGRAM_LIMIT = 4096
GREETING = (
    "Hi! I'm the Tidewell Home Repair assistant. I can answer questions about our services and prices "
    "and book a home visit. Hola, también hablo español."
)


def parse_update(update: dict) -> Optional[Tuple[int, str]]:
    """Return (chat_id, text) for a private text message, or None to ignore the update."""
    message = update.get("message") or {}
    chat = message.get("chat") or {}
    text = message.get("text")
    if not isinstance(text, str) or not text.strip():
        return None  # photos, stickers, edits, joins...
    if chat.get("type") != "private" or not isinstance(chat.get("id"), int):
        return None  # groups are ignored: bookings need a 1:1 chat
    if (message.get("from") or {}).get("is_bot"):
        return None
    return chat["id"], text.strip()[:MAX_TEXT]


def conversation_id(chat_id: int) -> str:
    return f"tg-{chat_id}"


def split_message(text: str, limit: int = TELEGRAM_LIMIT) -> list:
    text = text or "..."
    return [text[i:i + limit] for i in range(0, len(text), limit)]


class TelegramBot:
    def __init__(self, agent: Any, token: str, http: Any = None, poll_timeout: int = 30):
        import httpx

        self.agent = agent
        self.token = token
        self.http = http or httpx.Client(timeout=poll_timeout + 10)
        self.poll_timeout = poll_timeout
        self.offset = 0

    def _call(self, method: str, payload: dict) -> Any:
        res = self.http.post(API.format(token=self.token, method=method), json=payload)
        res.raise_for_status()
        data = res.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram {method} failed: {data.get('description')}")
        return data.get("result")

    def send(self, chat_id: int, text: str) -> None:
        for part in split_message(text):
            self._call("sendMessage", {"chat_id": chat_id, "text": part})

    def handle_update(self, update: dict) -> Optional[str]:
        """Process one update; returns the reply sent (or None if ignored)."""
        parsed = parse_update(update)
        if parsed is None:
            return None
        chat_id, text = parsed
        if text.lower() in {"/start", "/help"}:
            reply = GREETING
        else:
            try:
                reply = self.agent.reply(conversation_id(chat_id), text, channel="telegram").text
            except Exception as exc:  # noqa: BLE001 - keep the bot alive
                log.error("Agent error: %s", type(exc).__name__)
                reply = "Sorry, the assistant is unavailable right now. Please try again later."
        self.send(chat_id, reply)
        return reply

    def poll_once(self) -> int:
        updates = self._call("getUpdates", {"offset": self.offset, "timeout": self.poll_timeout,
                                            "allowed_updates": ["message"]}) or []
        for update in updates:
            # Move the offset first, so a message that crashes us is not retried forever.
            self.offset = max(self.offset, int(update.get("update_id", 0)) + 1)
            self.handle_update(update)
        return len(updates)

    def run_forever(self) -> None:
        log.info("Telegram bot polling...")
        while True:
            try:
                self.poll_once()
            except Exception as exc:  # noqa: BLE001 - network hiccups: wait and retry
                log.warning("Polling error: %s", type(exc).__name__)
                time.sleep(5)


def main() -> None:
    logging.basicConfig(level=logging.INFO)
    token = os.environ.get("TELEGRAM_BOT_TOKEN", "").strip()
    if not token:
        raise SystemExit("Set TELEGRAM_BOT_TOKEN (from @BotFather) first.")
    from app import build_agent

    TelegramBot(build_agent(), token).run_forever()


if __name__ == "__main__":
    main()
