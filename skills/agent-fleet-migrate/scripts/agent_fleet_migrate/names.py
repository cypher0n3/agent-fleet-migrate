"""Old agent names to name@fleet addresses and identity records (R-FMT-018, R-FMT-032, R-FMT-033)."""

from __future__ import annotations

import re

from .model import Job

_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_BARE = re.compile(_NAME)
_ADDRESS = re.compile(f"{_NAME}@{_NAME}")
MONITOR = "fleet-monitor"
STATE_FOLDER = "fleet-monitor"


def is_address(text: str) -> bool:
    """Return whether text is already name@fleet."""
    return _ADDRESS.fullmatch(text) is not None


def fleet_of(job: Job) -> str | None:
    """Return the caller's fleet, else the one a monitor state folder's path names."""
    folder = job.source.path.parent
    return job.settings.fleet or (folder.name if folder.parent.name == STATE_FOLDER else None)


def lookup(text: str, job: Job) -> str | None:
    """Return text as an address, or None when it is not an agent name; a missing fleet is a problem."""
    text = job.settings.names.get(text, text)
    if is_address(text):
        return text
    if _BARE.fullmatch(text) is None:
        return None
    fleet = fleet_of(job)
    if fleet is None:
        job.notes.problem("fleet-needed")
        return None
    return f"{text}@{fleet}"


def address(text: object, job: Job, where: str) -> str:
    """Return text as an address; a name that cannot be one is a problem and is returned unchanged."""
    found = lookup(str(text), job)
    if found is None:
        job.notes.problem("unresolved-name", f"{where}: {text}")
        return str(text)
    if found != text:
        job.notes.change("address-form")
    return found


def identity(text: object, job: Job, where: str) -> dict[str, str]:
    """Return text as an identity record; its type is unknown in the old formats and is left out."""
    name, _, fleet = address(text, job, where).partition("@")
    return {"name": name, "fleet": fleet}


def convert_field(record: dict, key: str, job: Job, where: str) -> None:
    """Convert record[key] to an address in place when it is present."""
    if key in record:
        record[key] = address(record[key], job, f"{where}.{key}")
