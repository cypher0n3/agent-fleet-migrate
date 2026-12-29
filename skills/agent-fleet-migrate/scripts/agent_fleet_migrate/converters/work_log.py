"""Work log day files: <root>/<YYYY-MM>-<zone code>/<YYYY-MM-DD>.yaml."""

from __future__ import annotations

import re
from datetime import tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

from .. import documents, evidence, names, refs, times, yaml_lite
from ..model import Job, Output, header
from . import work_log_root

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
    job.zone = _zone(meta, job)
    for key in ("id", "timezone"):  # the file name and the folder's zone code give both (R-FMT-023)
        if key in meta:
            del meta[key]
            job.notes.change("field-removed", f"meta.{key}")
    times.convert_field(meta, "created", job, "meta")
    if "created" not in meta:
        first = [entry["created"] for entry in data["entries"] if "created" in entry][:1]
        meta["created"] = times.missing(job, "meta", "created", [
            *evidence.given(first and first[0], "first entry"), *times.file_time(job)])
    documents.refill(meta, {"created": meta["created"], "updated": times.now(job), **meta})
    for entry in data["entries"]:
        _entry(entry, job)
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)


def _zone(meta: dict, job: Job) -> tzinfo | None:
    """Return the zone that the file was written in, whose offsets its times carry (R-FMT-015)."""
    root = job.source.path.parent.parent / work_log_root.FILE
    name = meta.get("timezone") or (yaml_lite.load(root).get("timezone") if root.is_file() else None) \
        or job.value("meta", "timezone", checked=(str(root),))
    return ZoneInfo(name) if name else job.zone


def _entry(entry: dict, job: Job) -> None:
    where = f"entry {entry.get('id')}"
    for key in ("created", "recorded_at"):
        times.convert_field(entry, key, job, where)
    documents.renamed(entry, "kind", "type", job)
    names.convert_field(entry, "agent", job, where)
    refs.convert_field(entry, "refs", job)
    for number, item in enumerate(entry.get("appends", [])):
        times.convert_field(item, "at", job, f"{where} append")
        documents.renamed(item, "kind", "type", job)
        names.convert_field(item, "by", job, f"{where} append")
        if "by" not in item:
            item["by"] = names.missing(job, where, f"appends.{number}.by", evidence.given(entry.get("agent"), "agent"))
