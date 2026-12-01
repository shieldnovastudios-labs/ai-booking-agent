"""Business rules the server enforces: working hours, service area, visit lengths.

These come from business.json, not from the AI. The AI can suggest a time, but
only times that pass these checks can ever be booked.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from pathlib import Path
from typing import Dict, List, Optional, Tuple

try:
    from zoneinfo import ZoneInfo
except ImportError:  # pragma: no cover - Python < 3.9
    from backports.zoneinfo import ZoneInfo  # type: ignore

WEEKDAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
_ZIP_RE = re.compile(r"\b(\d{5})(?:-\d{4})?\b")


class BookingError(ValueError):
    """A request the server refuses. The message is safe to show to the AI and the customer."""


@dataclass(frozen=True)
class Service:
    id: str
    name: str
    duration_minutes: int


@dataclass
class Business:
    name: str
    timezone: str
    working_hours: Dict[str, Tuple[time, time]]
    service_area_zips: List[str]
    services: Dict[str, Service]
    slot_step_minutes: int = 30
    min_notice_hours: int = 12
    max_days_ahead: int = 45
    max_slots_returned: int = 16
    tz: ZoneInfo = field(init=False, repr=False)

    def __post_init__(self) -> None:
        self.tz = ZoneInfo(self.timezone)

    # ---------- loading ----------
    @classmethod
    def from_file(cls, path: Path) -> "Business":
        raw = json.loads(Path(path).read_text(encoding="utf-8"))
        hours = {}
        for day, (start, end) in raw["working_hours"].items():
            if day not in WEEKDAYS:
                raise ValueError(f"Unknown weekday in business.json: {day}")
            hours[day] = (time.fromisoformat(start), time.fromisoformat(end))
        services = {
            sid: Service(sid, s["name"], int(s["duration_minutes"])) for sid, s in raw["services"].items()
        }
        return cls(
            name=raw["name"],
            timezone=raw["timezone"],
            working_hours=hours,
            service_area_zips=[str(z) for z in raw["service_area_zips"]],
            services=services,
            slot_step_minutes=int(raw.get("slot_step_minutes", 30)),
            min_notice_hours=int(raw.get("min_notice_hours", 12)),
            max_days_ahead=int(raw.get("max_days_ahead", 45)),
            max_slots_returned=int(raw.get("max_slots_returned", 16)),
        )

    # ---------- helpers ----------
    def service(self, service_id: str) -> Service:
        try:
            return self.services[service_id]
        except KeyError:
            raise BookingError(f"Unknown service '{service_id}'. Valid ids: {', '.join(self.services)}.")

    def now(self) -> datetime:
        return datetime.now(self.tz)

    def parse_local(self, value: str) -> datetime:
        """Parse '2026-12-03T09:00' (business local time) or an ISO time with offset."""
        try:
            dt = datetime.fromisoformat(value.strip().replace("Z", "+00:00"))
        except (ValueError, AttributeError):
            raise BookingError(f"Invalid date/time '{value}'. Use YYYY-MM-DDTHH:MM in business local time.")
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=self.tz)
        return dt.astimezone(self.tz).replace(second=0, microsecond=0)

    def parse_day(self, value: str) -> date:
        try:
            return date.fromisoformat(value.strip()[:10])
        except (ValueError, AttributeError):
            raise BookingError(f"Invalid date '{value}'. Use YYYY-MM-DD.")

    def hours_on(self, day: date) -> Optional[Tuple[datetime, datetime]]:
        span = self.working_hours.get(WEEKDAYS[day.weekday()])
        if not span:
            return None
        return (datetime.combine(day, span[0], self.tz), datetime.combine(day, span[1], self.tz))

    def booking_window(self, now: Optional[datetime] = None) -> Tuple[datetime, datetime]:
        now = (now or self.now()).astimezone(self.tz)
        return now + timedelta(hours=self.min_notice_hours), now + timedelta(days=self.max_days_ahead)

    def check_slot_rules(self, start: datetime, duration_minutes: int, now: Optional[datetime] = None) -> None:
        """Raise BookingError unless the visit fits working hours, notice and the step grid."""
        end = start + timedelta(minutes=duration_minutes)
        span = self.hours_on(start.date())
        if span is None:
            raise BookingError(f"We are closed on {start.strftime('%A')}s.")
        if start < span[0] or end > span[1]:
            raise BookingError(
                f"That visit would run {start:%H:%M}-{end:%H:%M}, outside working hours "
                f"({span[0]:%H:%M}-{span[1]:%H:%M}) on {start:%A}."
            )
        if (start.minute % self.slot_step_minutes) != 0:
            raise BookingError(f"Visits start on the hour or half hour (every {self.slot_step_minutes} minutes).")
        earliest, latest = self.booking_window(now)
        if start < earliest:
            raise BookingError(f"Online bookings need at least {self.min_notice_hours} hours' notice.")
        if start > latest:
            raise BookingError(f"Online bookings are limited to {self.max_days_ahead} days ahead.")

    def zip_in_area(self, address: str) -> Optional[str]:
        """Return the service-area ZIP found in the address, or None."""
        for match in _ZIP_RE.finditer(address or ""):
            if match.group(1) in self.service_area_zips:
                return match.group(1)
        return None

    def candidate_starts(self, day: date, duration_minutes: int) -> List[datetime]:
        span = self.hours_on(day)
        if span is None:
            return []
        out, step = [], timedelta(minutes=self.slot_step_minutes)
        start = span[0]
        while start + timedelta(minutes=duration_minutes) <= span[1]:
            out.append(start)
            start += step
        return out
