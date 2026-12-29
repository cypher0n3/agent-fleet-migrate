"""Old agent names to name@fleet addresses and identity records (R-FMT-018, R-FMT-032, R-FMT-033)."""

from __future__ import annotations

import re

from . import times
from .model import Job

_NAME = r"[A-Za-z0-9][A-Za-z0-9_.-]*"
_BARE = re.compile(_NAME)
_ADDRESS = re.compile(f"{_NAME}@{_NAME}")
_PANE = re.compile(r"pane:(?P<marked>.+)|(?P<bare>w\w+:p\w+)")
LAUNCH = re.compile(r"agents (?P<action>launch|relaunch|stop) (?P<agent>\S+) pane=(?P<pane>\S+)"
                    r"(?: session=(?P<session>.*?))?(?: (?P<outcome>pending|failed))?")
_NO_PANE = "outside herdr"
_BUDGET_ID = re.compile(r"(?P<pool>.+?)-(?P<type>target|day-target|cap|ceiling|grant|hold|cost-hint|warn)-(?=\d{8}T)")
MONITOR = "fleet-monitor"
# Folders that hold one folder per fleet: the monitor's state, and its configuration.
FLEET_FOLDERS = ("fleet-monitor", "fleets")


def is_address(text: str) -> bool:
    """Return whether text is already name@fleet."""
    return _ADDRESS.fullmatch(text) is not None


def fleet_of(job: Job) -> str | None:
    """Return the caller's fleet, else the one a per-fleet folder's path names."""
    folder = job.source.path.parent
    return job.settings.fleet or (folder.name if folder.parent.name in FLEET_FOLDERS else None)


def lookup(text: str, job: Job) -> str | None:
    """Return text as an address, or None when it is not an agent name; a missing fleet is a problem."""
    text = job.settings.names.get(text, text)
    if is_address(text):
        return text
    if _BARE.fullmatch(text) is None:
        return None
    fleet = fleet_of(job)
    if fleet is None:
        job.notes.problem("fleet-needed")
        return None
    return f"{text}@{fleet}"


def address(text: object, job: Job, where: str) -> str:
    """Return text as an address; a name that cannot be one is a problem and is returned unchanged."""
    found = lookup(str(text), job)
    if found is None:
        job.notes.problem("unresolved-name", f"{where}: {text}")
        return str(text)
    if found != text:
        job.notes.change("address-form")
    return found


def identity(text: object, job: Job, where: str, known_type: str | None = None) -> dict[str, str]:
    """Return text as an identity record; a type that nothing gives is a gap (R-FMT-032, R-FMT-034)."""
    found = address(text, job, where)
    name, _, fleet = found.partition("@")
    kind = known_type or ("human" if name.casefold() == "operator" else job.settings.fill.agent_type(found)
                          or job.settings.evidence.role_type(found))
    if kind is None:
        job.notes.agents.add(found)
        return {"name": name, "fleet": fleet}
    if kind not in job.settings.known_types | {"human", "lane"}:
        job.notes.problem("unknown-agent-type", f"{found}: {kind}")
    return {"name": name, "fleet": fleet, "type": kind}


def person(name: str, job: Job) -> dict[str, str]:
    """Return a person as an identity record; their name need not fit an address."""
    fleet = fleet_of(job)
    if fleet is None:
        job.notes.problem("fleet-needed")
    return {"name": name, "fleet": fleet or "", "type": "human"}


def missing(job: Job, record: str, name: str, candidates: list[dict]) -> str:
    """Return the fill file's agent for a field that the old file lacks; empty while it is a gap."""
    value = job.value(record, name, candidates)
    return address(value, job, f"{record}.{name}") if value else ""


def actor(job: Job, record: str, name: str, candidates: list[dict]) -> dict[str, str]:
    """Return the fill file's agent as an identity record; empty while it is a gap."""
    value = job.value(record, name, candidates)
    return identity(value, job, f"{record}.{name}") if value else {}


def watched_pane(text: str) -> str | None:
    """Return the pane id of a watched seat with no name, which old files wrote as pane:ID; None for a name."""
    match = _PANE.fullmatch(text)
    return match and (match["marked"] or match["bare"])


def pane(text: str | None) -> str | None:
    """Return a recorder's pane, which is null when it was outside herdr."""
    return None if text == _NO_PANE else text


def budget_id(text: str, job: Job) -> str:
    """Return a budget record's id with its new type name and time form, the same wherever the id is."""
    match = _BUDGET_ID.match(text)
    if match is None:
        return text
    return f"{match['pool']}-{snake(match['type'])}-{times.convert_id(text[match.end():], job)}"


def snake(code: str) -> str:
    """Return an old code in the new spelling, lowercase with underscores."""
    return code.lower().replace("-", "_").replace(" ", "_")


def convert_field(record: dict, key: str, job: Job, where: str) -> None:
    """Convert record[key] to an address in place when it is present."""
    if key in record:
        record[key] = address(record[key], job, f"{where}.{key}")
