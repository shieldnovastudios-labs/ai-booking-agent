"""Booking logic with server-side guardrails.

The AI never writes to the calendar directly. It asks this module, which checks:
- the service exists, and the visit length comes from business.json (not from the AI);
- the visit fits working hours, minimum notice and the booking horizon;
- the address is in the service area, and name/phone are valid;
- the slot is actually free, re-checked under a lock right before the event is created,
  so two customers can never get the same slot from this server.
"""

from __future__ import annotations

import re
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Dict, List, Optional

from business import Business, BookingError
from calendars import Calendar, NewEvent, overlaps

MAX_RANGE_DAYS = 14
SLOTS_PER_DAY = 4


def _clean(value: Optional[str], limit: int) -> str:
    # Collapse whitespace and drop control characters; keeps calendar entries tidy.
    text = re.sub(r"[\x00-\x1f\x7f]+", " ", value or "")
    return re.sub(r"\s+", " ", text).strip()[:limit]


def normalize_phone(raw: str) -> str:
    digits = re.sub(r"\D", "", raw or "")
    if len(digits) == 11 and digits.startswith("1"):
        digits = digits[1:]
    if len(digits) != 10:
        raise BookingError("Please give a 10-digit US phone number.")
    return f"({digits[:3]}) {digits[3:6]}-{digits[6:]}"


def _spread(items: list, k: int) -> list:
    """Pick k items evenly spread from the list (all of them if k >= len)."""
    if k <= 0:
        return []
    if len(items) <= k:
        return list(items)
    if k == 1:
        return [items[0]]
    return [items[round(i * (len(items) - 1) / (k - 1))] for i in range(k)]


def label(dt: datetime) -> str:
    hour = dt.strftime("%I:%M %p").lstrip("0")
    return f"{dt:%a} {dt:%b} {dt.day}, {hour}"


@dataclass
class PendingBooking:
    service_id: str
    service_name: str
    start: datetime
    end: datetime
    customer_name: str
    phone: str
    address: str
    zip_code: str
    notes: str

    def key(self) -> tuple:
        return (self.service_id, self.start, self.customer_name.lower(), self.phone, self.address.lower(), self.notes)

    def summary(self) -> Dict[str, str]:
        return {
            "service": self.service_name,
            "date_time": f"{label(self.start)} - {self.end.strftime('%I:%M %p').lstrip('0')}",
            "start": self.start.strftime("%Y-%m-%dT%H:%M"),
            "customer_name": self.customer_name,
            "phone": self.phone,
            "address": self.address,
            "notes": self.notes or "(none)",
        }


class BookingService:
    def __init__(self, business: Business, calendar: Calendar):
        self.business = business
        self.calendar = calendar
        self._lock = threading.Lock()

    # ---------- availability ----------
    def availability(self, service_id: str, date_from: str, date_to: str, now: Optional[datetime] = None) -> dict:
        b = self.business
        service = b.service(service_id)
        first, last = b.parse_day(date_from), b.parse_day(date_to)
        if last < first:
            first, last = last, first
        earliest, latest = b.booking_window(now)
        first = max(first, earliest.date())
        last = min(last, latest.date(), first + timedelta(days=MAX_RANGE_DAYS - 1))
        if last < first:
            return {"service": service.name, "duration_minutes": service.duration_minutes, "slots": [],
                    "note": f"No bookable days in that range (online bookings: {b.min_notice_hours}h notice, "
                            f"up to {b.max_days_ahead} days ahead)."}

        range_start = datetime.combine(first, datetime.min.time(), b.tz)
        range_end = datetime.combine(last + timedelta(days=1), datetime.min.time(), b.tz)
        busy = self.calendar.busy(range_start, range_end)

        # Spread the offer over the range: a few times per day (morning to afternoon) for long
        # ranges, every free time for a single day.
        days = (last - first).days + 1
        per_day = max(SLOTS_PER_DAY, b.max_slots_returned // days)
        slots: List[dict] = []
        day = first
        while day <= last and len(slots) < b.max_slots_returned:
            free = []
            for start in b.candidate_starts(day, service.duration_minutes):
                end = start + timedelta(minutes=service.duration_minutes)
                if start >= earliest and not any(overlaps(start, end, s, e) for s, e in busy):
                    free.append(start)
            for start in _spread(free, min(per_day, b.max_slots_returned - len(slots))):
                slots.append({"start": start.strftime("%Y-%m-%dT%H:%M"), "label": label(start)})
            day += timedelta(days=1)
        return {
            "service": service.name,
            "duration_minutes": service.duration_minutes,
            "timezone": b.timezone,
            "searched": f"{first.isoformat()} to {last.isoformat()}",
            "slots": slots,
            "note": "Only these start times are free. Offer some of them; never offer other times.",
        }

    # ---------- booking ----------
    def prepare(self, service_id: str, start: str, customer_name: str, phone: str, address: str,
                notes: str = "", now: Optional[datetime] = None) -> PendingBooking:
        """Validate everything and check the slot is free. Does NOT book."""
        b = self.business
        service = b.service(service_id)
        start_dt = b.parse_local(start)
        b.check_slot_rules(start_dt, service.duration_minutes, now)

        name = _clean(customer_name, 80)
        if len(name) < 2:
            raise BookingError("Please give the customer's name.")
        phone_n = normalize_phone(phone)
        address_c = _clean(address, 200)
        if len(address_c) < 8:
            raise BookingError("Please give the full street address with ZIP code.")
        zip_code = b.zip_in_area(address_c)
        if not zip_code:
            raise BookingError(
                "That address is not in our service area (ZIP codes " + ", ".join(b.service_area_zips) +
                "), or the ZIP code is missing."
            )
        pending = PendingBooking(
            service_id=service.id, service_name=service.name, start=start_dt,
            end=start_dt + timedelta(minutes=service.duration_minutes),
            customer_name=name, phone=phone_n, address=address_c, zip_code=zip_code,
            notes=_clean(notes, 500),
        )
        self._ensure_free(pending)
        return pending

    def _ensure_free(self, pending: PendingBooking) -> None:
        for s, e in self.calendar.busy(pending.start, pending.end):
            if overlaps(s, e, pending.start, pending.end):
                raise BookingError("Sorry, that time was just taken. Please check availability again.")

    def book(self, pending: PendingBooking, now: Optional[datetime] = None, reference: str = "") -> dict:
        """Re-check rules and freeness under a lock, then create the event."""
        with self._lock:
            minutes = int((pending.end - pending.start).total_seconds() // 60)
            self.business.check_slot_rules(pending.start, minutes, now)
            self._ensure_free(pending)
            description = "\n".join(
                [
                    f"Service: {pending.service_name}",
                    f"Customer: {pending.customer_name}",
                    f"Phone: {pending.phone}",
                    f"Address: {pending.address}",
                    f"Notes: {pending.notes or '-'}",
                    f"Booked by the AI booking assistant{(' (' + reference + ')') if reference else ''}.",
                ]
            )
            event_id = self.calendar.create_event(
                NewEvent(pending.start, pending.end, f"{pending.service_name} - {pending.customer_name}", description)
            )
        result = pending.summary()
        result["status"] = "booked"
        result["event_id"] = event_id
        return result

