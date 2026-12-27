"""The budget record store, budget-records.yaml in the quartermaster's state folder."""

from __future__ import annotations

from pathlib import Path

from .. import documents, names, times, yaml_lite
from ..model import Job, Output, header

KIND = "budget-records"


def claims(path: Path) -> bool:
    """Return whether path is the record store."""
    return path.name == "budget-records.yaml"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a record store."""
    return claims(path) and isinstance(data, dict) and isinstance(data.get("records"), list)


def convert(job: Job) -> Output:
    """Return the new store; each id follows its record's new type and time form."""
    data = job.source.data
    for record in data["records"]:
        where = f"record {record['id']}"
        for key in ("id", "supersedes"):
            if key in record:
                record[key] = names.budget_id(record[key], job)
        documents.renamed(record, "kind", "type", job)
        record["type"] = names.snake(record["type"])
        for key in ("set_at", "until"):
            times.convert_field(record, key, job, where)
        if times.parse(record.get("due")):  # it may also be hours from the window's start
            times.convert_field(record, "due", job, where)
        setter = record["set_by"]
        record["set_by"] = {"address": names.address(setter["name"], job, where), "role": setter["role"],
                            "pane": names.pane(setter["pane"])}
    job.notes.change("budget-records")
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)
