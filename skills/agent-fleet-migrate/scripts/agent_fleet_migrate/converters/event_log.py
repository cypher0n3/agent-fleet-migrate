"""Event logs and their rotated backups: a YAML list of "<time> <text>" lines."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .. import evidence, names, note_state, old_log, times, yaml_lite
from ..model import Job, Output, header

KIND = "event-log"
_FILE = re.compile(r"event_log\.yaml(?:\.bak-.+-rotate)?")
_PAIR = re.compile(r"(?P<key>[a-z][a-z0-9_-]*)=(?P<value>\S+)")
_DEGRADED = re.compile(r"(?P<word>DEGRADED|RECOVERED) (?P<component>[^:;]+): (?P<condition>[^;]+)(?:; (?P<detail>.+))?")
_BUDGET = re.compile(r"(?:GRANT-ADD (?P<grant>\S+) (?P<grant_pool>\S+) (?P<amount>\S+) (?P<until>\S+)"
                     r"|BUDGET-ADD (?P<added>\S+) (?P<type>\S+) (?P<pool>\S+) (?P<value>\S+)"
                     r"|(?:GRANT-REMOVE|BUDGET-END) (?P<ended>\S+)) by (?P<name>\S+)")
_ACTOR = re.compile(r"(?P<text>.*) by (?P<actor>\S+)")


@dataclass(frozen=True)
class Form:
    """An old event's leading words after its name, which one is the subject, and new names of its key=value words."""

    words: tuple[str, ...]
    subject: str
    keys: tuple[tuple[str, str], ...] = ()


FORMS = {
    "ACK": Form(("agent",), "agent", (("wake", "wake_id"),)),
    "OUTCOME": Form(("agent",), "agent", (("duty", "wake_id"), ("kind", "outcome"))),
    "MISS": Form(("count", "agent", "reason"), "agent"),
    "CHECKED": Form(("agent", "reason"), "agent"),
    "REVIEW-WAKE": Form(("agent", "reason", "wake_file"), "agent"),
    "REVIEW-RETRY": Form(("agent", "wake_id"), "agent"),
    "METER": Form(("pool", "read_at", "status"), "pool"),
    "GRANT-START": Form(("pool", "grant", "read_at"), "pool"),
    "NOTIONAL-START": Form(("pool", "seat", "kind", "model", "effort", "read_at"), "pool"),
    "BURN": Form(("pool", "model", "effort", "rate"), "pool"),
    "BUDGET-OVERRIDE": Form(("fleet", "agent", "pool"), "agent"),
    "OVER-ALLOCATION": Form(("fleet", "agent"), "agent"),
    "WINDOW-END": Form(("pool",), "pool"),
    "DAY-END": Form(("pool",), "pool"),
    "DELIVERY": Form(("pool", "alert", "recipient", "outcome"), "pool"),
    "NOTIFY": Form(("key", "outcome"), "key"),
    "BACKEND-ADD": Form(("backend",), "backend"),
    "BACKEND-SET": Form(("backend", "key"), "backend"),
    "BACKEND-UNSET": Form(("backend", "key"), "backend"),
    "BACKEND-REMOVE": Form(("backend",), "backend"),
    "BACKEND-LIMIT-MOVE": Form(("backend", "holders"), "backend"),
    "BACKEND-LIMIT-SET": Form(("backend", "holder"), "backend"),
    "BACKEND-LIMIT-REMOVE": Form(("backend", "holder"), "backend"),
}


