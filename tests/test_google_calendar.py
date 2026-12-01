"""GoogleCalendar with a mocked Google API client (no network, no Google account).

These tests check that we call the Calendar v3 API the documented way
(freebusy.query and events.insert) and handle its answers. They cannot prove a
live Google account is configured correctly; see the README setup steps.
"""

from datetime import datetime
from unittest.mock import MagicMock

import pytest

from booking import BookingService
from business import BookingError
from calendars import GoogleCalendar, NewEvent


def mock_service(busy=None, errors=None, event_id="evt_123"):
    service = MagicMock()
    cal = {"busy": busy or []}
    if errors:
        cal["errors"] = errors
    service.freebusy.return_value.query.return_value.execute.return_value = {"calendars": {"cal@example.com": cal}}
    service.events.return_value.insert.return_value.execute.return_value = {"id": event_id}
    return service


def test_busy_uses_freebusy_query(business):
    service = mock_service(busy=[{"start": "2026-12-03T13:00:00Z", "end": "2026-12-03T17:00:00Z"}])
    gcal = GoogleCalendar("cal@example.com", service, business.timezone)
    start = datetime(2026, 12, 3, 0, 0, tzinfo=business.tz)
    end = datetime(2026, 12, 4, 0, 0, tzinfo=business.tz)
    result = gcal.busy(start, end)

    body = service.freebusy.return_value.query.call_args.kwargs["body"]
    assert body["items"] == [{"id": "cal@example.com"}]
    assert body["timeMin"] == "2026-12-03T05:00:00Z" and body["timeMax"] == "2026-12-04T05:00:00Z"
    assert result[0][0].astimezone(business.tz).hour == 8  # 13:00 UTC = 8:00 Eastern


def test_freebusy_errors_are_never_treated_as_free(business):
    gcal = GoogleCalendar("cal@example.com", mock_service(errors=[{"reason": "notFound"}]), business.timezone)
    with pytest.raises(RuntimeError, match="notFound"):
        gcal.busy(datetime(2026, 12, 3, tzinfo=business.tz), datetime(2026, 12, 4, tzinfo=business.tz))


def test_create_event_uses_events_insert(business):
    service = mock_service()
    gcal = GoogleCalendar("cal@example.com", service, business.timezone)
    start = datetime(2026, 12, 3, 13, 0, tzinfo=business.tz)
    event_id = gcal.create_event(NewEvent(start, start.replace(hour=14, minute=30), "TV mounting - Dana", "details"))
    assert event_id == "evt_123"
    kwargs = service.events.return_value.insert.call_args.kwargs
    assert kwargs["calendarId"] == "cal@example.com"
    assert kwargs["body"]["start"] == {"dateTime": "2026-12-03T13:00:00-05:00", "timeZone": "America/New_York"}
    assert kwargs["body"]["summary"] == "TV mounting - Dana"


def test_booking_service_on_google_refuses_busy_slot_and_books_free_one(business, now):
    service = mock_service(busy=[{"start": "2026-12-03T18:00:00Z", "end": "2026-12-03T19:00:00Z"}])  # 1-2 pm
    booking = BookingService(business, GoogleCalendar("cal@example.com", service, business.timezone))
    with pytest.raises(BookingError, match="just taken"):
        booking.prepare("tv_mounting", "2026-12-03T13:00", "Dana", "5550104477", "42 Harbor Ln 55503", "", now=now)
    pending = booking.prepare("tv_mounting", "2026-12-03T10:00", "Dana", "5550104477", "42 Harbor Ln 55503", "", now=now)
    assert booking.book(pending, now=now)["event_id"] == "evt_123"
    slots = booking.availability("tv_mounting", "2026-12-03", "2026-12-03", now=now)["slots"]
    assert not any(s["start"] in ("2026-12-03T12:00", "2026-12-03T12:30", "2026-12-03T13:00", "2026-12-03T13:30") for s in slots)


def test_from_env_requires_settings(business, monkeypatch):
    monkeypatch.delenv("GOOGLE_SERVICE_ACCOUNT_FILE", raising=False)
    monkeypatch.delenv("GOOGLE_CALENDAR_ID", raising=False)
    with pytest.raises(RuntimeError, match="GOOGLE_SERVICE_ACCOUNT_FILE"):
        GoogleCalendar.from_env(business.timezone)
