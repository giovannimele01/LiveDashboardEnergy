"""Verification of the monitoring against the true drifts of the demo simulator (spec 0002, §8.5).

Only for evaluation: the true drifts are never an input of the alarms, the retraining or the
promotion (in a real setting they are unknown). The same logic serves the tuning report
(`scripts/monitoring_report.py`) and the API (`/api/monitoring/detection`).

- A true drift counts as detected if an alarm of a check meant for its family is raised within
  `DETECTION_DAYS` of its onset.
- An alarm is explained if a drift that affects the load started shortly before (or is still in
  place); otherwise it is a false alarm. Supply drifts (renewables, volatility) never affect the
  load: alarms during them are false alarms.
"""

from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np

DETECTION_DAYS = 14
PERMANENT_DAYS = 28  # a permanent drift is "in place" for this long after its onset
EXPECTED: dict[str, str] = {  # check -> drift family it is meant to detect
    "page_hinkley": "concept",
    "skill_28d": "concept",
    "ks_temp_fc": "covariate",
    "ks_temp_err": "forecast",
    "ks_load_rel_d1": "concept",
}
LOAD_FAMILIES = ("concept", "covariate", "forecast")


@dataclass(frozen=True)
class Window:
    family: str
    subtype: str
    start: date
    end: date


def _get(event: Any, name: str) -> Any:
    return event[name] if isinstance(event, Mapping) else getattr(event, name)


def windows(events: Iterable[Any]) -> list[Window]:
    """Drift events (simulator objects or their dicts) as date windows."""
    out = []
    for e in events:
        onset = _get(e, "onset")
        if isinstance(onset, str):
            onset = datetime.fromisoformat(onset)
        hours = _get(e, "ramp_hours") + (_get(e, "duration_hours") or PERMANENT_DAYS * 24)
        end = (onset + timedelta(hours=hours)).date()
        out.append(Window(_get(e, "family"), _get(e, "subtype"), onset.date(), end))
    return out


def explain(day: date, truth: Sequence[Window]) -> str | None:
    """Family of a load drift that started shortly before `day` or is still in place; with
    several, the one that started last (the most likely cause of a new alarm)."""
    candidates = [
        w
        for w in truth
        if w.family in LOAD_FAMILIES
        and w.start - timedelta(days=1) <= day <= max(w.end, w.start + timedelta(DETECTION_DAYS))
    ]
    return max(candidates, key=lambda w: w.start).family if candidates else None


def detection(
    alarms: Sequence[date], truth: Sequence[Window], family: str, first: date, last: date
) -> tuple[int, int, list[int]]:
    """(drifts of the family starting in [first, last], detected, delays in days)."""
    events = [w for w in truth if w.family == family and first <= w.start <= last]
    delays = []
    for w in events:
        hits = [(a - w.start).days for a in alarms if 0 <= (a - w.start).days <= DETECTION_DAYS]
        if hits:
            delays.append(min(hits))
    return len(events), len(delays), delays


def summary(
    alarms: Sequence[tuple[date, str]], events: Iterable[Any], first: date, last: date
) -> dict[str, Any]:
    """Raised alarms (day, check) against the true drifts of [first, last].

    Returns the drifts with how they were detected, the alarms with their explanation, and the
    totals per family.
    """
    truth = windows(events)
    in_period = [w for w in truth if first <= w.start <= last]
    drifts: list[dict[str, Any]] = []
    for w in in_period:
        hits = [
            (day, name)
            for day, name in alarms
            if EXPECTED.get(name) == w.family and 0 <= (day - w.start).days <= DETECTION_DAYS
        ]
        first_hit = min(hits) if hits else None
        drifts.append(
            {
                "family": w.family,
                "subtype": w.subtype,
                "start": w.start,
                "end": w.end,
                "detected": first_hit is not None,
                "detected_by": first_hit[1] if first_hit else None,
                "delay_days": (first_hit[0] - w.start).days if first_hit else None,
            }
        )
    explained = [
        {"day": day, "name": name, "explained_by": explain(day, truth)}
        for day, name in sorted(alarms)
        if name in EXPECTED
    ]
    families = []
    for family in LOAD_FAMILIES:
        mine = [d for d in drifts if d["family"] == family]
        delays = [d["delay_days"] for d in mine if d["detected"]]
        families.append(
            {
                "family": family,
                "drifts": len(mine),
                "detected": len(delays),
                "median_delay_days": float(np.median(delays)) if delays else None,
            }
        )
    return {
        "first": first,
        "last": last,
        "families": families,
        "drifts": drifts,
        "alarms": explained,
        "false_alarms": sum(1 for a in explained if a["explained_by"] is None),
        "supply_drifts": sum(1 for w in in_period if w.family not in LOAD_FAMILIES),
    }
