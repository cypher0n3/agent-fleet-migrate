"""Event logs and their rotated backups: a YAML list of "<time> <text>" lines."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .. import names, times, yaml_lite
from ..model import Job, header

KIND = "event-log"
_FILE = re.compile(r"event_log\.yaml(?:\.bak-.+-rotate)?")
_CARRIED = re.compile(r"(?P<text>.*) carried-from (?P<backup>\S+)", re.DOTALL)
_AGENTS = re.compile(r"agents (?P<action>launch|relaunch|stop) (?P<agent>\S+) pane=(?P<pane>\S+)"
                     r"(?: session=(?P<session>.*?))?(?: (?P<outcome>pending|failed))?")
_PAIR = re.compile(r"(?P<key>[a-z][a-z0-9_-]*)=(?P<value>\S+)")
_DEGRADED = re.compile(r"(?P<word>DEGRADED|RECOVERED) (?P<component>[^:;]+): (?P<condition>[^;]+)(?:; (?P<detail>.+))?")


@dataclass(frozen=True)
class Form:
    """An old event's leading words after its name, the new names of its key=value words, and whether it has others."""

    words: tuple[str, ...]
    keys: dict[str, str] | None = None
    prose: bool = True


_TOLD = {"prompted": "prompted", "relays": "relays"}
_ALERT = Form(("pool",), _TOLD, prose=False)
FORMS = {
    **dict.fromkeys(("STOP", "BREACH", "FLOOR", "JUMP", "CARRIED", "SPILL", "AMOUNT", "AMOUNT-WARN", "AMOUNT-STOP",
                     "EARLY-RESET", "RESET-USABLE", "RESET-EXPIRING"), _ALERT),
    "METER-DOWN": Form(("pool",), _TOLD),
    "METER-UP": Form(("pool",), _TOLD),
    "WINDOW-DRIFT": Form(("pool",), _TOLD),
    "ACK": Form(("agent",), {"wake": "wake_id"}),
    "OUTCOME": Form(("agent",), {"duty": "wake_id", "kind": "outcome"}),
    "MISS": Form(("count", "agent", "reason")),
    "CHECKED": Form(("agent", "reason")),
    "REVIEW-WAKE": Form(("agent", "reason", "wake_file")),
    "REVIEW-RETRY": Form(("agent", "wake_id")),
    "METER": Form(("pool", "read_at", "outcome")),
    "GRANT-START": Form(("pool", "grant", "read_at")),
    "GRANT-ADD": Form(("grant", "pool", "amount", "until")),
    "GRANT-REMOVE": Form(("grant",)),
    "NOTIONAL-START": Form(("pool",)),
    "BURN": Form(("pool", "model", "effort", "rate")),
    "BUDGET-ADD": Form(("record", "record_kind", "pool")),
    "BUDGET-END": Form(("record",)),
    "BUDGET-OVERRIDE": Form(("fleet", "agent", "pool")),
    "OVER-ALLOCATION": Form(("fleet", "agent")),
    "WINDOW-END": Form(("pool",)),
    "DAY-END": Form(("pool",)),
    "DELIVERY": Form(("pool", "delivery_kind", "recipient", "outcome")),
    "NOTIFY": Form(("key", "outcome")),
    "METER-COMMAND": Form(("pool",)),
    "BACKEND-ADD": Form(("backend",)),
    "BACKEND-SET": Form(("backend", "key")),
    "BACKEND-UNSET": Form(("backend", "key")),
    "BACKEND-REMOVE": Form(("backend",)),
    "BACKEND-LIMIT-MOVE": Form(("backend", "holders")),
    "BACKEND-LIMIT-SET": Form(("backend", "holder")),
    "BACKEND-LIMIT-REMOVE": Form(("backend", "holder")),
}
_NEW_NAMES = {"CHECKED": "check-passed", "MISS": "check-missed"}


