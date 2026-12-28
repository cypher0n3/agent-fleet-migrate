"""The fleet configuration, and the removed agent-kinds.yaml whose kinds now belong in it (R-FLEET-071)."""

from __future__ import annotations

from pathlib import Path

from .. import documents, places, roles, yaml_lite
from ..model import Job, Output, header

KIND = "config"
KINDS_FILE = "agent-kinds.yaml"
# The roles that a fleet's policy gives, and the old and new keys that name their seats.
_SEATS = (("captain", "captains"), ("captain", "leads"), ("admiral", "admiral"),
          ("quartermaster", "quartermaster"), ("quartermaster", "coordinator"))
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
    for name, fleet in ((data.get("fleet"), data), *(data.get("fleets") or {}).items()):
        roles.rename_each(fleet.get("agents"), job)
        for entry in (fleet.get("agents") or {}).values():
            if isinstance(entry, dict):
                documents.renamed(entry, "kind", "tui", job)
        _roles(fleet.get("agents") or {}, name, job)
        meta = fleet.get("meta")
        if isinstance(meta, dict) and str(meta.get("pin_owner")).casefold() == "lead":
            meta["pin_owner"] = "captain"
            job.notes.change("role-name", "lead to captain")
    job.notes.change("header")
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), path, absorbed)


def _roles(agents: dict, fleet: str | None, job: Job) -> None:
    """Ask for the role of every agent in a map that names none, since the tools refuse such a map (Q-ROLES).

    An agent's name never says its role. In a map that names roles, an entry without one has none. A map with
    an entry that is not a mapping is left for the format check to refuse.
    """
    if any(entry is not None and (not isinstance(entry, dict) or entry.get("role")) for entry in agents.values()):
        return
    path, policy = places.policy_files(job).get(fleet or job.settings.fleet or "", (None, {}))
    checked = tuple(map(str, [path] if path else places.policy_folders(job)))
    for agent, entry in agents.items():
        seats = [(role, seat) for role, key in _SEATS for seat in _listed(policy.get(key))]
        role = job.value(f"agent {agent}@{fleet}" if fleet else f"agent {agent}", "role", [
            {"value": role, "source": str(path)} for role, seat in seats if seat.get("name") == agent], checked)
        if role:
            agents[agent] = documents.with_first(entry or {}, {"role": role})


def _listed(value: object) -> list[dict]:
    """Return the seats of a policy key, which holds one seat or a list of them."""
    return [seat for seat in (value if isinstance(value, list) else [value]) if isinstance(seat, dict)]


def _kinds_files(path: Path) -> list[Path]:
    """Return the removed kinds files beside a configuration, and one folder up when it is in the agents folder."""
    folders = [path.parent, *([path.parent.parent] if path.parent.name == "agents" else [])]
    return [place / KINDS_FILE for place in folders if (place / KINDS_FILE).is_file()]


def _merge(data: dict, kinds: dict, job: Job, file: Path) -> None:
    """Add kinds to the configuration's tuis; one that says something else there is a problem."""
    known = data.setdefault("tuis", {})
    for name, kind in kinds.items():
        if known.setdefault(name, kind) != kind:
            job.notes.problem("kind-differs", f"{name} in {file}")
    job.notes.change("kinds-merged", str(file))
