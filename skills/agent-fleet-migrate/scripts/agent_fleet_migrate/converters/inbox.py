"""Inbox messages and wake files: Markdown files in an _inbox folder or its read folder."""

from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from .. import names, times, yaml_lite
from ..model import KIND_PREFIX, SCHEMA, Job

KIND = "message"
INBOX = "_inbox"
READ = "read"
WAKE_SUFFIX = "-wake.md"
_FRONT = re.compile(r"---\r?\n(?P<yaml>.*?\n)---\r?\n(?P<body>.*)", re.DOTALL)
_START = re.compile(r"(?P<date>\d{8}T\d{4,12}Z|\d{4}-\d{2}-\d{2}(?:T\d{2}:?\d{2}(?::?\d{2})?Z?)?)-(?P<rest>.+)")
_DIGITS = re.compile(r"\D")
_REASONS = re.compile(r"WAKE: (?P<reasons>.+)")


@dataclass
class Envelope:
    """What the front matter of a new message says."""

    message_kind: str
    sender: str
    recipient: str
    sent: str
    extra: dict[str, object]


def claims(path: Path) -> bool:
    """Return whether path is a message file in an inbox."""
    folder = path.parent.parent if path.parent.name == READ else path.parent
    return folder.name == INBOX and path.suffix == ".md" and not path.name.startswith(".")


def matches(path: Path, _data: object) -> bool:
    """Return whether path holds an old message; every message without the new fields is one."""
    return claims(path)


def split(text: str) -> tuple[dict | None, str]:
    """Return the front matter mapping, or None when there is none, and the text after it."""
    match = _FRONT.fullmatch(text)
    if match is None:
        return None, text
    try:
        data = yaml_lite.loads(match["yaml"])
    except yaml_lite.YamlLiteError:
        return None, text
    return (data, match["body"]) if isinstance(data, dict) else (None, text)


def convert(job: Job) -> str:
    """Return the message with its new front matter; the text after it does not change."""
    fields, body = split(job.source.text)
    path = job.source.path
    if fields is None and job.source.text.startswith("---"):
        job.notes.problem("unreadable-front-matter")
    if fields is not None:
        envelope = _message(fields, job)
    elif path.name.endswith(WAKE_SUFFIX):
        envelope = _wake(job)
    else:
        envelope = _named(job)
    front = {"schema": SCHEMA, "kind": KIND_PREFIX + KIND, "id": _new_id(envelope.sent, job),
             "message_kind": envelope.message_kind, "from": envelope.sender, "to": envelope.recipient,
             "sent": envelope.sent, **envelope.extra}
    job.notes.change("front-matter", envelope.message_kind)
    return f"---\n{yaml_lite.dumps(front)}---\n{body}"


def _message(fields: dict, job: Job) -> Envelope:
    """Read a message that already has front matter."""
    known = {"from", "to", "sent"}
    sender = names.address(fields.get("from", ""), job, "from")
    recipient = names.address(fields["to"], job, "to") if fields.get("to") else _owner(job)
    sent = times.convert(fields["sent"], job, "sent") if fields.get("sent") else _file_time(job)
    return Envelope("message", sender, recipient, sent, {key: fields[key] for key in fields if key not in known})


def _wake(job: Job) -> Envelope:
    """Read a wake file: its name is the wake id, and its first line names the reasons."""
    wake_id = job.source.path.name.removesuffix(WAKE_SUFFIX)
    moment = times.parse(wake_id.partition("-")[0])
    sent = times.written(moment, job) if moment else _file_time(job)
    first = _REASONS.fullmatch(job.source.text.partition("\n")[0])
    reasons = {"reasons": first["reasons"].split(", ")} if first else {}
    sender = names.address(names.MONITOR, job, "from")
    return Envelope("wake", sender, _owner(job), sent, {"wake_id": wake_id, **reasons})


def _named(job: Job) -> Envelope:
    """Read a message that records its sender, date, and topic only in its name, <date>-<sender>-<topic>."""
    match = _START.fullmatch(job.source.path.stem)
    if match is None:
        job.notes.problem("sender-unknown")
        return Envelope("message", "", "", times.modified(job), {})
    rest = match["rest"]
    known = [name for name in job.settings.names if f"{rest}-".casefold().startswith(f"{name}-".casefold())]
    sender = max(known, key=len) if known else rest.partition("-")[0]
    topic = rest[len(sender) + 1:]
    job.notes.warn("sender-from-file-name", sender)
    return Envelope("message", names.address(sender, job, "from"), _owner(job), _name_time(match["date"], job),
                    {"subject": topic} if topic else {})


def _name_time(text: str, job: Job) -> str:
    """Return the time an old file name gives, read as UTC; a bare date is midnight."""
    digits = _DIGITS.sub("", text)[:14].ljust(14, "0")
    moment = times.parse(f"{digits[:8]}T{digits[8:]}Z")
    return times.written(moment, job) if moment else _file_time(job)


def _file_time(job: Job) -> str:
    """Return the file's modification time, with a warning, for a message that records no time."""
    job.notes.warn("sent-from-file-time")
    return times.modified(job)


def _owner(job: Job) -> str:
    """Return the address of the agent or lane whose folder holds the inbox."""
    folder = job.source.path.parent
    holder = (folder.parent if folder.name == READ else folder).parent.name
    return names.address(holder.removeprefix("+"), job, "to")


def _new_id(sent: str, job: Job) -> str:
    """Return an id no other message has: the compact time, with a number when two share a second (R-FMT-035)."""
    base = times.compact(sent) if times.parse(sent) else ""
    number, found = 1, base
    while found in job.taken_ids:
        number += 1
        found = f"{base}-{number}"
    job.taken_ids.add(found)
    return found
