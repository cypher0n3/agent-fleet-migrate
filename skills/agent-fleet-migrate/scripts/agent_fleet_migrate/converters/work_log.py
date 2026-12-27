"""Work log day files: <root>/<YYYY-MM>-<zone code>/<YYYY-MM-DD>.yaml."""

from __future__ import annotations

import re
from pathlib import Path

from .. import documents, names, refs, times, yaml_lite
from ..model import Job, Output, header

KIND = "work-log-day"
_FOLDER = re.compile(r"\d{4}-\d{2}-[a-z0-9]+")
_FILE = re.compile(r"\d{4}-\d{2}-\d{2}\.yaml")


def claims(path: Path) -> bool:
    """Return whether path is where a day file lives."""
    return _FILE.fullmatch(path.name) is not None and _FOLDER.fullmatch(path.parent.name) is not None


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a day file."""
    return claims(path) and isinstance(data, dict) and isinstance(data.get("entries"), list) \
        and isinstance(data.get("meta"), dict)


def convert(job: Job) -> Output:
    """Return the new day file."""
    data = job.source.data
    meta = data["meta"]
    for key in ("id", "timezone"):  # the file name and the folder's zone code give both (R-FMT-023)
        if key in meta:
            del meta[key]
            job.notes.change("field-removed", f"meta.{key}")
    times.convert_field(meta, "created", job, "meta")
    documents.refill(meta, {"created": meta.get("created", times.modified(job)), "updated": times.now(job), **meta})
    for entry in data["entries"]:
        _entry(entry, job)
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)


def _entry(entry: dict, job: Job) -> None:
    where = f"entry {entry.get('id')}"
    for key in ("created", "recorded_at"):
        times.convert_field(entry, key, job, where)
    names.convert_field(entry, "agent", job, where)
    refs.convert_field(entry, "refs", job)
    for item in entry.get("appends", []):
        times.convert_field(item, "at", job, f"{where} append")
        names.convert_field(item, "by", job, f"{where} append")
