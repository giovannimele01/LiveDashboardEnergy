"""Italian calendar: national holidays, bridge days and special periods.

Domain knowledge shared by the demo simulator and, later, by the ML feature engineering.
It does not depend on any data source. All functions work on local (Europe/Rome) dates.
"""

from datetime import date, timedelta

import numpy as np
import pandas as pd

LOCAL_TZ = "Europe/Rome"

# Day types, from the busiest to the quietest.
WORKDAY, BRIDGE, SATURDAY, HOLIDAY = "workday", "bridge", "saturday", "holiday"


def easter_sunday(year: int) -> date:
    """Gregorian Easter Sunday (anonymous Gregorian algorithm, a.k.a. Meeus/Jones/Butcher)."""
    a = year % 19
    b, c = divmod(year, 100)
    d, e = divmod(b, 4)
    f = (b + 8) // 25
    g = (b - f + 1) // 3
    h = (19 * a + b - d - g + 15) % 30
    i, k = divmod(c, 4)
    m = (32 + 2 * e + 2 * i - h - k) % 7
    n = (a + 11 * h + 22 * m) // 451
    month, day = divmod(h + m - 7 * n + 114, 31)
    return date(year, month, day + 1)


def national_holidays(year: int) -> dict[date, str]:
    """Italian national public holidays of `year` (local patron saints excluded)."""
    easter = easter_sunday(year)
    return {
        date(year, 1, 1): "Capodanno",
        date(year, 1, 6): "Epifania",
        easter: "Pasqua",
        easter + timedelta(days=1): "Lunedì dell'Angelo",
        date(year, 4, 25): "Festa della Liberazione",
        date(year, 5, 1): "Festa del Lavoro",
        date(year, 6, 2): "Festa della Repubblica",
        date(year, 8, 15): "Ferragosto",
        date(year, 11, 1): "Ognissanti",
        date(year, 12, 8): "Immacolata Concezione",
        date(year, 12, 25): "Natale",
        date(year, 12, 26): "Santo Stefano",
    }


def is_holiday(day: date) -> bool:
    return day in national_holidays(day.year)


def is_bridge(day: date) -> bool:
    """Monday before a Tuesday holiday, or Friday after a Thursday holiday."""
    if is_holiday(day):
        return False
    if day.weekday() == 0:
        return is_holiday(day + timedelta(days=1))
    if day.weekday() == 4:
        return is_holiday(day - timedelta(days=1))
    return False


def day_type(day: date) -> str:
    if day.weekday() == 6 or is_holiday(day):
        return HOLIDAY
    if day.weekday() == 5:
        return SATURDAY
    return BRIDGE if is_bridge(day) else WORKDAY


def august_intensity(day: date) -> float:
    """0..1: how deep into the mid-August shutdown `day` is (peak on 15 August)."""
    if day.month != 8 or not 8 <= day.day <= 24:
        return 0.0
    return float(np.cos((day.day - 15) / 10.0 * np.pi / 2.0))


def is_christmas_period(day: date) -> bool:
    """24 December - 6 January."""
    return (day.month == 12 and day.day >= 24) or (day.month == 1 and day.day <= 6)


class CalendarFrame:
    """Vectorised calendar features of a UTC DatetimeIndex, in local time."""

    def __init__(self, idx: pd.DatetimeIndex) -> None:
        local = idx.tz_convert(LOCAL_TZ)
        self.hour = np.asarray(local.hour, dtype=np.float64)
        self.dow = np.asarray(local.day_of_week)
        self.doy = np.asarray(local.day_of_year, dtype=np.float64)
        days = local.normalize().tz_localize(None)
        # Per-day features computed once per distinct date, then broadcast to the hours.
        unique, inverse = np.unique(np.asarray(days.date), return_inverse=True)
        types = np.array([day_type(d) for d in unique])
        self.day_type = types[inverse]
        self.august = np.array([august_intensity(d) for d in unique])[inverse]
        self.christmas = np.array([is_christmas_period(d) for d in unique])[inverse]
        self.date = np.asarray(days.date)

    @property
    def is_rest_day(self) -> np.ndarray:
        """Sundays and national holidays."""
        return np.asarray(self.day_type == HOLIDAY)
