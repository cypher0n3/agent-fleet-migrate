"""The full window records of the budget watch file, derived from the meter readings in the old event logs."""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from . import times
from .budget_state import Pools, Reading
from .model import Job
from .old_log import Line

_FLAGS = {"true": True, "false": False}
_TICK = timedelta(minutes=1)  # the lines of one tick follow its reading within this time


class Windows:
    """What the old logs say about the windows that the watch judged."""

    def __init__(self, lines: list[Line], folders: list[Path], job: Job) -> None:
        self.lines, self.job, self.pools = lines, job, Pools.read(lines, folders, job)

    def judged(self, kind: str, pool: str, day: str, text: str = "") -> datetime | None:
        """Return when the reading behind an alert was made: by the alert's own log line, else the day's last one."""
        found = [line.at for line in self.lines if line.text.startswith(f"{kind} {pool} ")
                 and (line.text == text if text else line.at.astimezone(self.job.zone).date().isoformat() == day)]
        if not found:
            return None
        same_tick = [reading.at for reading in self.pools.until(pool, found[-1]) if found[-1] - reading.at <= _TICK]
        return same_tick[-1] if same_tick else found[-1]

    def complete(self, window: dict[str, object], pool: str, where: str, at: datetime | None = None) -> dict:
        """Return a window with every field; one that no reading explains is a gap.

        An outage alert has only its tick, and its window is that of the last readable reading before it.
        """
        if "tick" in window:
            before = self.pools.until(pool, times.parse(window["tick"]))
            at = before[-1].at if before else None
        if "read_at" not in window:
            window["read_at"] = times.written(at, self.job) if at else times.missing(
                self.job, where, "window.read_at", self._readings(window, pool))
        moment = times.parse(window["read_at"])
        reading = self.pools.at(pool, moment) if moment else None
        if reading and "start" not in window:
            window.update(zip(("start", "resets"), self._force(reading)))
        if reading and ("drift" in window or self._force(reading) == (window["start"], window["resets"])):
            found = {"drift": reading.drift, "early_reset": reading.early_reset}
        else:
            found = {}
        for key in ("start", "resets"):
            if key not in window:
                window[key] = times.missing(self.job, where, f"window.{key}", [])
        if "drift" not in window:
            window["drift"] = found.get("drift") or self.job.value(where, "window.drift")
        if "early_reset" in found:
            window["early_reset"] = found["early_reset"]
        else:
            window["early_reset"] = _FLAGS.get(str(self.job.value(where, "window.early_reset")).lower())
        return {key: window[key] for key in ("start", "resets", "read_at", "drift", "early_reset")}

    def _force(self, reading: Reading) -> tuple[str, str]:
        """Return the window in force at a reading, as stored times."""
        return times.written(reading.window[0], self.job), times.written(reading.window[1], self.job)

    def _readings(self, window: dict[str, object], pool: str) -> list[dict[str, str]]:
        """Return the times of the readings that showed a window, newest first."""
        key = (window.get("start"), window.get("resets"))
        return [{"value": times.written(reading.at, self.job), "source": "meter reading"}
                for reading in reversed(self.pools.readings.get(pool, []))
                if not reading.error and self._force(reading) == key][:3]
