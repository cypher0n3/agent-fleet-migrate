"""The budget parts of the monitor state, which the old tools read back from the event log (R-STATE-026)."""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from pathlib import Path

from . import names, places, times, yaml_lite
from .model import Job
from .old_log import Line, number

METER = re.compile(r"METER (?P<pool>\S+) (?P<read_at>\d{4}-\S+) (?:unreadable: (?P<error>.*?)"
                   r"|ok (?=.*\bused=)(?=.*\bstart=)(?=.*\bresets=)(?P<fields>\S+=\S+(?: \S+=\S+)*))(?P<dry> dry-run)?")
_START = re.compile(r"NOTIONAL-START (?P<pool>\S+) (?P<seat>\S+) (?P<kind>\S+) (?P<model>\S+) (?P<effort>\S+) "
                    r"(?P<at>\S+) used=(?P<used>[\d.]+)")
_BURN = re.compile(r"BURN (?P<pool>\S+) (?P<model>\S+) (?P<effort>\S+) (?P<rate>[\d.]+)")
_GRANTED = re.compile(r"(?:GRANT-ADD (?P<id>\S+) \S+ \S+ (?P<until>\S+)|BUDGET-ADD (?P<record>\S+) grant )(?:.*)")
_GRANT_START = re.compile(r"GRANT-START \S+ (?P<id>\S+) (?P<at>\S+)(?: used=(?P<used>[\d.]+))?(?: .*)?")
_REVOKED = re.compile(r"(?:GRANT-REMOVE|BUDGET-END) (?P<id>\S+)(?: .*)?")
_WINDOW_END = re.compile(r"WINDOW-END (?P<pool>\S+) used=(?P<used>[\d.-]+) target=(?P<target>[\d.]+) "
                         r"short=(?P<short>[\d.]+)")
_BURNS_KEPT = 10
_FAILED = re.compile(r"command (?:exited|could not start)\b.*")
_DAY = timedelta(days=1)


def error_code(text: str) -> str:
    """Return the code of an old reading's error text: its command failed or timed out, or its output was invalid."""
    if text.startswith("command timed out"):
        return "command_timeout"
    return "command_failed" if _FAILED.fullmatch(text) else "invalid_output"


@dataclass
class Reading:
    """One reading of a pool's meter, with what the readings before it say about its window."""

    at: datetime
    error: str | None
    dry_run: bool
    fields: dict[str, str]
    start: datetime = datetime.min
    resets: datetime = datetime.min
    drift: str = "none"
    early_reset: bool = False
    window: tuple[datetime, datetime] = (datetime.min, datetime.min)  # the start and reset in force

    @classmethod
    def read(cls, match: re.Match[str]) -> Reading:
        """Return the reading that a meter line holds."""
        fields = dict(word.split("=", 1) for word in (match["fields"] or "").split())
        reading = cls(times.parse(match["read_at"]), match["error"], bool(match["dry"]), fields)
        if not reading.error:
            reading.start, reading.resets = (times.parse(fields[key]) for key in ("start", "resets"))
        return reading

    @property
    def pending(self) -> bool:
        """Return whether the window still waits for its first use."""
        return not float(self.fields["used"]) and timedelta(0) <= self.at - self.start <= timedelta(minutes=15)

    def record(self, job: Job) -> dict[str, object]:
        """Return the reading as the new state holds it."""
        head = {"read_at": times.written(self.at, job), "result": "unreadable" if self.error else "ok",
                "dry_run": self.dry_run}
        if self.error:
            return {**head, "error": error_code(self.error)}
        return {**head, **self.values(job), "drift": self.drift, "early_reset": self.early_reset}

    def values(self, job: Job) -> dict[str, object]:
        """Return what the meter printed."""
        found = {"type": self.fields.get("kind", "used_percent"), "used": number(self.fields["used"]),
                 "start": times.written(self.start, job), "resets": times.written(self.resets, job)}
        if "free_resets" in self.fields:
            found["free_resets"] = int(self.fields["free_resets"])
        if "applicable" in self.fields:
            found["applicable"] = self.fields["applicable"] == "true"
        if "free_expires" in self.fields:
            found["free_expires"] = times.convert(self.fields["free_expires"], job, "free_expires")
        return found


