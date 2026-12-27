"""The host's backend registry, backends.yaml, which only gains the header."""

from __future__ import annotations

from pathlib import Path

from .. import documents, yaml_lite
from ..model import Job, Output, header

KIND = "backend-registry"
_STATUSES = frozenset({"available", "reserved", "away", "suspect"})


def claims(path: Path) -> bool:
    """Return whether path has the registry's usual name."""
    return path.name == "backends.yaml"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a registry."""
    return claims(path) and isinstance(data, dict) and isinstance(data.get("backends"), list)


def convert(job: Job) -> Output:
    """Return the new registry; a status that now needs a field the old file lacks is left for a person."""
    data = job.source.data
    for backend in data["backends"]:
        where, status = f"backend {backend['name']}", backend["status"]
        if status not in _STATUSES:
            job.notes.problem("unknown-status", f"{where}: {status}")
        needed = {"reserved": "reserved_for", "away": "away_until"}.get(status)
        if needed and needed not in backend:
            job.notes.warn("field-needed", f"{where}: {needed}")
    job.notes.change("header")
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)
