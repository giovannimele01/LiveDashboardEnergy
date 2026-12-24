from datetime import UTC, date, datetime

import pandas as pd
import pytest

from app.domain.calendar_it import (
    BRIDGE,
    HOLIDAY,
    SATURDAY,
    WORKDAY,
    CalendarFrame,
    august_intensity,
    day_type,
    easter_sunday,
    is_bridge,
    is_christmas_period,
    is_holiday,
    national_holidays,
)


@pytest.mark.parametrize(
    ("year", "expected"),
    [
        (2019, date(2019, 4, 21)),
        (2024, date(2024, 3, 31)),
        (2025, date(2025, 4, 20)),
        (2026, date(2026, 4, 5)),
        (2027, date(2027, 3, 28)),
        (2038, date(2038, 4, 25)),
    ],
)
def test_easter_dates(year, expected):
    assert easter_sunday(year) == expected


def test_national_holidays_include_easter_monday_and_fixed_days():
    days = national_holidays(2026)
    assert len(days) == 12
    assert days[date(2026, 4, 6)] == "Lunedì dell'Angelo"
    assert is_holiday(date(2026, 8, 15)) and is_holiday(date(2026, 6, 2))
    assert not is_holiday(date(2026, 8, 14))


def test_bridges():
    # 2026-12-08 (Immacolata) is a Tuesday: Monday 7 is a bridge.
    assert is_bridge(date(2026, 12, 7))
    # 2027-04-25 is a Sunday: no bridge around it.
    assert not is_bridge(date(2027, 4, 26))
    # 2025-05-01 is a Thursday: Friday 2 is a bridge.
    assert is_bridge(date(2025, 5, 2))
    # A holiday is never a bridge, even when it is a Monday before a Tuesday holiday.
    assert not is_bridge(date(2023, 12, 25))


def test_day_types():
    assert day_type(date(2026, 12, 23)) == WORKDAY
    assert day_type(date(2026, 12, 19)) == SATURDAY
    assert day_type(date(2026, 12, 20)) == HOLIDAY  # Sunday
    assert day_type(date(2026, 12, 25)) == HOLIDAY  # Friday, Christmas
    assert day_type(date(2026, 12, 7)) == BRIDGE


def test_special_periods():
    assert august_intensity(date(2026, 8, 15)) == pytest.approx(1.0)
    assert 0 < august_intensity(date(2026, 8, 9)) < 1
    assert august_intensity(date(2026, 8, 1)) == 0.0
    assert is_christmas_period(date(2026, 12, 28)) and is_christmas_period(date(2027, 1, 6))
    assert not is_christmas_period(date(2027, 1, 7))


def test_calendar_frame_uses_local_time_and_handles_dst():
    # 2026-03-29: clocks go forward, the local day has 23 hours.
    idx = pd.date_range(
        datetime(2026, 3, 28, 23, tzinfo=UTC), datetime(2026, 3, 29, 21, tzinfo=UTC), freq="h"
    )
    cal = CalendarFrame(idx)
    assert len(idx) == 23
    assert set(cal.date) == {date(2026, 3, 29)}
    assert 2.0 not in cal.hour  # 02:00 does not exist that night
    assert (cal.day_type == HOLIDAY).all()  # Sunday
    # 23:00 UTC on 31 December is already New Year's Day in Rome.
    ny = CalendarFrame(pd.DatetimeIndex([datetime(2026, 12, 31, 23, tzinfo=UTC)]))
    assert ny.is_rest_day[0] and ny.christmas[0]