@dataclass
class _Windows:
    """The last settled reading and the first good one of the window in force, as each reading of a pool is replayed."""

    hours: float | None
    settled: Reading | None = None
    good: Reading | None = None

    def place(self, reading: Reading) -> None:
        """Set a readable reading's drift, early reset, and window in force, and take it in."""
        length = timedelta(hours=self.hours) if self.hours else reading.resets - reading.start
        slack = min(timedelta(hours=1), length / 10)
        before = self.settled
        reading.early_reset = bool(before and reading.start - before.start > slack
                                   and before.resets - reading.at > slack)
        if reading.pending:
            reading.window = (reading.at, reading.resets)
            return
        reading.window = (reading.start, reading.resets)
        if abs(reading.resets - reading.start - length) > slack:
            reading.drift = "mismatch"
        elif self.good and abs(reading.start - self.good.start) <= slack < abs(reading.resets - self.good.resets):
            reading.drift = "moved"
        elif self.good and max(abs(reading.start - self.good.start), abs(reading.resets - self.good.resets)) <= slack:
            reading.window = (self.good.start, self.good.resets)
        if reading.drift != "none":
            if self.good and self.good.resets > reading.at:
                reading.window = (self.good.start, self.good.resets)
            else:
                reading.window = (reading.resets - length, reading.resets)
        elif self.good is None or abs(reading.start - self.good.start) > slack:
            self.good = reading  # the first of a window stays, so small shifts cannot add up
        self.settled = reading


@dataclass
class Pools:
    """Every pool's readings, oldest first."""

    readings: dict[str, list[Reading]] = field(default_factory=dict)

    @classmethod
    def read(cls, lines: list[Line], folders: list[Path], job: Job) -> Pools:
        """Return the readings that the meter lines of fleets' state folders hold."""
        found = cls()
        lengths = places.WindowHours([folder.name for folder in folders], job)
        windows: dict[str, _Windows] = {}
        for match in _matches(METER, lines):
            pool, reading = match["pool"], Reading.read(match)
            if not reading.error:
                if pool not in windows:
                    found.hours[pool] = lengths.of(pool)
                    windows[pool] = _Windows(found.hours[pool])
                windows[pool].place(reading)
            found.readings.setdefault(pool, []).append(reading)
        return found

    hours: dict[str, float | None] = field(default_factory=dict)

    def until(self, pool: str, moment: datetime) -> list[Reading]:
        """Return a pool's readable readings up to a moment."""
        return [reading for reading in self.readings.get(pool, []) if not reading.error and reading.at <= moment]

    def at(self, pool: str, moment: datetime) -> Reading | None:
        """Return the readable reading in force at a moment; the log holds a reading only when its value changed."""
        before = self.until(pool, moment)
        if not before or before[-1].at == moment:
            return before[-1] if before else None
        windows, again = _Windows(self.hours.get(pool)), replace(before[-1], at=moment, drift="none")
        for reading in [*(replace(item, drift="none") for item in before), again]:
            windows.place(reading)
        return again

    def state(self, job: Job) -> dict[str, dict]:
        """Return the state's readings map."""
        return {pool: _pool(readings, job) for pool, readings in self.readings.items()}

    def resets(self, pool: str, at: datetime, job: Job, record: str) -> str:
        """Return when the window of the reading made at a time resets; a reading that is gone is a gap."""
        good = [reading for reading in self.readings.get(pool, []) if not reading.error]
        for reading in good:
            if reading.at == at:
                return times.written(reading.resets, job)
        near = sorted(good, key=lambda reading: abs(reading.at - at))[:1]
        return times.missing(job, record, "resets", [
            {"value": times.written(reading.resets, job), "source": f"meter reading of {reading.at.isoformat()}"}
            for reading in near])


def _matches(pattern: re.Pattern[str], lines: list[Line]) -> Iterator[re.Match[str]]:
    return (match for line in lines if (match := pattern.fullmatch(line.text)))


def _pool(readings: list[Reading], job: Job) -> dict[str, object]:
    """Return the readings of one pool that the tools still need, each null when there is none."""
    now = job.settings.now
    today = now.astimezone(job.zone).date()
    good = [reading for reading in readings if not reading.error]
    changed = [reading for before, reading in zip([None, *readings], readings)
               if before is None or (before.error, before.fields) != (reading.error, reading.fields)]

    def newest(chosen: list[Reading]) -> dict[str, object] | None:
        return chosen[-1].record(job) if chosen else None

    return {
        "latest": newest(readings), "latest_ok": newest(good),
        "latest_live": newest([reading for reading in readings if not reading.dry_run]),
        "latest_settled": newest([reading for reading in good if not reading.pending]),
        "last_no_drift": newest([reading for reading in good if reading.drift == "none"]),
        "day_start": newest([reading for reading in good if reading.at.astimezone(job.zone).date() == today][:1]),
        "recent": [reading.record(job) for reading in changed if now - reading.at < _DAY]}


