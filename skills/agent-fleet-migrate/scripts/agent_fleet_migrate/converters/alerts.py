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
_RECOVERED = re.compile(r"^RECOVERED (\d{8}T\d{6}Z)$", re.MULTILINE)


def claims(path: Path) -> bool:
    """Return whether path is an old alert; a new one is an inbox message like any other."""
    return in_inbox(path) and _NAME.fullmatch(path.name) is not None


def parse(_text: str) -> None:
    """Return None: an old alert holds no fields."""


def matches(path: Path, _data: object) -> bool:
    """Return whether path is an old alert."""
    return claims(path)


def convert(job: Job) -> Output:
    """Return the alert as a message whose body is its text with every recovery line, in a file named for its id."""
    path = job.source.path
    name, body = _NAME.fullmatch(path.name), _TEXT.fullmatch(job.source.text)
    if name is None or body is None:
        job.notes.problem("damaged-alert")
        return Output("", path)
    opened = times.convert(name["opened"], job, "sent")
    ends = _RECOVERED.findall(body["text"])
    closed = None
    if name["closed"]:
        closed = times.convert(ends[-1], job, "closed_at") if ends \
            else times.missing(job, "alert", "closed_at", times.file_time(job))
    new_id = job.new_id(times.compact(opened))
    record = {**header("message"), "message_kind": KIND,
              "id": new_id, "from": names.address(names.MONITOR, job, "from"), "to": owner(job), "sent": opened,
              "key": body["key"], "class": names.snake(body["key"].partition(":")[0]),
              "state": "closed" if name["closed"] else "open", "closed_at": closed}
    job.notes.change("alert-record")
    return Output(f"---\n{yaml_lite.dumps(record)}---\n{body['text']}", path.with_name(f"{new_id}.md"))
