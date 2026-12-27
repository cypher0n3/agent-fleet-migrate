"""The work log root file, work-log.yaml, which holds the root's time zone."""

from __future__ import annotations

from pathlib import Path
from zoneinfo import ZoneInfo

from .. import times, yaml_lite
from ..model import Job, Output, header

KIND = "work-log-root"
FILE = "work-log.yaml"


def claims(path: Path) -> bool:
    """Return whether path is a root file."""
    return path.name == FILE


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a root file."""
    return claims(path) and isinstance(data, dict) and "timezone" in data


def convert(job: Job) -> Output:
    """Return the new root file."""
    data = job.source.data
    job.zone = ZoneInfo(data["timezone"])
    created = times.convert(data["created"], job, "created") if "created" in data \
        else times.missing(job, "root", "created", times.file_time(job))
    meta = {"created": created, "updated": times.now(job)}
    return Output(yaml_lite.dumps({**header(KIND), "meta": meta, "timezone": data["timezone"]}), job.source.path)