def claims(path: Path) -> bool:
    """Return whether path is an event log or a rotated backup of one."""
    return _FILE.fullmatch(path.name) is not None


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is an event log; an empty log parses to None."""
    return claims(path) and (data is None or (isinstance(data, list) and all(isinstance(item, str) for item in data)))


def convert(job: Job) -> Output:
    """Return the new event log, with one record per line and a note for each line in no known form."""
    events: list[dict[str, object]] = []
    for number, line in enumerate(job.source.data or [], 1):
        events.append(_event(line, job, number, events[-1]["at"] if events else None))
    return Output(yaml_lite.dumps({**header(KIND), "events": events}), job.source.path)


def _event(line: str, job: Job, number: int, before: object) -> dict[str, object]:
    head, _, text = line.partition(" ")
    if times.parse(head) is None:
        at = times.missing(job, f"line {number}", "at", [
            *evidence.given(before, "line before it"), {"value": line, "source": "text of the line"}])
        return {"at": at, "event": "note", "detail": line}
    text = old_log.uncarried(text)
    known = _agent_event(text, job) or _degraded(text) or _budget(text, job) or _exception(text) or _formed(text, job)
    event = {"at": times.convert(head, job, "event"), **(known or {"event": "note", "detail": text})}
    job.notes.change("event-record", str(event["event"]))
    return event


def _agent_event(text: str, job: Job) -> dict[str, object] | None:
    """Read a launch, relaunch, or stop line."""
    match = names.LAUNCH.fullmatch(text)
    agent = names.lookup(match["agent"], job) if match else None
    if match is None or agent is None:
        return None
    data = {key: match[key] for key in ("pane", "session", "outcome") if match[key]}
    return {"event": f"agent_{match['action']}", "subject": agent, "data": data}


def _degraded(text: str) -> dict[str, object] | None:
    """Read the start or end of a degraded state."""
    match = _DEGRADED.fullmatch(text)
    if match is None:
        return None
    detail = {"detail": match["detail"]} if match["detail"] else {}
    return {"event": match["word"].lower(), "subject": match["component"], "data": {"condition": match["condition"]},
            **detail}


def _budget(text: str, job: Job) -> dict[str, object] | None:
    """Read a line that added or ended a budget record; a grant is one, and its line had its own words."""
    match = _BUDGET.fullmatch(text)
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
        "pool": pool, "value": None if value == "none" else old_log.number(value), "name": name}, **until}


def _exception(text: str) -> dict[str, object] | None:
    """Read an encoded send-exception line."""
    fields = note_state.send_exception(text)
    return {"event": "send_exception", "data": fields} if fields else None


def _formed(text: str, job: Job) -> dict[str, object] | None:
    """Read a line whose first word is a known event name; None when its words do not fit the form."""
    by = _ACTOR.fullmatch(text)
    name, *words = (by["text"] if by else text).split() or [""]
    form = FORMS.get(name)
    if form is None or len(words) < len(form.words):
        return None
    data = {key: _value(key, word, job) for key, word in zip(form.words, words)}
    if None in data.values():
        return None
    actor = {"actor": names.address(by["actor"], job, "event")} if by else {}
    subject = data.pop(form.subject)
    detail = _rest(data, words[len(form.words):], dict(form.keys), job)
    return {"event": names.snake(name), "subject": subject, **actor, **({"data": data} if data else {}), **detail}


def _value(key: str, word: str, job: Job) -> object:
    """Return a word as its field's typed value, or None when it cannot be one."""
    if key == "agent":
        return names.lookup(word, job)
    if key == "count" and not word.isdecimal():
        return None
    if key == "wake_id":
        return times.convert_id(word, job)
    if key == "grant":
        return names.budget_id(word, job)
    if key in ("reason", "status", "outcome"):
        return word.removesuffix(":")
    moment = times.parse(word)
    if moment:
        return times.written(moment, job)
    try:
        number = float(word)
    except ValueError:
        return word
    return int(number) if number.is_integer() else number


def _rest(data: dict[str, object], words: list[str], keys: dict[str, str], job: Job) -> dict[str, str]:
    """Add the remaining key=value words to data; when any word is plain text, return the unnamed ones as detail."""
    pairs = [_PAIR.fullmatch(word) for word in words]
    plain = None in pairs
    kept = []
    for word, pair in zip(words, pairs):
        if pair is None or (plain and pair["key"] not in keys):
            kept.append(word)
        else:
            key = keys.get(pair["key"], names.snake(pair["key"]))
            data[key] = _value(key, pair["value"], job)
    return {"detail": " ".join(kept)} if kept else {}