def notional(lines: list[Line], folder: Path, pools: Pools, job: Job) -> dict[str, dict]:
    """Return each pool's started notional seats, its burn check, and the burn measured for each model and effort.

    The burn check is from the first running seat. When every seat is blocked, tracking is paused and not reset
    (OQ-17g), so the check of the first paused seat stays.
    """
    found: dict[str, dict] = {}

    def pool(name: str) -> dict:
        return found.setdefault(name, {"seats": {}, "burn_check": None, "burn": {}})

    starts = list(_matches(_START, lines))
    seats = places.Seats(folder.name, job) if starts else None
    runs = {seat: seats.runs(seat) for seat in dict.fromkeys(match["seat"] for match in starts)}
    for match in starts:
        if runs[match["seat"]] is not None:
            pool(match["pool"])["seats"][match["seat"]] = match
    for match in _matches(_BURN, lines):
        rates = pool(match["pool"])["burn"].setdefault(match["model"], {}).setdefault(match["effort"], [])
        rates.append(number(match["rate"]))
        del rates[:-_BURNS_KEPT]
    for name, record in found.items():
        record["seats"] = {seat: _seat(match, pools, job) for seat, match in record["seats"].items()}
        counted = [seat for address, seat in record["seats"].items() if runs[address]] or record["seats"].values()
        if counted:
            first = min(counted, key=lambda seat: datetime.fromisoformat(seat["started_at"]))
            record["burn_check"] = {key: first[key] for key in ("started_at", "used", "resets")}
        job.notes.change("notional-state", name)
    return found


def _seat(match: re.Match[str], pools: Pools, job: Job) -> dict[str, object]:
    at = times.parse(match["at"])
    return {"tui": match["kind"], "model": match["model"], "effort": match["effort"],
            "started_at": times.written(at, job), "used": number(match["used"]),
            "resets": pools.resets(match["pool"], at, job, f"notional seat {match['seat']}")}


def grants(lines: list[Line], folder: Path, job: Job) -> dict[str, dict]:
    """Return each grant's status and first use, from the budget records and the log of a fleet's state folder."""
    ends, revoked = _granted(folder, job)
    for match in _matches(_GRANTED, lines):
        ends.setdefault(match["id"] or match["record"], times.parse(match["until"]))
    started = {match["id"]: match for match in _matches(_GRANT_START, lines)}
    revoked |= {match["id"] for match in _matches(_REVOKED, lines)}
    return {names.budget_id(grant, job): {
        "status": _status(end, grant in started, grant in revoked, job),
        **(_first_use(started[grant], job) if grant in started else {"started_at": None, "baseline": None})}
        for grant, end in {**dict.fromkeys(started), **ends}.items()}


def _granted(folder: Path, job: Job) -> tuple[dict[str, datetime | None], set[str]]:
    """Return when each grant record that covers the fleet ends, and the ids of the ended ones."""
    path = folder.parent.parent / "quartermaster" / "budget-records.yaml"
    records = yaml_lite.load(path)["records"] if path.is_file() else []
    if any("type" in record for record in records):
        job.notes.problem("budget-records-already-converted", str(path))
        return {}, set()
    given = [record for record in records if record["kind"] == "grant"]
    ending = {record["supersedes"] for record in given if "supersedes" in record}
    return {record["id"]: times.parse(record["until"]) for record in given
            if "supersedes" not in record and record["scope"].get("fleet", folder.name) == folder.name}, ending


def _status(end: datetime | None, started: bool, revoked: bool, job: Job) -> str:
    if revoked:
        return "revoked"
    if end and end <= job.settings.now:
        return "expired"
    return "started" if started else "granted"


def _first_use(match: re.Match[str], job: Job) -> dict[str, object]:
    """Return when a grant was first used and the pool's usage then; a usage that the log lost is a gap."""
    used = match["used"] or job.value(f"grant {match['id']}", "baseline")
    return {"started_at": times.convert(match["at"], job, f"grant {match['id']}"),
            "baseline": number(used) if used else None}


def last_windows(lines: list[Line], job: Job) -> dict[str, dict]:
    """Return the shortfall of each pool's newest finished window."""
    found = ((line.at, match) for line in lines if (match := _WINDOW_END.fullmatch(line.text)))
    return {match["pool"]: {"at": times.written(at, job), "used": number(match["used"]),
                            "target": number(match["target"]), "short": number(match["short"])} for at, match in found}
