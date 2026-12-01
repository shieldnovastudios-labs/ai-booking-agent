"""Web server: the chat widget, POST /chat, and a simple handoffs page.

Run:  uvicorn app:app --port 8000
"""

from __future__ import annotations

import html
import logging
import os
import threading
import time
import uuid
from collections import defaultdict, deque
from pathlib import Path
from typing import Deque, Dict, Optional

import anthropic
from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from agent import BookingAgent, load_docs
from booking import BookingService
from business import Business
from calendars import GoogleCalendar, LocalCalendar
from handoffs import HandoffStore

BASE_DIR = Path(__file__).resolve().parent
DOCS_DIR = Path(os.environ.get("DOCS_DIR", BASE_DIR / "docs"))
DATA_DIR = Path(os.environ.get("DATA_DIR", BASE_DIR / "data"))
BUSINESS_FILE = Path(os.environ.get("BUSINESS_FILE", BASE_DIR / "business.json"))
MAX_MESSAGE_CHARS = int(os.environ.get("MAX_MESSAGE_CHARS", "1000"))
RATE_LIMIT = int(os.environ.get("RATE_LIMIT_PER_MINUTE", "15"))

# Logs go to the console and never include what customers typed.
log = logging.getLogger("booking-agent")


class RateLimiter:
    """At most `limit` requests per key in a sliding 60-second window (in memory)."""

    def __init__(self, limit: int, window: float = 60.0):
        self.limit, self.window = limit, window
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)
        self._lock = threading.Lock()

    def allow(self, key: str, now: Optional[float] = None) -> bool:
        now = time.monotonic() if now is None else now
        with self._lock:
            hits = self._hits[key]
            while hits and now - hits[0] >= self.window:
                hits.popleft()
            if len(hits) >= self.limit:
                return False
            hits.append(now)
            return True


class ChatRequest(BaseModel):
    conversation_id: Optional[str] = Field(None, pattern=r"^[A-Za-z0-9_-]{8,64}$")
    message: str = Field(..., min_length=1, max_length=MAX_MESSAGE_CHARS)


def build_agent() -> BookingAgent:
    business = Business.from_file(BUSINESS_FILE)
    if os.environ.get("CALENDAR_BACKEND", "local").lower() == "google":
        calendar = GoogleCalendar.from_env(business.timezone)
    else:
        calendar = LocalCalendar(DATA_DIR / "calendar.json")
        calendar.seed_if_missing(business)
    handoffs = HandoffStore(DATA_DIR / "handoffs.jsonl", os.environ.get("HANDOFF_WEBHOOK_URL", ""))
    return BookingAgent(business, BookingService(business, calendar), handoffs, load_docs(DOCS_DIR))


def create_app(agent: Optional[BookingAgent] = None, limiter: Optional[RateLimiter] = None) -> FastAPI:
    app = FastAPI(title="AI Booking Agent", docs_url=None, redoc_url=None)
    app.state.agent = agent or build_agent()
    app.state.limiter = limiter or RateLimiter(RATE_LIMIT)

    @app.post("/chat")
    def chat(body: ChatRequest, request: Request):
        ip = request.client.host if request.client else "unknown"
        if not app.state.limiter.allow(ip):
            raise HTTPException(429, "Too many messages. Please wait a minute and try again.")
        if not body.message.strip():
            raise HTTPException(422, "Please type a message.")
        conversation_id = body.conversation_id or uuid.uuid4().hex
        try:
            result = app.state.agent.reply(conversation_id, body.message.strip(), channel="web")
        except RuntimeError as exc:  # missing API key / calendar config
            log.error("%s", exc)
            raise HTTPException(503, "The assistant is not configured yet.")
        except anthropic.RateLimitError:
            log.warning("Anthropic rate limit reached")
            raise HTTPException(503, "The assistant is busy. Please try again in a minute.")
        except anthropic.APIStatusError as exc:
            log.error("Claude API error %s (request id %s)", exc.status_code, getattr(exc, "request_id", None))
            raise HTTPException(502, "The assistant is unavailable right now. Please try again later.")
        except anthropic.APIConnectionError:
            log.error("Could not reach the Claude API")
            raise HTTPException(502, "The assistant is unavailable right now. Please try again later.")
        data = result.to_dict()
        data["conversation_id"] = conversation_id
        return data

    # NOTE: no login on the admin pages in this demo. Add authentication before real use.
    @app.get("/admin/handoffs.json")
    def handoffs_json():
        return {"handoffs": app.state.agent.handoffs.list()}

    @app.get("/admin/handoffs", response_class=HTMLResponse)
    def handoffs_page():
        rows = []
        for h in app.state.agent.handoffs.list():
            cells = [h.get("created_at", ""), h.get("channel", ""), h.get("reason", ""), h.get("summary", ""),
                     h.get("customer_contact", ""), h.get("conversation_id", "")[:12]]
            rows.append("<tr>" + "".join(f"<td>{html.escape(str(c))}</td>" for c in cells) + "</tr>")
        body = "".join(rows) or '<tr><td colspan="6" class="empty">No handoffs yet.</td></tr>'
        return HTML_ADMIN.replace("{{ROWS}}", body)

    @app.get("/healthz")
    def healthz():
        return {"ok": True}

    @app.get("/", include_in_schema=False)
    def index():
        return FileResponse(BASE_DIR / "static" / "index.html")

    app.mount("/static", StaticFiles(directory=BASE_DIR / "static"), name="static")
    return app


HTML_ADMIN = """<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>Handoffs</title>
<style>
:root{--bg:#f7f6f2;--panel:#fff;--text:#1b1f24;--muted:#5d6672;--line:#e3e1da;--accent:#0b6e75}
@media (prefers-color-scheme:dark){:root{--bg:#121416;--panel:#1b1e21;--text:#eceef0;--muted:#a2a9b1;--line:#2c3136;--accent:#4fd1c5}}
body{margin:0;background:var(--bg);color:var(--text);font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
main{max-width:1100px;margin:0 auto;padding:32px 16px}
h1{font-size:22px;margin:0 0 4px}.sub{color:var(--muted);margin:0 0 20px}
.wrap{overflow-x:auto;background:var(--panel);border:1px solid var(--line);border-radius:12px}
table{border-collapse:collapse;width:100%;min-width:760px}th,td{text-align:left;vertical-align:top;padding:10px 12px;border-bottom:1px solid var(--line)}
th{font-size:12px;text-transform:uppercase;letter-spacing:.05em;color:var(--muted)}td.empty{color:var(--muted);text-align:center;padding:28px}
</style></head><body><main><h1>Handoffs</h1>
<p class="sub">Conversations the assistant passed to a person (newest first). Demo page with no login: add authentication before real use.</p>
<div class="wrap"><table><thead><tr><th>Time (UTC)</th><th>Channel</th><th>Reason</th><th>Summary</th><th>Contact</th><th>Conversation</th></tr></thead>
<tbody>{{ROWS}}</tbody></table></div></main></body></html>"""


app = create_app()
