"""The fleet monitor's state file, state.yaml in a fleet's state folder.

Most of the old file is counters and flags that the monitor works out again. Kept are the heartbeat, each seat's
identity and session, and its watch misses. The readings, the notional gate's records, the note counters, the send
exceptions, and the grants come from the event log, which the old tools read back (R-STATE-026).
"""

from __future__ import annotations

from pathlib import Path

from .. import budget_state, documents, evidence, names, note_state, old_log, times, yaml_lite
from ..model import Job, Output, header

KIND = "monitor-state"
_ANCHOR = ("server_instance", "pane_id", "terminal_id", "tui", "cwd", "session")
_DROPPED = ("unresolved_wakes", "pending_wake", "outcome_checks", "missing_captains", "captain_missing", "episodes")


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
    folder = job.source.path.parent
    lines = old_log.read(folder, job)
    pools = budget_state.Pools.read(lines, [folder], job)
    state = {**header(KIND), "meta": {"created": now, "updated": now}, "heartbeat": heartbeat,
             "daemon": {"state": "stopped", "backoff_seconds": 0, "since": stopped}, "seats": _seats(data, lines, job),
             "captains": {}, "checks": {}, "wakes": {},
             "episodes": {"hung_pane": {}, "missing_captain": {}}, "degraded": {},
             "notifications": note_state.notifications(lines, job), "readings": pools.state(job),
             "notional": budget_state.notional(lines, folder, pools, job), "notes": note_state.notes(lines, job),
             "send_exceptions": note_state.send_exceptions(lines, job),
             "grants": budget_state.grants(lines, folder, job)}
    job.notes.change("monitor-state")
    return Output(yaml_lite.dumps(state), job.source.path)


def _seats(data: dict, lines: list[old_log.Line], job: Job) -> dict[str, dict]:
    """Return one record per seat from the old anchors, watched agents, and miss counts."""
    seats: dict[str, dict] = {}
    given: dict[str, str] = {}  # the name of each seat that had none
    holders: dict[str, str] = {}  # the old name or pane that each address stands for

    def seat(name: str) -> dict:
        pane = names.watched_pane(name)
        if pane and pane not in given:
            given[pane] = names.missing(job, f"seat {name}", "name", _named(pane, data, lines, job))
        address = given[pane] if pane else names.address(name, job, "seat")
        if address and holders.setdefault(address, pane or name.partition("@")[0]) != (pane or name.partition("@")[0]):
            job.notes.problem("seat-name-taken", f"{address}: {holders[address]}, {pane or name}")
        return seats.setdefault(address, {"state": "unknown", "unknown_cause": "unclassified"})

    for name, anchor in (data.get("seat_anchor") or {}).items():
        documents.renamed(anchor, "kind", "tui", job)
        session = anchor.get("session")
        seat(name).update({
            "pane": anchor["pane_id"], "tui": anchor["tui"],
            "anchor": {key: anchor[key] for key in _ANCHOR if key in anchor},
            "session": {"state": "known", "id": session} if session else {"state": "unknown", "id": None}})
    for captain in (data.get("captains") or {}).values():
        for name, agent in (captain.get("agents") or {}).items():
            seat(name).update({"pane": agent["pane"], "tui": agent["kind"], "output_hash": agent["hash"],
                               "since": times.convert_epoch(agent["since"], job, f"seat {name}"),
                               "watch": {"state": "watched", "misses": 0}})
        for name, misses in (captain.get("misses") or {}).items():
            seat(name)["watch"] = {"state": "missing", "misses": misses}
    return seats


def _named(pane: str, data: dict, lines: list[old_log.Line], job: Job) -> list[dict[str, object]]:
    """Return who may sit in a pane: who was launched there, who wrote about it, then each agent with no seat."""
    launched = [{"value": match["agent"], "source": "event log"} for line in reversed(lines)
                if (match := names.LAUNCH.fullmatch(line.text)) and match["pane"] == pane]
    known = job.settings.evidence
    seated = {names.lookup(name, job) for name in data.get("seat_anchor") or {}}
    rest = [*known.watched, *({"value": agent, "source": "agents map"} for agent in known.agents)]
    return [*launched[:1], *evidence.who(known.about(pane)),
            *(item for item in rest if names.lookup(str(item["value"]), job) not in seated)]
