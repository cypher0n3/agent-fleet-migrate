"""The notification and send parts of the monitor state, which the old tools read back from the event log."""

from __future__ import annotations

import json
import re
from datetime import datetime, timedelta

from . import times
from .model import Job
from .old_log import Line

_NOTIFY = re.compile(r"NOTIFY (?P<key>\S+) (?P<outcome>sent|failed|skipped)(?:: (?P<detail>.*))?")
_HELD = {"quiet hours": "quiet_hours", "rate limit": "rate_limit"}
_QUOTED = r'"(?:[^"\\]|\\.)*"'
_SEND_EXCEPTION = re.compile(rf"fleet-send-exception: (?P<id>{_QUOTED}); target: (?P<target>{_QUOTED}); "
                             rf"wrapper_error: (?P<wrapper_error>{_QUOTED}); result: (?P<result>{_QUOTED})")
_LEVELS = ("urgent", "fyi")
_DAY = timedelta(days=1)


def _outcomes(lines: list[Line]) -> dict[str, tuple[datetime, re.Match[str]]]:
    """Return each notification's newest outcome and its time, oldest first."""
    found: dict[str, tuple[datetime, re.Match[str]]] = {}
    for line in lines:
        match = _NOTIFY.fullmatch(line.text)
        if match:
            found.pop(match["key"], None)
            found[match["key"]] = (line.at, match)
    return found


def notifications(lines: list[Line], job: Job) -> dict[str, dict]:
    """Return the current outcome of each notification."""
    return {key: {"state": _state(match), "at": times.written(at, job), "detail": match["detail"]}
            for key, (at, match) in _outcomes(lines).items()}


def _state(match: re.Match[str]) -> str:
    if match["outcome"] != "skipped":
        return match["outcome"]
    return f"held_{_HELD[match['detail']]}" if match["detail"] in _HELD else "dropped"


def notes(lines: list[Line], job: Job) -> dict[str, object]:
    """Return the agent notes' counters; the level of a note is on its decision log card."""
    shown: dict[str, str] = {}
    held: list[dict[str, str]] = []
    recent: list[dict[str, str]] = []
    for key, (at, match) in _outcomes(lines).items():
        if not key.startswith("note:"):
            continue
        is_recent, written = job.settings.now - at < _DAY, times.written(at, job)
        level = job.settings.evidence.note_levels.get(key)
        if level is None and is_recent:
            level = job.value(f"note {key}", "level", [{"value": item, "source": "note levels"} for item in _LEVELS])
        if match["outcome"] == "sent":
            held.clear()
            if level:
                shown[level] = written
            else:
                job.notes.warn("note-level-unknown", key)
        elif match["detail"] in _HELD:
            held.append({"key": key, "at": written, "cause": _HELD[match["detail"]]})
        if is_recent:
            recent.append({"at": written, "level": level, "result": match["outcome"]})
    return {"last_shown": shown, "held": held, "recent": recent}


def send_exception(text: str) -> dict[str, str] | None:
    """Return the fields of an encoded send-exception line, or None when the text is not one."""
    match = _SEND_EXCEPTION.fullmatch(text)
    return {key: json.loads(value) for key, value in match.groupdict().items()} if match else None


def send_exceptions(lines: list[Line], job: Job) -> dict[str, dict]:
    """Return the newest record of each send exception."""
    found: dict[str, dict] = {}
    for line in lines:
        fields = send_exception(line.text)
        if fields:
            name = fields.pop("id")
            found[name] = {**fields, "at": times.written(line.at, job)}
    return found
