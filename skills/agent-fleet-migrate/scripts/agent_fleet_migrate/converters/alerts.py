"""Operator alerts: an inbox file named <key>_<time>.md, with .closed added once the episode ended (P-04)."""

from __future__ import annotations

import re
from pathlib import Path

from .. import names, times, yaml_lite
from ..model import Job, Output, header
from .inbox import in_inbox, owner

KIND = "alert"
_NAME = re.compile(r".+_(?P<opened>\d{8}T\d{6}Z)\.md(?P<closed>\.closed)?")
_TEXT = re.compile(r"Key: (?P<key>[^\n]+)\n(?P<text>.*)", re.DOTALL)
_RECOVERED = re.compile(r"(?P<text>.*?)(?:RECOVERED (?P<at>\d{8}T\d{6}Z)\n)+", re.DOTALL)


def claims(path: Path) -> bool:
    """Return whether path is an old alert; a new one is an inbox message like any other."""
    return in_inbox(path) and _NAME.fullmatch(path.name) is not None


def parse(_text: str) -> None:
    """Return None: an old alert holds no fields."""


def matches(path: Path, _data: object) -> bool:
    """Return whether path is an old alert."""
    return claims(path)


def convert(job: Job) -> Output:
    """Return the alert as a message whose body is its text, in a file named for its id."""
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
              "from": names.address(names.MONITOR, job, "from"), "to": owner(job)}
    text = ended["text"] if ended else body["text"]
    job.notes.change("alert-record")
    return Output(f"---\n{yaml_lite.dumps(record)}---\n{text}", path.with_name(f"{new_id}.md"))
