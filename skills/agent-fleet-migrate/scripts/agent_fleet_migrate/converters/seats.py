"""The host-wide seat lists: the backend each live agent runs on, and the temporary agents."""

from __future__ import annotations

from collections.abc import Callable
from pathlib import Path

from .. import documents, times, yaml_lite
from ..model import Job, Output, header

BACKEND_SEATS, TEMP_AGENTS = "backend-seats", "temp-agents"


def claims(kind: str) -> Callable[[Path], bool]:
    """Return the check of whether a path is one kind's list."""
    return lambda path: path.name == f"{kind}.yaml"


def matches(kind: str) -> Callable[[Path, object], bool]:
    """Return the check of whether data at a path is one kind's old list."""
    return lambda path, data: claims(kind)(path) and isinstance(data, dict) and isinstance(data.get("seats"), list)


def convert(kind: str) -> Callable[[Job], Output]:
    """Return the conversion of one kind's list."""
    def converted(job: Job) -> Output:
        data = job.source.data
        for seat in data["seats"]:
            times.convert_field(seat, "started_at", job, f"seat {seat['agent']}")
        if kind == TEMP_AGENTS:
            documents.renamed(data, "seats", "agents", job)
        job.notes.change("header")
        return Output(yaml_lite.dumps(documents.with_first(data, header(kind))), job.source.path)
    return converted
