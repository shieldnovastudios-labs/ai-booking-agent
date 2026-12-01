from datetime import datetime, timedelta

import pytest

from business import BookingError
from calendars import NewEvent


def busy(calendar, business, start, minutes):
    s = datetime.fromisoformat(start).replace(tzinfo=business.tz)
    calendar.create_event(NewEvent(s, s + timedelta(minutes=minutes), "Existing job", ""))


def prep(booking, now, start="2026-12-03T13:00", service="tv_mounting", address="42 Harbor Lane, Saltmarsh 55503"):
    return booking.prepare(service, start, "Dana Reyes", "555-010-4477", address, "drywall", now=now)


def test_availability_skips_busy_times_and_respects_hours(booking, business, calendar, now):
    busy(calendar, business, "2026-12-03T08:00", 240)  # Thursday morning taken
    result = booking.availability("tv_mounting", "2026-12-03", "2026-12-03", now=now)
    starts = [s["start"] for s in result["slots"]]
    assert starts[0] == "2026-12-03T12:00"
    assert all(s >= "2026-12-03T12:00" for s in starts)
    assert result["duration_minutes"] == 90


def test_availability_saturday_short_day_and_sunday_closed(booking, now):
    sat = booking.availability("handyman_half_day", "2026-12-05", "2026-12-05", now=now)["slots"]
    assert [s["start"] for s in sat] == ["2026-12-05T09:00"]  # 4 hours fits only 9:00-13:00
    assert booking.availability("handyman_hour", "2026-12-06", "2026-12-06", now=now)["slots"] == []


def test_availability_respects_minimum_notice(booking, now):
    # 12 hours from Tue 10:00 is Tue 22:00, so nothing today and Wed starts at 8:00.
    slots = booking.availability("handyman_hour", "2026-12-01", "2026-12-02", now=now)["slots"]
    assert slots and slots[0]["start"] == "2026-12-02T08:00"


def test_unknown_service_is_refused(booking, now):
    with pytest.raises(BookingError, match="Unknown service"):
        booking.availability("roof_repair", "2026-12-02", "2026-12-03", now=now)


@pytest.mark.parametrize(
    "start, message",
    [
        ("2026-12-06T10:00", "closed on Sunday"),
        ("2026-12-03T16:00", "outside working hours"),  # 90 min would end 17:30
        ("2026-12-05T12:00", "outside working hours"),  # Saturday closes 13:00
        ("2026-12-03T07:00", "outside working hours"),
        ("2026-12-01T15:00", "notice"),
        ("2027-03-01T10:00", "days ahead"),
        ("2026-12-03T10:15", "half hour"),
    ],
)
def test_outside_rules_is_refused(booking, now, start, message):
    with pytest.raises(BookingError, match=message):
        prep(booking, now, start=start)


def test_out_of_area_and_bad_contact_details_refused(booking, now):
    with pytest.raises(BookingError, match="service area"):
        prep(booking, now, address="12 Main St, Springfield 90210")
    with pytest.raises(BookingError, match="service area"):
        prep(booking, now, address="12 Main St, no zip here")
    with pytest.raises(BookingError, match="phone"):
        booking.prepare("tv_mounting", "2026-12-03T13:00", "Dana", "12345", "42 Harbor Lane 55503", "", now=now)
    with pytest.raises(BookingError, match="name"):
        booking.prepare("tv_mounting", "2026-12-03T13:00", " ", "555-010-4477", "42 Harbor Lane 55503", "", now=now)


def test_visit_length_comes_from_service_list(booking, calendar, now):
    pending = prep(booking, now)
    booking.book(pending, now=now)
    ev = calendar.events()[0]
    assert ev["start"].startswith("2026-12-03T13:00") and ev["end"].startswith("2026-12-03T14:30")
    assert "Dana Reyes" in ev["description"] and "(555) 010-4477" in ev["description"]


def test_double_booking_is_refused(booking, calendar, now):
    first = prep(booking, now)
    second = prep(booking, now, start="2026-12-03T13:30")  # overlaps 13:00-14:30
    booking.book(first, now=now)
    with pytest.raises(BookingError, match="just taken"):
        booking.book(second, now=now)
    with pytest.raises(BookingError, match="just taken"):
        prep(booking, now, start="2026-12-03T14:00")
    assert len(calendar.events()) == 1
    prep(booking, now, start="2026-12-03T14:30")  # back-to-back is fine


def test_seed_creates_busy_blocks_on_working_days(business, calendar):
    calendar.seed_if_missing(business, today=datetime(2026, 12, 1).date())
    events = calendar.events()
    assert len(events) >= 5
    for ev in events:
        start = datetime.fromisoformat(ev["start"])
        assert start.weekday() != 6
    calendar.seed_if_missing(business)  # second call does nothing
    assert len(calendar.events()) == len(events)


def test_long_range_offers_morning_and_afternoon_each_day(booking, now):
    result = booking.availability("handyman_hour", "2026-12-02", "2026-12-15", now=now)
    slots = [s["start"] for s in result["slots"]]
    assert len(slots) == 16
    first_day = [s for s in slots if s.startswith("2026-12-02")]
    assert first_day[0].endswith("08:00") and first_day[-1].endswith("16:00")
