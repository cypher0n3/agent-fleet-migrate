"""The budget check-in result, pace.yaml, which each check-in replaces whole, so an old one is left as it is."""

from __future__ import annotations

from pathlib import Path

from ..model import Job, Output

KIND = "pace"


def claims(path: Path) -> bool:
    """Return whether path is the check-in result."""
    return path.name == "pace.yaml"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a check-in result."""
    return claims(path) and isinstance(data, dict)


def convert(job: Job) -> Output | None:
    """Return nothing, since the next check-in writes the new form."""
    job.notes.warn("next-check-in-replaces-it")
