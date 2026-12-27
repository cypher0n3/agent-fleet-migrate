"""Inbox messages and wake files: Markdown files in an _inbox folder or its read folder."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import timedelta
from pathlib import Path

from .. import evidence, names, times, yaml_lite
from ..model import Job, Output, header
from .wake_log import wake_reasons

KIND = "message"
INBOX = "_inbox"
READ = "read"
WAKE_SUFFIX = "-wake.md"
_FRONT = re.compile(r"---\r?\n(?P<yaml>.*?\n)---\r?\n(?P<body>.*)", re.DOTALL)
_HEADER = frozenset({"schema", "kind", "message_kind", "id"})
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
    more: dict[str, object] = field(default_factory=dict)  # fields that the new format does not name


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
             **({"subject": envelope.subject} if envelope.subject else {}), **envelope.more}
    job.notes.change("front-matter")
    return Output(f"---\n{yaml_lite.dumps(front)}---\n{body}", path.with_name(f"{new_id}.md"))


def _message(fields: dict, job: Job) -> Envelope:
    """Read a message that already has front matter."""
    more = {key: value for key, value in fields.items() if key not in ("from", "to", "sent", "subject")}
    for key in more:
        if key in _HEADER:
            job.notes.problem("field-name-taken", key)
        job.notes.warn("field-kept", key)
    sender = names.address(fields["from"], job, "from") if fields.get("from") \
        else names.missing(job, "message", "from", [])
    recipient = names.address(fields["to"], job, "to") if fields.get("to") else owner(job)
    sent = times.convert(fields["sent"], job, "sent") if fields.get("sent") else _file_time(job)
    return Envelope(sender, recipient, sent, str(fields.get("subject") or ""), more)


def _wake(job: Job) -> Output:
    """Return a wake file: its old name is the wake id, and its first line names the reasons (P-05)."""
    path = job.source.path
    old_id = path.name.removesuffix(WAKE_SUFFIX)
    moment, wake_id = times.parse(old_id.partition("-")[0]), times.convert_id(old_id, job)
    sent = times.written(moment, job) if moment else _file_time(job)
    first = _REASONS.fullmatch(job.source.text.partition("\n")[0])
    lifetime = timedelta(seconds=job.settings.evidence.wake_lifetime)
    expires = times.written(times.parse(sent) + lifetime, job) if sent else ""
    front = {**header(KIND), "message_kind": "wake",
             "id": wake_id, "from": names.address(names.MONITOR, job, "from"), "to": owner(job),
             "sent": sent, "expires": expires,
             "reasons": wake_reasons(first["reasons"].split(", ")) if first else [],
             "state": "read" if path.parent.name == READ else "unread"}
    job.notes.change("front-matter", "wake")
    return Output(f"---\n{yaml_lite.dumps(front)}---\n{job.source.text}", path.with_name(f"{wake_id}.md"))


def _named(job: Job) -> Envelope:
    """Read a message that records its sender, date, and topic only in its name, <date>-<sender>-<topic>."""
    match = _START.fullmatch(job.source.path.stem)
    rest = match["rest"] if match else ""
    names_known = {*job.settings.names, *(agent.partition("@")[0] for agent in job.settings.evidence.agents)}
    known = [name for name in names_known if f"{rest}-".casefold().startswith(f"{name}-".casefold())]
    if known:
        sender = max(known, key=len)
        return Envelope(names.address(sender, job, "from"), owner(job), _name_time(match["date"], job),
                        rest[len(sender) + 1:])
    first = evidence.given(rest.partition("-")[0], "first word of the file name; add --name when it is an agent")
    return Envelope(names.missing(job, "message", "from", first), owner(job),
                    _name_time(match["date"] if match else "", job), rest)


def _name_time(text: str, job: Job) -> str:
    """Return the time an old file name gives, read as UTC; a date alone gives none."""
    digits = _DIGITS.sub("", text)
    moment = times.parse(f"{digits[:8]}T{digits[8:14].ljust(6, '0')}Z") if len(digits) > 8 else None
    return times.written(moment, job) if moment else _file_time(job)


def _file_time(job: Job) -> str:
    """Return the fill file's time for a message that records none."""
    return times.missing(job, "message", "sent", times.file_time(job))


def owner(job: Job) -> str:
    """Return the address of the agent or lane whose folder holds the inbox."""
    folder = job.source.path.parent
    holder = (folder.parent if folder.name == READ else folder).parent.name
    return names.address(holder.removeprefix("+"), job, "to")


def _new_id(envelope: Envelope, job: Job) -> str:
    """Return an id no other message has: the compact time, the sender's name, and the recipient's name (R-FMT-010)."""
    stamp = times.compact(envelope.sent) if times.parse(envelope.sent) else ""
    return job.new_id("-".join((stamp, envelope.sender.partition("@")[0], envelope.recipient.partition("@")[0])))
