"""Operator alerts: an inbox file named <key>_<time>.md, with .closed added once the episode ended (P-04)."""

from __future__ import annotations

import re
from pathlib import Path

from .. import names, times, yaml_lite
from ..model import Job, Output, header
from .inbox import in_inbox, owner

KIND = "alert"
_NAME = re.compile(r".+_(?P<opened>\d{8}T\d{6}Z)\.md(?P<closed>\.closed)?")
_NEW_NAME = re.compile(r"\d{8}T\d{6}[+-]\d{4}(?:-\d+)?\.yaml")
_TEXT = re.compile(r"Key: (?P<key>[^\n]+)\n(?P<text>.*)", re.DOTALL)
_RECOVERED = re.compile(r"(?P<text>.*?)(?:RECOVERED (?P<at>\d{8}T\d{6}Z)\n)+", re.DOTALL)


def claims(path: Path) -> bool:
    """Return whether path is an alert, old or new."""
    return in_inbox(path) and any(form.fullmatch(path.name) for form in (_NAME, _NEW_NAME))


def parse(text: str) -> object:
    """Return a new alert's fields; an old alert is not YAML and has none."""
    return None if text.startswith("Key: ") else yaml_lite.loads(text)


def matches(path: Path, data: object) -> bool:
    """Return whether path is an old alert that starts with its key line."""
    return claims(path) and data is None


def convert(job: Job) -> Output:
    """Return the alert as one YAML record in a file named for its id."""
    path = job.source.path
    name, body = _NAME.fullmatch(path.name), _TEXT.fullmatch(job.source.text)
    if name is None or body is None:
        job.notes.problem("damaged-alert")
        return Output("", path)
    opened = times.convert(name["opened"], job, "opened_at")
    ended = _RECOVERED.fullmatch(body["text"]) if name["closed"] else None
    if name["closed"] and ended is None:
        job.notes.warn("close-time-unknown")
    closed = None
    if name["closed"]:
        closed = times.convert(ended["at"], job, "closed_at") if ended else times.modified(job)
    new_id = job.new_id(times.compact(opened))
    record = {**header("message"), "message_kind": KIND,
              "id": new_id, "key": body["key"], "class": names.snake(body["key"].partition(":")[0]),
              "state": "closed" if name["closed"] else "open", "opened_at": opened, "closed_at": closed,
              "from": names.address(names.MONITOR, job, "from"), "to": owner(job),
              "text": ended["text"] if ended else body["text"]}
    job.notes.change("alert-record")
    return Output(yaml_lite.dumps(record), path.with_name(f"{new_id}.yaml"))
