"""Where a fleet's policy and task files are, for the state that depends on them.

A policy is one of the scanned files, else the one in the host's configuration folder. The task files are where the
policies say. Nothing is taken from a file that cannot be found or read: what depends on it is a gap.
"""

from __future__ import annotations

from pathlib import Path

from . import yaml_lite
from .evidence import STARTED, merge_seats, notional_seats
from .folders import OLD_ROOT
from .model import Job

CHECKED = ("policy files", "task files")
_ROOTS = (("agent-fleet", "fleets"), (OLD_ROOT,))  # the new and the old one, in the configuration folder
_TASKS = "agents/_data/todos.yaml"  # of a policy that names no other
_UNREADABLE = (OSError, ValueError, TypeError, AttributeError, KeyError, yaml_lite.YamlLiteError)


def policies(job: Job) -> dict[str, dict]:
    """Return the policy of every fleet that has one, by the fleet's name."""
    return {fleet: data for fleet, (_, data) in policy_files(job).items()}


def policy_files(job: Job) -> dict[str, tuple[Path, dict]]:
    """Return the path and the content of every fleet's policy, by the fleet's name."""
    found: dict[str, tuple[Path, dict]] = {}
    for folder in policy_folders(job):
        for path in sorted(folder.glob("*/policy.yaml")):
            data = _load(path)
            if path.parent.name not in found and data is not None:
                found[path.parent.name] = (path, data)
    return {**found, **job.settings.evidence.policies}


def policy_folders(job: Job) -> list[Path]:
    """Return the host's folders that hold a folder for each fleet's policy, the new one first."""
    home = job.settings.config_home
    return [home.joinpath(*root) for root in _ROOTS] if home else []


def _load(path: Path) -> dict | None:
    """Return a file's mapping, or None when it is missing or unreadable."""
    try:
        data = yaml_lite.load(path)
    except _UNREADABLE:
        return None
    return data if isinstance(data, dict) else None


class WindowHours:
    """The length of each budget pool's window, from the policies of some fleets."""

    def __init__(self, fleets: list[str], job: Job) -> None:
        known = policies(job)
        self.job = job
        self.complete = all(fleet in known for fleet in fleets)
        self.hours = {pool["name"]: pool.get("window_hours") for fleet in fleets if fleet in known
                      for pool in (known[fleet].get("budget") or {}).get("pools") or []}

    def of(self, pool: str) -> float | None:
        """Return a pool's window length, or None when its policy sets none; without the policy it is a gap."""
        if pool in self.hours or self.complete:
            return self.hours.get(pool)
        given = self.job.value(f"pool {pool}", "window_hours", checked=CHECKED)
        return float(given) if given and given != "none" else None


class Seats:
    """The seats with started notional work, from the task files of every fleet: they share the budget pools."""

    def __init__(self, fleet: str, job: Job) -> None:
        known = policies(job)
        self.job, self.seats = job, dict(job.settings.evidence.notional_seats)
        files = [_load(path) for policy in known.values() for path in _task_files(policy)]
        self.complete = fleet in known and bool(files) and None not in files
        for data in files:
            merge_seats(self.seats, notional_seats(data or {}))

    def runs(self, seat: str) -> bool | None:
        """Return whether a seat's notional work runs or is paused, or None when it has none.

        Without every task file, the status of an unlisted seat's task is a gap.
        """
        if seat in self.seats or self.complete:
            return self.seats.get(seat)
        given = self.job.value(f"notional seat {seat}", "task_status", [
            {"value": value, "source": "status of its notional task"} for value in (*STARTED, "done")], CHECKED)
        if given not in (None, "done", *STARTED):
            self.job.notes.problem("unknown-status", f"notional seat {seat}: {given}")
        return STARTED.get(str(given))


def _task_files(policy: dict) -> list[Path]:
    """Return the task file of each captain's work area, or of the admiral's when the fleet has no captain."""
    owners = policy.get("captains") or policy.get("leads") or [policy.get("admiral") or {}]
    tasks = (policy.get("work") or {}).get("todos") or _TASKS
    return [Path(area) / tasks for owner in owners if (area := owner.get("work_area"))]
