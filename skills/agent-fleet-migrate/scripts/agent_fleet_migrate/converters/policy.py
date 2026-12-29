"""The fleet monitor's policy, policy.yaml in a fleet's configuration folder."""

from __future__ import annotations

from pathlib import Path

from .. import documents, folders, names, roles, yaml_lite
from ..model import Job, Output, header

KIND = "policy"
# Settings that no longer exist, by section; the first section is the policy itself.
_REMOVED = {"": ("quartermaster_captain",), "prompting": ("backlog_review_seconds", "review_seconds"),
            "gates": ("running_review_max_agents",)}


def claims(path: Path) -> bool:
    """Return whether path is a policy in a fleet's folder."""
    return path.name == "policy.yaml" and path.parent.parent.name in names.FLEET_FOLDERS


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a policy."""
    return claims(path) and isinstance(data, dict)


def convert(job: Job) -> Output:
    """Return the policy with the header, the current role names, and no path into the old folder."""
    data = job.source.data
    roles.rename(data, job)
    roles.rename_each(data.get("captains"), job)
    for section in ("quartermaster", "admiral", "no_idle"):
        roles.rename(data.get(section), job)
    for grant in (data.get("budget") or {}).get("grants") or []:
        roles.rename(grant.get("granted_by"), job)
    for name, keys in _REMOVED.items():
        section = data.get(name) or {} if name else data
        for key in [key for key in keys if key in section]:
            job.notes.warn("setting-dropped", f"{key}: {section.pop(key)}")
    _registry_path(data.get("backends"), job)
    job.notes.change("header")
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)


def _registry_path(backends: object, job: Job) -> None:
    """Point backends.registry at the file's new place when it names an old folder (R-FLEET-161)."""
    if not isinstance(backends, dict) or "registry" not in backends:
        return
    old = Path(backends["registry"])
    named = old.expanduser()
    folder = next((parent for parent in named.parents if parent.parent.name == folders.OLD_ROOT), None)
    if folder:
        backends["registry"] = str(folders.new_folder(folder) / named.relative_to(folder))
        job.notes.change("old-path", str(old))
