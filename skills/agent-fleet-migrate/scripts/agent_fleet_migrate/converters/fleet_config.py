"""The fleet configuration, and the removed agent-kinds.yaml whose kinds now belong in it (R-FLEET-071)."""

from __future__ import annotations

from pathlib import Path

from .. import documents, roles, yaml_lite
from ..model import Job, Output, header

KIND = "config"
KINDS_FILE = "agent-kinds.yaml"
_NAMES = ("fleet-config.yaml", "fleets.yaml")


def claims(path: Path) -> bool:
    """Return whether path has the configuration's name, or is a removed kinds file with no configuration near it."""
    if path.name == KINDS_FILE:
        return not any((folder / name).is_file() for folder in (path.parent, path.parent / "agents") for name in _NAMES)
    return path.name in _NAMES


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a configuration or a kinds file."""
    return claims(path) and isinstance(data, dict)


def convert(job: Job) -> Output:
    """Return the configuration with the header, the current names, and the kinds of a removed kinds file."""
    data, path = job.source.data, job.source.path
    if path.name == KINDS_FILE:
        job.notes.problem("kinds-without-configuration")
        return Output("", path)
    documents.renamed(data, "kinds", "tuis", job)
    absorbed = {file: file.read_bytes() for file in _kinds_files(path)}
    for file, content in absorbed.items():
        _merge(data, yaml_lite.loads(content.decode("utf-8-sig"))["agent_kinds"], job, file)
    for fleet in [data, *(data.get("fleets") or {}).values()]:
        roles.rename_each(fleet.get("agents"), job)
        for entry in (fleet.get("agents") or {}).values():
            if isinstance(entry, dict):
                documents.renamed(entry, "kind", "tui", job)
        meta = fleet.get("meta")
        if isinstance(meta, dict) and str(meta.get("pin_owner")).casefold() == "lead":
            meta["pin_owner"] = "captain"
            job.notes.change("role-name", "lead to captain")
    job.notes.change("header")
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), path, absorbed)


def _kinds_files(path: Path) -> list[Path]:
    """Return the removed kinds files beside a configuration, and one folder up when it is in the agents folder."""
    places = [path.parent, *([path.parent.parent] if path.parent.name == "agents" else [])]
    return [place / KINDS_FILE for place in places if (place / KINDS_FILE).is_file()]


def _merge(data: dict, kinds: dict, job: Job, file: Path) -> None:
    """Add kinds to the configuration's tuis; one that says something else there is a problem."""
    known = data.setdefault("tuis", {})
    for name, kind in kinds.items():
        if known.setdefault(name, kind) != kind:
            job.notes.problem("kind-differs", f"{name} in {file}")
    job.notes.change("kinds-merged", str(file))
