"""The fleet monitor's state file, state.yaml in a fleet's state folder.

Most of the old file is counters and flags that the monitor works out again. Kept are the heartbeat, each seat's
identity and session, its watch misses, and each grant's status, which the event log used to hold (P-14).
"""

from __future__ import annotations

import re
from pathlib import Path

from .. import names, times, yaml_lite
from ..model import Job, Output, header
from .event_log import CARRIED

KIND = "monitor-state"
_ANCHOR = ("server_instance", "pane_id", "terminal_id", "kind", "cwd", "session")
_DROPPED = ("unresolved_wakes", "pending_wake", "outcome_checks", "missing_captains", "captain_missing", "episodes")
_GRANTED = re.compile(r"GRANT-ADD (?P<id>\S+) \S+ \S+ (?P<until>\S+)(?: .*)?")
_STARTED = re.compile(r"GRANT-START \S+ (?P<id>\S+) .*")
_REVOKED = re.compile(r"GRANT-REMOVE (?P<id>\S+)(?: .*)?")


def claims(path: Path) -> bool:
    """Return whether path is a fleet's monitor state."""
    return path.name == "state.yaml" and path.parent.parent.name == "fleet-monitor"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a monitor state."""
    return claims(path) and isinstance(data, dict)


def convert(job: Job) -> Output:
    """Return a stopped monitor's state in the new form."""
    data = job.source.data
    now = times.now(job)
    heartbeat = {new: times.convert_epoch(data[old], job, old) if old in data
                 else times.missing(job, "monitor", f"heartbeat.{new}", times.file_time(job))
                 for old, new in (("heartbeat", "at"), ("next_tick_due", "next_tick_due"))}
    stopped = times.missing(job, "monitor", "daemon.since", [{"value": heartbeat["at"], "source": "last heartbeat"}])
    for key in _DROPPED:
        if data.get(key):
            job.notes.warn("state-dropped", key)
    state = {**header(KIND), "meta": {"created": now, "updated": now}, "heartbeat": heartbeat,
             "daemon": {"state": "stopped", "backoff_seconds": 0, "since": stopped}, "seats": _seats(data, job),
             "captains": {}, "checks": {}, "wakes": {},
             "episodes": {"hung_pane": {}, "missing_captain": {}}, "degraded": {}, "notifications": {},
             "grants": _grants(job)}
    job.notes.change("monitor-state")
    return Output(yaml_lite.dumps(state), job.source.path)


def _seats(data: dict, job: Job) -> dict[str, dict]:
    """Return one record per named seat from the old anchors, watched agents, and miss counts.

    A seat with no name has no key in the new file, and the monitor finds it again from the hang watch list.
    """
    seats: dict[str, dict] = {}

    def seat(name: str) -> dict:
        if names.watched_pane(name):
            job.notes.warn("unnamed-seat-dropped", name)
            return {}
        return seats.setdefault(names.address(name, job, "seat"), {"state": "unknown", "unknown_cause": "unclassified"})

    for name, anchor in (data.get("seat_anchor") or {}).items():
        session = anchor.get("session")
        seat(name).update({
            "pane": anchor["pane_id"], "kind": anchor["kind"],
            "anchor": {key: anchor[key] for key in _ANCHOR if key in anchor},
            "session": {"state": "known", "id": session} if session else {"state": "unknown", "id": None}})
    for captain in (data.get("captains") or {}).values():
        for name, agent in (captain.get("agents") or {}).items():
            seat(name).update({"pane": agent["pane"], "kind": agent["kind"], "output_hash": agent["hash"],
                               "since": times.convert_epoch(agent["since"], job, f"seat {name}"),
                               "watch": {"state": "watched", "misses": 0}})
        for name, misses in (captain.get("misses") or {}).items():
            seat(name)["watch"] = {"state": "missing", "misses": misses}
    return seats


def _grants(job: Job) -> dict[str, dict[str, str]]:
    """Return each grant's status from the old event log and its backups, oldest first."""
    folder, grants, until = job.source.path.parent, {}, {}
    logs = [*sorted(folder.glob("event_log.yaml.bak-*-rotate")), folder / "event_log.yaml"]
    for line in (line for log in logs if log.is_file() for line in _lines(log, job)):
        for pattern, status in ((_GRANTED, "granted"), (_STARTED, "started"), (_REVOKED, "revoked")):
            match = pattern.fullmatch(line)
            if match is None or (status == "granted" and match["id"] in grants):
                continue
            grants[match["id"]] = status
            if status == "granted":
                until[match["id"]] = times.parse(match["until"])
    for grant, end in until.items():
        if end and end <= job.settings.now and grants[grant] != "revoked":
            grants[grant] = "expired"
    return {names.budget_id(grant, job): {"status": status} for grant, status in grants.items()}


def _lines(log: Path, job: Job) -> list[str]:
    """Return an old event log's texts without their times."""
    data = yaml_lite.load(log)
    if isinstance(data, dict):
        job.notes.problem("event-log-already-converted", str(log))
        return []
    texts = [str(line).partition(" ")[2] for line in data or []]
    return [carried["text"] if (carried := CARRIED.fullmatch(text)) else text for text in texts]
