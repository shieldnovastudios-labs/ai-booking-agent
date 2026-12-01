import os
import sys
import tempfile
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
# Importing app.py builds the default agent; keep its data files out of the repo.
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="booking-agent-test-"))
os.environ.pop("ANTHROPIC_API_KEY", None)
os.environ.pop("CALENDAR_BACKEND", None)

from booking import BookingService  # noqa: E402
from business import Business  # noqa: E402
from calendars import LocalCalendar  # noqa: E402
from handoffs import HandoffStore  # noqa: E402


@pytest.fixture
def business():
    return Business.from_file(ROOT / "business.json")


@pytest.fixture
def now(business):
    # Tuesday, December 1, 2026, 10:00 am business time.
    return datetime(2026, 12, 1, 10, 0, tzinfo=business.tz)


@pytest.fixture
def calendar(tmp_path):
    return LocalCalendar(tmp_path / "calendar.json")


@pytest.fixture
def booking(business, calendar):
    return BookingService(business, calendar)


@pytest.fixture
def handoffs(tmp_path):
    return HandoffStore(tmp_path / "handoffs.jsonl")


# ---------- fake Claude responses ----------

def text(t):
    return SimpleNamespace(type="text", text=t)


def thinking():
    return SimpleNamespace(type="thinking", thinking="", signature="sig")


def tool_use(name, inp, id_="toolu_1"):
    return SimpleNamespace(type="tool_use", id=id_, name=name, input=inp)


def response(*blocks, stop_reason=None):
    if stop_reason is None:
        stop_reason = "tool_use" if any(b.type == "tool_use" for b in blocks) else "end_turn"
    return SimpleNamespace(content=list(blocks), stop_reason=stop_reason)


class FakeClient:
    """Returns scripted responses in order and records every request."""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = []
        self.beta = SimpleNamespace(messages=SimpleNamespace(create=self._create))

    def _create(self, **kwargs):
        # Snapshot the messages: the agent keeps appending to the same list.
        snap = dict(kwargs)
        snap["messages"] = [dict(m, content=list(m["content"])) for m in kwargs["messages"]]
        self.calls.append(snap)
        item = self.responses.pop(0)
        return item(kwargs) if callable(item) else item
