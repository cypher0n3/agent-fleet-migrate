"""The host's backend registry, backends.yaml."""

from __future__ import annotations

from pathlib import Path

from .. import documents, evidence, names, times, yaml_lite
from ..model import Job, Output, header

KIND = "backend-registry"
# What each status needs beside it.
_NEEDS = {"available": (), "reserved": ("reserved_for",), "away": ("away_until",),
          "suspect": ("suspect_since", "last_check_at", "consecutive_failures")}


def claims(path: Path) -> bool:
    """Return whether path has the registry's usual name."""
    return path.name == "backends.yaml"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a registry."""
    return claims(path) and isinstance(data, dict) and isinstance(data.get("backends"), list)


def convert(job: Job) -> Output:
    """Return the new registry, with who set each status and when (R-STATE-068)."""
    data = job.source.data
    for backend in data["backends"]:
        documents.renamed(backend, "kinds", "tuis", job)
        if isinstance(backend.get("load"), dict):
            documents.renamed(backend["load"], "kind", "type", job)
        where, status = f"backend {backend['name']}", backend["status"]
        if status not in _NEEDS:
            job.notes.problem("unknown-status", f"{where}: {status}")
            continue
        about = job.settings.evidence.about(str(backend["name"]))
        for name in _NEEDS[status]:
            if name not in backend:
                backend[name] = job.value(where, name)
        if "set_by" not in backend:
            backend["set_by"] = names.missing(job, where, "set_by", evidence.who(about))
        if "set_at" not in backend:
            backend["set_at"] = times.missing(job, where, "set_at", evidence.when(about))
    job.notes.change("header")
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)
