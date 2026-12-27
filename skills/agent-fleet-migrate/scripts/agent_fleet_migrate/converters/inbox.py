"""Inbox messages and wake files: Markdown files in an _inbox folder or its read folder."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import timedelta
from pathlib import Path

from .. import names, times, yaml_lite
from ..model import Job, Output, header
from .wake_log import wake_reasons

KIND = "message"
INBOX = "_inbox"
READ = "read"
WAKE_SUFFIX = "-wake.md"
# The old default time limit of a wake file; the file itself never held one.
_WAKE_LIFETIME = timedelta(hours=1)
_FRONT = re.compile(r"---\r?\n(?P<yaml>.*?\n)---\r?\n(?P<body>.*)", re.DOTALL)
_START = re.compile(r"(?P<date>\d{8}T\d{4,12}Z|\d{4}-\d{2}-\d{2}(?:T\d{2}:?\d{2}(?::?\d{2})?Z?)?)-(?P<rest>.+)")
_DIGITS = re.compile(r"\D")
_REASONS = re.compile(r"WAKE: (?P<reasons>.+)")


@dataclass
class Envelope:
    """Who sent a message to whom, when, and its subject when it has one."""

    sender: str
    recipient: str
    sent: str
    subject: str = ""


def in_inbox(path: Path) -> bool:
    """Return whether path is a file at the top of an inbox or in its read folder."""
    folder = path.parent.parent if path.parent.name == READ else path.parent
    return folder.name == INBOX and not path.name.startswith(".")


def claims(path: Path) -> bool:
    """Return whether path is a message file in an inbox."""
    return in_inbox(path) and path.suffix == ".md"


def matches(path: Path, _data: object) -> bool:
    """Return whether path holds an old message; every message without the new fields is one."""
    return claims(path)


def parse(text: str) -> object:
    """Return the front matter, or None when there is none."""
    return split(text)[0]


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


def convert(job: Job) -> Output:
    """Return the message with its new front matter, in a file named for its id; its body does not change."""
    path = job.source.path
    if path.name.endswith(WAKE_SUFFIX):
        return _wake(job)
    fields, body = split(job.source.text)
    if fields is None and job.source.text.startswith("---"):
        job.notes.problem("unreadable-front-matter")
    envelope = _named(job) if fields is None else _message(fields, job)
    new_id = _new_id(envelope, job)
    front = {**header(KIND), "message_kind": "message",
             "id": new_id, "from": envelope.sender, "to": envelope.recipient, "sent": envelope.sent,
             **({"subject": envelope.subject} if envelope.subject else {})}
    job.notes.change("front-matter")
    return Output(f"---\n{yaml_lite.dumps(front)}---\n{body}", path.with_name(f"{new_id}.md"))


def _message(fields: dict, job: Job) -> Envelope:
    """Read a message that already has front matter."""
    for key in fields.keys() - {"from", "to", "sent", "subject"}:
        job.notes.warn("field-dropped", key)
    sender = names.address(fields.get("from", ""), job, "from")
    recipient = names.address(fields["to"], job, "to") if fields.get("to") else owner(job)
    sent = times.convert(fields["sent"], job, "sent") if fields.get("sent") else _file_time(job)
    return Envelope(sender, recipient, sent, str(fields.get("subject") or ""))


def _wake(job: Job) -> Output:
    """Return a wake file: its old name is the wake id, and its first line names the reasons (P-05)."""
    path = job.source.path
    wake_id = path.name.removesuffix(WAKE_SUFFIX)
    moment = times.parse(wake_id.partition("-")[0])
    sent = times.written(moment, job) if moment else _file_time(job)
    first = _REASONS.fullmatch(job.source.text.partition("\n")[0])
    expires = (times.parse(sent) or job.settings.now) + _WAKE_LIFETIME
    front = {**header(KIND), "message_kind": "wake",
             "id": wake_id, "from": names.address(names.MONITOR, job, "from"), "to": owner(job),
             "sent": sent, "expires": times.written(expires, job),
             "reasons": wake_reasons(first["reasons"].split(", ")) if first else [],
             "state": "read" if path.parent.name == READ else "unread"}
    job.notes.change("front-matter", "wake")
    return Output(f"---\n{yaml_lite.dumps(front)}---\n{job.source.text}", path.with_name(f"{wake_id}.md"))


def _named(job: Job) -> Envelope:
    """Read a message that records its sender, date, and topic only in its name, <date>-<sender>-<topic>."""
    match = _START.fullmatch(job.source.path.stem)
    if match is None:
        job.notes.problem("sender-unknown")
        return Envelope("", "", times.modified(job))
    rest = match["rest"]
    known = [name for name in job.settings.names if f"{rest}-".casefold().startswith(f"{name}-".casefold())]
    sender = max(known, key=len) if known else rest.partition("-")[0]
    topic = rest[len(sender) + 1:]
    job.notes.warn("sender-from-file-name", sender)
    return Envelope(names.address(sender, job, "from"), owner(job), _name_time(match["date"], job), topic)


def _name_time(text: str, job: Job) -> str:
    """Return the time an old file name gives, read as UTC; a bare date is midnight."""
    digits = _DIGITS.sub("", text)[:14].ljust(14, "0")
    moment = times.parse(f"{digits[:8]}T{digits[8:]}Z")
    return times.written(moment, job) if moment else _file_time(job)


def _file_time(job: Job) -> str:
    """Return the file's modification time, with a warning, for a message that records no time."""
    job.notes.warn("sent-from-file-time")
    return times.modified(job)


def owner(job: Job) -> str:
    """Return the address of the agent or lane whose folder holds the inbox."""
    folder = job.source.path.parent
    holder = (folder.parent if folder.name == READ else folder).parent.name
    return names.address(holder.removeprefix("+"), job, "to")


def _new_id(envelope: Envelope, job: Job) -> str:
    """Return an id no other message has: the compact time, the sender's name, and the recipient's name (R-FMT-010)."""
    stamp = times.compact(envelope.sent) if times.parse(envelope.sent) else ""
    return job.new_id("-".join((stamp, envelope.sender.partition("@")[0], envelope.recipient.partition("@")[0])))