def claims(path: Path) -> bool:
    """Return whether path is an event log or a rotated backup of one."""
    return _FILE.fullmatch(path.name) is not None


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is an event log; an empty log parses to None."""
    return claims(path) and (data is None or (isinstance(data, list) and all(isinstance(item, str) for item in data)))


def convert(job: Job) -> str:
    """Return the new event log, with one record per line and a note for each line in no known form."""
    events = []
    for line in job.source.data or []:
        events.append(_event(line, job, events[-1]["at"] if events else times.modified(job)))
    return yaml_lite.dumps({**header(KIND), "events": events})


def _event(line: str, job: Job, before: str) -> dict[str, object]:
    head, _, text = line.partition(" ")
    if times.parse(head) is None:
        job.notes.warn("event-time-unknown", line)
        return {"at": before, "event": "note", "detail": line, "migrated": True}
    event: dict[str, object] = {"at": times.convert(head, job, "event")}
    carried = _CARRIED.fullmatch(text)
    if carried:
        text = carried["text"]
    event.update(_agent_event(text, job) or _degraded(text) or _formed(text, job) or {"event": "note", "detail": text})
    if carried:
        event["carried_from"] = carried["backup"]
    job.notes.change("event-record", str(event["event"]))
    return event


def _agent_event(text: str, job: Job) -> dict[str, object] | None:
    """Read a launch, relaunch, or stop line."""
    match = _AGENTS.fullmatch(text)
    agent = names.lookup(match["agent"], job) if match else None
    if match is None or agent is None:
        return None
    rest = {key: match[key] for key in ("pane", "session", "outcome") if match[key]}
    return {"event": f"agent-{match['action']}", "agent": agent, **rest}


def _degraded(text: str) -> dict[str, object] | None:
    """Read the start or end of a degraded state."""
    match = _DEGRADED.fullmatch(text)
    if match is None:
        return None
    detail = {"detail": match["detail"]} if match["detail"] else {}
    return {"event": match["word"].lower(), "component": match["component"], "condition": match["condition"], **detail}


def _formed(text: str, job: Job) -> dict[str, object] | None:
    """Read a line whose first word is a known event name; None when its words do not fit the form."""
    name, *words = text.split() or [""]
    form = FORMS.get(name)
    if form is None or len(words) < len(form.words):
        return None
    event: dict[str, object] = {"event": _NEW_NAMES.get(name, name.lower())}
    for key, word in zip(form.words, words):
        event[key] = _value(key, word, job)
    rest = words[len(form.words):]
    if None in event.values() or not (form.prose or all(map(_PAIR.fullmatch, rest))):
        return None
    _rest(event, rest, form.keys or {}, job)
    return event


def _value(key: str, word: str, job: Job) -> object:
    """Return a leading word as its field's value, or None when it cannot be one."""
    if key == "agent":
        return names.lookup(word, job)
    if key == "count":
        return int(word) if word.isdecimal() else None
    if key in ("reason", "outcome"):
        return word.removesuffix(":")
    moment = times.parse(word)
    return times.written(moment, job) if moment else word


def _told(text: str, job: Job) -> list[str]:
    """Return the agents an alert went to as addresses."""
    return [] if text == "nobody" else [names.address(name, job, "event") for name in text.split(",")]


def _rest(event: dict[str, object], words: list[str], keys: dict[str, str], job: Job) -> None:
    """Add the remaining words: the key=value ones as fields, and all of them as detail when any is plain text."""
    pairs = [_PAIR.fullmatch(word) for word in words]
    named = [pair for pair in pairs if pair and pair["key"] in keys]
    others = [pair for pair in pairs if pair and pair["key"] not in keys]
    for pair in named:
        value = pair["value"]
        event[keys[pair["key"]]] = _told(value, job) if keys is _TOLD else value
    plain = len(named) + len(others) < len(words)
    if others and not plain:
        event["values"] = {pair["key"]: _value("", pair["value"], job) for pair in others}
    if plain:
        event["detail"] = " ".join(word for word, pair in zip(words, pairs) if pair not in named)
