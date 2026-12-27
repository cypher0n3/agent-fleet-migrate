"""Event logs and their rotated backups: a YAML list of "<time> <text>" lines."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .. import agent_events, budget_events, evidence, names, old_log, times, yaml_lite
from ..model import Job, Output, header

KIND = "event-log"
_FILE = re.compile(r"event_log\.yaml(?:\.bak-.+-rotate)?")
_PAIR = re.compile(r"(?P<key>[a-z][a-z0-9_-]*)=(?P<value>\S+)")
_ACTOR = re.compile(r"(?P<text>.*) by (?P<actor>\S+)")


@dataclass(frozen=True)
class Form:
    """An old event's leading words by their new field names, which one is the subject, and new names of its pairs.

    The subject is in the data too, unless it is apart. The rest of the line is a field when the form names one.
    The new event has the old name unless the form gives another, which the subject itself wrote.
    """

    words: tuple[str, ...]
    subject: str
    keys: tuple[tuple[str, str], ...] = ()
    apart: bool = False
    rest: str = ""
    event: str = ""


FORMS = {
    "ACK": Form(("agent",), "agent", (("wake", "wake_id"),), apart=True),
    "OUTCOME": Form(("recipient",), "recipient", (("duty", "wake_id"), ("wake", "wake_id"), ("kind", "outcome")),
                    apart=True, event="ack"),
    "REVIEW-RETRY": Form(("captain", "wake_id"), "captain"),
    "GRANT-START": Form(("pool", "grant", "read_at"), "pool"),
    "NOTIONAL-START": Form(("pool", "seat", "kind", "model", "effort", "read_at"), "pool"),
    "BURN": Form(("pool", "model", "effort", "points_per_hour"), "pool"),
    "BUDGET-OVERRIDE": Form(("fleet", "agent", "pool"), "agent", rest="reason"),
    "OVER-ALLOCATION": Form(("fleet", "agent", "backend"), "agent"),
    "WINDOW-END": Form(("pool",), "pool"),
    "DAY-END": Form(("pool",), "pool"),
    "DELIVERY": Form(("pool", "alert", "recipient", "outcome"), "pool"),
    "BACKEND-ADD": Form(("backend",), "backend", apart=True),
    "BACKEND-SET": Form(("backend", "key"), "backend", apart=True),
    "BACKEND-UNSET": Form(("backend", "key"), "backend", apart=True),
    "BACKEND-REMOVE": Form(("backend",), "backend", apart=True),
    "BACKEND-LIMIT-MOVE": Form(("backend", "holders"), "backend", apart=True),
    "BACKEND-LIMIT-SET": Form(("backend", "holder"), "backend", apart=True),
    "BACKEND-LIMIT-REMOVE": Form(("backend", "holder"), "backend", apart=True),
}
_AGENTS = frozenset({"agent", "captain", "recipient"})
_NAMES = frozenset({"pool", "seat", "model", "backend", "fleet", "holder"})  # text even when it looks like a number
_NUMBERS = frozenset({"points_per_hour"})
_FAILED = re.compile(r"error_(\d+)")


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
    known = budget_events.read(text, job) or agent_events.read(text, job) or _formed(text, job)
    event = {"at": times.convert(head, job, "event"), **(known or {"event": "note", "detail": text})}
    job.notes.change("event-record", str(event["event"]))
    return event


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
    subject = data.pop(form.subject) if form.apart else data[form.subject]
    writer = names.address(by["actor"], job, "event") if by else subject if form.event else None
    actor = {"actor": writer} if writer else {}
    detail = _rest(data, words[len(form.words):], dict(form.keys), job)
    if form.rest and "detail" in detail:
        data[form.rest] = detail.pop("detail")
    failed = _FAILED.fullmatch(str(data.get("outcome")))
    if failed:
        data.update({"outcome": "error", "exit_code": int(failed[1])})
    return {"event": form.event or names.snake(name), "subject": subject, **actor,
            **({"data": data} if data else {}), **detail}


def _value(key: str, word: str, job: Job) -> object:
    """Return a word as its field's typed value, or None when it cannot be one."""
    if key in _AGENTS:
        return names.lookup(word, job)
    if key in _NAMES:
        return word
    if key == "wake_id":
        return times.convert_id(word, job)
    if key == "grant":
        return names.budget_id(word, job)
    if key in ("alert", "outcome"):
        return names.snake(word.removesuffix(":"))
    moment = times.parse(word)
    if moment:
        return times.written(moment, job)
    try:
        number = float(word)
    except ValueError:
        return None if key in _NUMBERS else word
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
