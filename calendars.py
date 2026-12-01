"""Calendar backends behind one small interface.

- LocalCalendar: a JSON file. Used for the demo and the tests.
- GoogleCalendar: a real Google Calendar via a service account
  (freebusy query to find busy times, events.insert to book).

Both answer two questions only: "what is busy between A and B?" and
"create this event". All business rules live in booking.py.
"""

from __future__ import annotations

import json
import os
import threading
import uuid
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, List, Optional, Tuple

Interval = Tuple[datetime, datetime]


@dataclass
class NewEvent:
    start: datetime
    end: datetime
    summary: str
    description: str


class Calendar:
    """Interface. Times are timezone-aware datetimes."""

    def busy(self, start: datetime, end: datetime) -> List[Interval]:  # pragma: no cover - interface
        raise NotImplementedError

    def create_event(self, event: NewEvent) -> str:  # pragma: no cover - interface
        """Create the event and return its id."""
        raise NotImplementedError


def overlaps(a_start: datetime, a_end: datetime, b_start: datetime, b_end: datetime) -> bool:
    return a_start < b_end and b_start < a_end


class LocalCalendar(Calendar):
    """Events stored in a JSON file: {"events": [{"id", "start", "end", "summary", "description"}]}."""

    def __init__(self, path: Path):
        self.path = Path(path)
        self._lock = threading.Lock()

    def _load(self) -> List[dict]:
        if not self.path.exists():
            return []
        return json.loads(self.path.read_text(encoding="utf-8")).get("events", [])

    def _save(self, events: List[dict]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps({"events": events}, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)  # atomic on the same disk

    def events(self) -> List[dict]:
        with self._lock:
            return self._load()

    def busy(self, start: datetime, end: datetime) -> List[Interval]:
        with self._lock:
            out = []
            for ev in self._load():
                s, e = datetime.fromisoformat(ev["start"]), datetime.fromisoformat(ev["end"])
                if overlaps(s, e, start, end):
                    out.append((s, e))
            return sorted(out)

    def create_event(self, event: NewEvent) -> str:
        with self._lock:
            events = self._load()
            event_id = "local-" + uuid.uuid4().hex[:12]
            events.append(
                {
                    "id": event_id,
                    "start": event.start.isoformat(),
                    "end": event.end.isoformat(),
                    "summary": event.summary,
                    "description": event.description,
                }
            )
            self._save(events)
            return event_id

    def seed_if_missing(self, business: Any, today: Optional[date] = None) -> None:
        """Create the file with a few busy blocks on the next working days, so the demo looks real."""
        if self.path.exists():
            return
        today = today or business.now().date()
        blocks = [(1, "09:00", 120), (1, "13:00", 90), (2, "08:00", 240), (3, "10:30", 60), (3, "14:00", 120), (5, "09:00", 90)]
        events, day, working_days = [], today, []
        while len(working_days) < 6:
            day += timedelta(days=1)
            if business.hours_on(day):
                working_days.append(day)
        for index, hhmm, minutes in blocks:
            d = working_days[index - 1]
            start = datetime.combine(d, datetime.strptime(hhmm, "%H:%M").time(), business.tz)
            span = business.hours_on(d)
            end = min(start + timedelta(minutes=minutes), span[1])
            if start >= span[1]:
                continue
            events.append(
                {
                    "id": "seed-" + uuid.uuid4().hex[:8],
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "summary": "Existing job (sample)",
                    "description": "Pre-seeded busy time for the demo.",
                }
            )
        with self._lock:
            self._save(events)


def _rfc3339(dt: datetime) -> str:
    return dt.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _parse_google_time(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


class GoogleCalendar(Calendar):
    """A Google Calendar shared with a service account.

    `service` is a googleapiclient Resource for Calendar v3. Pass one in (tests use a
    mock), or use GoogleCalendar.from_env() to build it from a service-account key file.
    """

    SCOPES = ["https://www.googleapis.com/auth/calendar"]

    def __init__(self, calendar_id: str, service: Any, timezone_name: str = "UTC"):
        self.calendar_id = calendar_id
        self.service = service
        self.timezone_name = timezone_name

    @classmethod
    def from_env(cls, timezone_name: str) -> "GoogleCalendar":
        key_file = os.environ.get("GOOGLE_SERVICE_ACCOUNT_FILE", "").strip()
        calendar_id = os.environ.get("GOOGLE_CALENDAR_ID", "").strip()
        if not key_file or not calendar_id:
            raise RuntimeError("Set GOOGLE_SERVICE_ACCOUNT_FILE and GOOGLE_CALENDAR_ID to use Google Calendar.")
        # Imported here so the demo and tests run without the Google libraries installed.
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        creds = service_account.Credentials.from_service_account_file(key_file, scopes=cls.SCOPES)
        service = build("calendar", "v3", credentials=creds, cache_discovery=False)
        return cls(calendar_id, service, timezone_name)

    def busy(self, start: datetime, end: datetime) -> List[Interval]:
        body = {
            "timeMin": _rfc3339(start),
            "timeMax": _rfc3339(end),
            "timeZone": self.timezone_name,
            "items": [{"id": self.calendar_id}],
        }
        result = self.service.freebusy().query(body=body).execute()
        cal = result.get("calendars", {}).get(self.calendar_id, {})
        if cal.get("errors"):
            # e.g. the calendar was not shared with the service account. Never treat as "all free".
            raise RuntimeError(f"Google Calendar freebusy error: {cal['errors']}")
        return sorted((_parse_google_time(b["start"]), _parse_google_time(b["end"])) for b in cal.get("busy", []))

    def create_event(self, event: NewEvent) -> str:
        body = {
            "summary": event.summary,
            "description": event.description,
            "start": {"dateTime": event.start.isoformat(), "timeZone": self.timezone_name},
            "end": {"dateTime": event.end.isoformat(), "timeZone": self.timezone_name},
        }
        created = self.service.events().insert(calendarId=self.calendar_id, body=body).execute()
        return created["id"]
