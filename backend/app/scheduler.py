"""Periodic jobs (APScheduler, in-process).

A single interval job drives the demo simulation: rescheduling it changes the cadence at
runtime without restarting the application.
"""

from collections.abc import Callable

from apscheduler.jobstores.base import JobLookupError
from apscheduler.schedulers.background import BackgroundScheduler


class IntervalTicker:
    JOB_ID = "data-tick"

    def __init__(self) -> None:
        self._scheduler = BackgroundScheduler(timezone="UTC")

    def start(self) -> None:
        self._scheduler.start()

    def shutdown(self) -> None:
        if self._scheduler.running:
            self._scheduler.shutdown(wait=False)

    def schedule(self, interval_s: int, fn: Callable[[], None]) -> None:
        self._scheduler.add_job(
            fn,
            "interval",
            seconds=interval_s,
            id=self.JOB_ID,
            replace_existing=True,
            max_instances=1,  # a slow tick is skipped, never run twice in parallel
            coalesce=True,
        )

    def cancel(self) -> None:
        try:
            self._scheduler.remove_job(self.JOB_ID)
        except JobLookupError:
            pass
