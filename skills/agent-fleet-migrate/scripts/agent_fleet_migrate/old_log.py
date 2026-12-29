"""A fleet's old event log with its rotated backups, for the state that the monitor used to read back from it."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from . import times, yaml_lite
from .model import Job

CARRIED = re.compile(r"(?P<text>.*) carried-from \S+", re.DOTALL)


@dataclass(frozen=True)
class Line:
    """One dated line of the log, without the mark of the rotation that carried it."""

    at: datetime
    text: str


def read(folder: Path, job: Job) -> list[Line]:
    """Return every dated line in the logs of a fleet's state folder once, oldest first."""
    logs = [*sorted(folder.glob("event_log.yaml.bak-*-rotate")), folder / "event_log.yaml"]
    found = dict.fromkeys(line for log in logs if log.is_file() for line in _lines(log, job))
    return sorted(found, key=lambda line: line.at)


def _lines(log: Path, job: Job) -> list[Line]:
    data = yaml_lite.load(log)
    if isinstance(data, dict):
        job.notes.problem("event-log-already-converted", str(log))
        return []
    split = (str(line).partition(" ") for line in data or [])
    return [Line(at, uncarried(text)) for head, _, text in split if (at := times.parse(head))]


def uncarried(text: str) -> str:
    """Return a line's text without the mark of the rotation that carried it."""
    carried = CARRIED.fullmatch(text)
    return carried["text"] if carried else text


def number(text: str) -> int | float:
    """Return a number, whole when it has no fraction."""
    value = float(text)
    return int(value) if value.is_integer() else value
