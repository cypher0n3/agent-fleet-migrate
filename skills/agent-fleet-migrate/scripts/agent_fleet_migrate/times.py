"""Old stored times to ISO 8601 with an offset, to the second (R-FMT-014)."""

from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .model import Job

_COMPACT = re.compile(r"(\d{8}T\d{6})\d*Z")
_ID_TIME = re.compile(r"(?<!\d)\d{8}T\d{6,}Z")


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
    """Return moment as stored text, in the host's zone, or in a work log's own (R-FMT-014, R-FMT-015)."""
    return moment.astimezone(job.zone).isoformat(timespec="seconds")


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


def missing(job: Job, record: str, name: str, candidates: list[dict]) -> str:
    """Return the fill file's time for a field that the old file lacks; empty while it is a gap."""
    value = job.value(record, name, candidates)
    return convert(value, job, f"{record}.{name}") if value else ""


def file_time(job: Job) -> list[dict[str, str]]:
    """Return the file's modification time as a candidate; copying a file changes it."""
    return [{"value": modified(job), "source": "file modification time"}]


def now(job: Job) -> str:
    """Return the migration time in the stored form."""
    return written(job.settings.now.astimezone(timezone.utc), job)


def modified(job: Job) -> str:
    """Return the file's modification time in the stored form."""
    return written(datetime.fromtimestamp(job.source.modified, timezone.utc), job)


def compact(text: str) -> str:
    """Return a stored time as the compact form for ids (R-FMT-035)."""
    return datetime.fromisoformat(text).strftime("%Y%m%dT%H%M%S%z")


def convert_id(text: str, job: Job) -> str:
    """Return an old id whose UTC compact time is now in the host's zone, wherever it is (R-FMT-035)."""
    return _ID_TIME.sub(lambda match: compact(convert(match[0], job, "id")), text)


def convert_field(record: dict, key: str, job: Job, where: str) -> None:
    """Convert record[key] in place when it is present."""
    if key in record:
        record[key] = convert(record[key], job, f"{where}.{key}")
