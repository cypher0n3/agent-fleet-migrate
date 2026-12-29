"""The background deliverer's log: lines of "<time> <pane> <event> <text>" (P-03)."""

from __future__ import annotations

import re
from pathlib import Path

from .. import times, yaml_lite
from ..model import Job, Output, header

KIND = "deliverer-log"
_OLD, _NEW = "deliverer.log", "deliverer_log.yaml"
_LINE = re.compile(r"(?P<at>\S+) (?P<pane>\S+) (?P<event>\w+)(?: (?P<text>.*))?")
_MESSAGE = re.compile(r"(?P<id>\d{8}T\d+Z-[0-9a-f]+)(?::? (?P<rest>.*))?")
_EVENTS = {"started": "started", "sent": "sent", "skipped": "skipped_other_sender", "expired": "expired",
           "target_gone": "target_gone", "dead": "killed", "unsettled": "error", "error": "error"}


def claims(path: Path) -> bool:
    """Return whether path is the deliverer's log, old or new."""
    return path.name in (_OLD, _NEW)


def parse(text: str) -> object:
    """Return a new log's content; an old one is lines of text and parses to None."""
    return yaml_lite.loads(text) if text.startswith("schema:") else None


def matches(path: Path, _data: object) -> bool:
    """Return whether path is the old log."""
    return path.name == _OLD


def convert(job: Job) -> Output:
    """Return the log as a list of records."""
    records = [record for line in job.source.text.splitlines() if (record := _record(line, job))]
    job.notes.change("deliverer-records")
    return Output(yaml_lite.dumps({**header(KIND), "records": records}), job.source.path.with_name(_NEW))


def _record(line: str, job: Job) -> dict[str, object] | None:
    match = _LINE.fullmatch(line)
    event = _EVENTS.get(match["event"]) if match else None
    if match is None or event is None:
        job.notes.warn("line-dropped", match["event"] if match else line)
        return None
    text = match["text"] or ""
    message = _MESSAGE.fullmatch(text)
    detail = {"message_id": message["id"]} if message else {}
    rest = (message["rest"] or "") if message else text
    if match["event"] == "dead" and rest == "expired":
        event, rest = "expired", ""
    return {"at": times.convert(match["at"], job, "record"), "pane": match["pane"], "event": event,
            "detail": {**detail, **({"reason": rest} if rest else {})}}
