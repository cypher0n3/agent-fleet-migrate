"""The budget lines of an old event log as events: meter readings, watch alerts, budget records, and meter commands."""

from __future__ import annotations

import re

from . import names, times
from .budget_state import METER, Reading, error_code
from .model import Job
from .old_log import number

_RECORD = re.compile(r"(?:GRANT-ADD (?P<grant>\S+) (?P<grant_pool>\S+) (?P<amount>\S+) (?P<until>\S+)"
                     r"|BUDGET-ADD (?P<added>\S+) (?P<type>\S+) (?P<pool>\S+) (?P<value>\S+)"
                     r"|(?:GRANT-REMOVE|BUDGET-END) (?P<ended>\S+)) by (?P<name>\S+)")
_COMMAND = re.compile(r"METER-COMMAND (?P<pool>\S+) by (?P<name>\S+) (?P<change>.+)")
_ALERT = re.compile(r"(?P<kind>[A-Z-]+) (?P<pool>\S+) (?P<rest>.*?) ?prompted=(?P<prompted>\S+) relays=(?P<relays>\S+)")
_FIELD = re.compile(r"(?P<key>\w+)=(?P<value>\{[^}]*\}|\S+)")
_SPAN = re.compile(r"'(\w+)': ([\d.-]+)")
_LIMITS = ("used", "day_target", "cap")
# The fields of each alert's line, in order; a first one in the _BARE table was written without its name.
_ALERTS = {
    "STOP": _LIMITS, "BREACH": _LIMITS, "CARRIED": _LIMITS,
    "FLOOR": (*_LIMITS, "target", "projected", "window_projected"),
    "JUMP": ("from", "to", "minutes"), "SPILL": ("used", "spills_to"),
    "AMOUNT": ("percent", "spent", "budget"), "AMOUNT-WARN": ("warn", "spent"), "AMOUNT-STOP": ("spent", "cap"),
    "EARLY-RESET": ("used_before", "at", "resets"), "RESET-USABLE": ("used", "available", "resets"),
    "RESET-EXPIRING": ("available", "expires"), "WINDOW-DRIFT": ("drift", "start", "resets"), "METER-UP": (),
}
_BARE = {"AMOUNT": "percent", "WINDOW-DRIFT": "drift"}
_TIMES = frozenset({"at", "start", "resets", "expires"})
_NOTHING = frozenset({"none", "unknown"})
# Old drift states and their new names; a length that differs from the expected one is a mismatch.
DRIFTS = {"moved": "moved", "length": "mismatch"}


def read(text: str, job: Job) -> dict[str, object] | None:
    """Return a budget line's event, or None when the line has no known form."""
    return _meter(text, job) or _alert(text, job) or _record(text, job) or _command(text, job)


def _meter(text: str, job: Job) -> dict[str, object] | None:
    """Read one meter reading, whose event is its audit copy."""
    match = METER.fullmatch(text)
    if match is None:
        return None
    reading = Reading.read(match)
    data = {"pool": match["pool"], "read_at": times.written(reading.at, job),
            "result": "unreadable" if reading.error else "ok",
            **({"error": error_code(reading.error)} if reading.error else reading.values(job)),
            **({"dry_run": True} if reading.dry_run else {})}
    return {"event": "meter", "subject": match["pool"], "data": data,
            **({"detail": reading.error} if reading.error else {})}


def _alert(text: str, job: Job) -> dict[str, object] | None:
    """Read the first line of a watch alert, which names who was prompted and who relays."""
    match = _ALERT.fullmatch(text)
    if match is None:
        return None
    kind, detail = match["kind"], {}
    if kind == "METER-DOWN":
        data, detail = {"reason": error_code(match["rest"])}, {"detail": match["rest"]}
    else:
        found = _fields(kind, match["rest"])
        if found is None:
            return None
        data = {"read_at" if key == "at" else key: _value(key, value, job) for key, value in found.items()}
    prompted = [] if match["prompted"] == "nobody" else match["prompted"].split(",")
    relays = None if match["relays"] == "unconfigured" else names.address(match["relays"], job, "event")
    return {"event": names.snake(kind), "subject": match["pool"], "data": {
        "pool": match["pool"], **data, "prompted": [names.address(name, job, "event") for name in prompted],
        "relays": relays}, **detail}


def _fields(kind: str, text: str) -> dict[str, str] | None:
    """Return an alert's fields, or None when they are not the ones that its kind has."""
    named = f"{_BARE[kind]}={text}" if kind in _BARE else text
    found = {field["key"]: field["value"] for field in _FIELD.finditer(named)}
    whole = " ".join(f"{key}={value}" for key, value in found.items()) == named
    return found if whole and tuple(found) == _ALERTS.get(kind) else None


def _value(key: str, text: str, job: Job) -> object:
    """Return an alert's value in its own type; a projection is a range."""
    if text in _NOTHING:
        return None
    if key in _TIMES:
        return times.convert(text, job, "event")
    if key == "drift":
        return DRIFTS.get(text, text)
    if text.startswith("{"):
        return {name: number(value) for name, value in _SPAN.findall(text)}
    return text if key == "spills_to" else number(text)


def _record(text: str, job: Job) -> dict[str, object] | None:
    """Read a line that added or ended a budget record; a grant is one, and its line had its own words."""
    match = _RECORD.fullmatch(text)
    if match is None:
        return None
    name = names.address(match["name"], job, "event")
    if match["ended"]:
        ended = {"id": names.budget_id(match["ended"], job), "name": name}
        return {"event": "budget_end", "actor": name, "data": ended}
    pool, value = match["pool"] or match["grant_pool"], match["value"] or match["amount"]
    until = {"detail": f"until {times.convert(match['until'], job, 'event')}"} if match["until"] else {}
    return {"event": "budget_add", "subject": pool, "actor": name, "data": {
        "id": names.budget_id(match["added"] or match["grant"], job), "type": names.snake(match["type"] or "grant"),
        "pool": pool, "value": None if value == "none" else number(value), "name": name}, **until}


def _command(text: str, job: Job) -> dict[str, object] | None:
    """Read a change of a pool's meter command, whose old and new commands were free text."""
    match = _COMMAND.fullmatch(text)
    if match is None:
        return None
    name = names.address(match["name"], job, "event")
    return {"event": "meter_command", "subject": match["pool"], "actor": name,
            "data": {"pool": match["pool"], "name": name}, "detail": match["change"]}
