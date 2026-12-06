"""Nightly scheduler: fires the "update all" job at the configured local time."""

from __future__ import annotations

import json
import logging
import threading
from datetime import datetime, timedelta

from .config import Config
from .jobs import JobManager, UpdateBusy

log = logging.getLogger("updater.scheduler")

# If the container was down at the scheduled time, still run when it comes
# back within this window; later than that, wait for the next slot.
GRACE = timedelta(minutes=30)


class Scheduler:
    def __init__(self, config: Config, jobs: JobManager):
        self.config = config
        self.jobs = jobs
        self.state_path = config.data_dir / "scheduler.json"
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="scheduler", daemon=True).start()

    def _last_fired(self) -> str | None:
        try:
            return json.loads(self.state_path.read_text()).get("last_fired")
        except (OSError, ValueError):
            return None

    def _mark_fired(self, slot: datetime) -> None:
        self.state_path.write_text(json.dumps({"last_fired": slot.isoformat()}))

    def _slot_for(self, day: datetime) -> datetime:
        hour, minute = map(int, self.config.get("schedule_time").split(":"))
        return day.replace(hour=hour, minute=minute, second=0, microsecond=0)

    def next_run(self) -> datetime | None:
        if not self.config.get("schedule_enabled"):
            return None
        days = set(self.config.get("schedule_days"))
        if not days:
            return None
        now = datetime.now(self.config.tz())
        for offset in range(8):
            slot = self._slot_for(now + timedelta(days=offset))
            if slot > now and slot.weekday() in days:
                return slot
        return None

    def _due_slot(self) -> datetime | None:
        if not self.config.get("schedule_enabled") or not self.config.is_configured():
            return None
        now = datetime.now(self.config.tz())
        slot = self._slot_for(now)
        if slot.weekday() not in set(self.config.get("schedule_days")):
            return None
        if not slot <= now < slot + GRACE:
            return None
        if self._last_fired() == slot.isoformat():
            return None
        return slot

    def _loop(self) -> None:
        while not self._stop.wait(15):
            try:
                slot = self._due_slot()
                if slot:
                    self.jobs.submit("all", trigger="schedule")
                    self._mark_fired(slot)
                    log.info("Starting scheduled update for %s", slot.isoformat())
            except UpdateBusy:
                continue
            except Exception:  # noqa: BLE001
                log.exception("Scheduler tick failed")
