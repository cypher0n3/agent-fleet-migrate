"""Old stored times to ISO 8601 with an offset, to the second (R-FMT-014)."""

from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from .model import Job

_COMPACT = re.compile(r"(\d{8}T\d{6})\d*Z")


def parse(text: object) -> datetime | None:
    """Return the instant text names, or None when it is not a time with an offset."""
    if not isinstance(text, str):
        return None
    match = _COMPACT.fullmatch(text)
    if match:
        text = match[1] + "+00:00"
    try:
        moment = datetime.fromisoformat(text)
    except ValueError:
        return None
    return moment if moment.tzinfo else None


def written(moment: datetime, job: Job) -> str:
    """Return moment as stored text: UTC becomes the host's offset, and another offset stays."""
    if moment.utcoffset() == timedelta(0):
        moment = moment.astimezone(job.settings.zone)
    return moment.isoformat(timespec="seconds")


def convert(text: object, job: Job, where: str) -> str:
    """Return a stored time in the new form; a time that cannot be read is a problem and is returned unchanged."""
    moment = parse(text)
    if moment is None:
        job.notes.problem("unreadable-time", f"{where}: {text}")
        return str(text)
    result = written(moment, job)
    if result != text:
        job.notes.change("time-form")
    return result


def convert_epoch(value: object, job: Job, where: str) -> str:
    """Return a stored time that may also be seconds since 1970."""
    if isinstance(value, (int, float)):
        job.notes.change("time-form")
        return written(datetime.fromtimestamp(value, timezone.utc), job)
    return convert(value, job, where)


def now(job: Job) -> str:
    """Return the migration time in the stored form."""
    return written(job.settings.now.astimezone(timezone.utc), job)


def modified(job: Job) -> str:
    """Return the file's modification time in the stored form."""
    return written(datetime.fromtimestamp(job.source.modified, timezone.utc), job)


def compact(text: str) -> str:
    """Return a stored time as the compact form for ids (R-FMT-035)."""
    return datetime.fromisoformat(text).strftime("%Y%m%dT%H%M%S%z")


def convert_field(record: dict, key: str, job: Job, where: str) -> None:
    """Convert record[key] in place when it is present."""
    if key in record:
        record[key] = convert(record[key], job, f"{where}.{key}")
