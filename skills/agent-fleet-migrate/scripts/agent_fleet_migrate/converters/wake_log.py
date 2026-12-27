"""Wake logs: a YAML list of the monitor's decisions."""

from __future__ import annotations

import re
from pathlib import Path

from .. import documents, names, times, yaml_lite
from ..model import Job, header

KIND = "wake-log"
_FILES = ("wake_log.yaml", "wake_log.1.yaml")
REASONS = frozenset({"work-pending", "backlog-review", "hourly-duties", "stall-likely", "blocked", "no-idle-violation",
                     "duty", "admiral-duty"})
SKIPS = frozenset({
    "admiral-missing", "board-unparsable", "captain-blocked", "captain-missing", "captain-missing-cleared",
    "captain-missing-operator", "captain-unknown", "captain-working", "compacting", "cooldown", "decision-log-init",
    "held-note", "herdr-unreachable", "input-not-empty", "input-unverified", "no-idle-admiral-ping", "no-idle-cleared",
    "no-idle-miss", "no-idle-operator", "no-reason", "quartermaster-missing", "quiet-hours", "rate-limit", "stopping"})
WARNINGS = frozenset({
    "captain-missing", "captain-session-changed", "compacting-unverified", "degraded", "hang-batched",
    "malformed-tags", "pool-low", "seat-name-unrestored", "tail-unreadable", "watch-drop", "watch-drop-failed",
    "watch-miss"})
# Codes whose text starts with the seat or task it is about.
_ABOUT = frozenset({"captain-session-changed", "malformed-tags", "no-idle-admiral-ping", "seat-name-unrestored",
                    "tail-unreadable", "watch-drop", "watch-drop-failed"})
ALARMS = frozenset({"under-dispatch"})
_SENTENCES = (
    (re.compile(r"policy reload rejected, .*?: (?P<detail>.*)", re.DOTALL), "policy-rejected"),
    (re.compile(r"held notes not sent: (?P<detail>.*)", re.DOTALL), "held-notes-not-sent"),
    (re.compile(r"pending notification drop failed; (?P<detail>.*)", re.DOTALL), "notification-drop-failed"),
    (re.compile(r"no-idle check: (?P<detail>.*)", re.DOTALL), "no-idle-check-failed"),
    (re.compile(r"unreadable wake log moved to (?P<detail>.*)", re.DOTALL), "wake-log-unreadable"),
)
_CODED = re.compile(r"(?P<code>[a-z]+(?:-[a-z]+)*)(?:: ?(?P<rest>.*)| \((?P<paren>[^()]*)\))?", re.DOTALL)
_EXIT = re.compile(r"exit (?P<exit>\d+): (?P<detail>.*)", re.DOTALL)
_FIX = re.compile(r"fix for (?P<subject>[^:]+): (?P<remedy>.*)", re.DOTALL)
_FULL = re.compile(r"(?P<subject>\S+): fleet full")
_MISSES = re.compile(r"(?P<subject>\S+) \((?P<count>\d+)/(?P<limit>\d+)\)")


def claims(path: Path) -> bool:
    """Return whether path is a wake log or its rotated file."""
    return path.name in _FILES


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a wake log; an empty log parses to None."""
    return claims(path) and (data is None or (isinstance(data, list) and all(isinstance(item, dict) for item in data)))


def convert(job: Job) -> str:
    """Return the new wake log."""
    entries = [_entry(entry, job, index) for index, entry in enumerate(job.source.data or [], 1)]
    return yaml_lite.dumps({**header(KIND), "entries": entries})


def _entry(entry: dict, job: Job, index: int) -> dict:
    where = f"entry {index}"
    for old, new in (("lead", "captain"), ("time", "at")):
        if old in entry:
            documents.renamed(entry, old, new)
            job.notes.change("field-renamed", f"{old} to {new}")
    times.convert_field(entry, "at", job, where)
    names.convert_field(entry, "captain", job, where)
    if "reasons" in entry:
        entry["reasons"] = [_reason(text) for text in entry["reasons"]]
    if "skip_reason" in entry:
        reason, remedy = _skip(entry["skip_reason"])
        entry["skip_reason"] = _checked(reason, job, where)
        if remedy:
            entry["remedy"] = remedy
    if "warnings" in entry:
        entry["warnings"] = [_checked(_warning(text), job, where) for text in entry["warnings"]]
    if "alarm" in entry:
        entry["alarm"] = _checked(coded(entry["alarm"], ALARMS), job, where)
    job.notes.change("coded-reasons")
    return entry


def _checked(record: dict, job: Job, where: str) -> dict:
    """Return record, warning when its text had no known code."""
    if record["code"] == "other":
        job.notes.warn("reason-code-unknown", where)
    return record


def _reason(text: str) -> dict[str, object]:
    """Return a wake reason; what follows its colon is the agent it is about."""
    code, _, subject = text.partition(":")
    if code not in REASONS:
        return {"code": "other", "detail": text}
    return {"code": code, **({"subject": subject} if subject else {})}


def _skip(text: str) -> tuple[dict[str, object], str]:
    """Return a skip or error reason and its remedy, which old entries hold only for a missing captain."""
    for pattern, code in _SENTENCES:
        match = pattern.fullmatch(text)
        if match:
            return {"code": code, "detail": match["detail"]}, ""
    record = coded(text, SKIPS)
    detail = str(record.get("detail", ""))
    if record["code"] == "captain-missing" and "; " in detail:
        record["detail"], _, remedy = detail.partition("; ")
        return record, remedy
    return record, ""


def _warning(text: str) -> dict[str, object]:
    """Return a warning; the fix for a missing seat and a full fleet put their subject before the code's words."""
    fix, full = _FIX.fullmatch(text), _FULL.fullmatch(text)
    if fix:
        return {"code": "seat-fix", "subject": fix["subject"], "remedy": fix["remedy"]}
    if full:
        return {"code": "fleet-full", "subject": full["subject"]}
    return coded(text, WARNINGS)


def coded(text: str, known: frozenset[str]) -> dict[str, object]:
    """Return text as a code and what it says; text with no known code is kept whole under the code other."""
    match = _CODED.fullmatch(text)
    if match is None or (match["code"] not in known and not match["code"].startswith("send-")):
        return {"code": "other", "detail": text}
    record: dict[str, object] = {"code": match["code"]}
    rest = match["rest"] or match["paren"] or ""
    failed, misses = _EXIT.fullmatch(rest), _MISSES.fullmatch(rest)
    if failed:
        record["exit_code"] = int(failed["exit"])
        rest = failed["detail"]
    if misses:
        return {**record, "subject": misses["subject"], "count": int(misses["count"]), "limit": int(misses["limit"])}
    if match["code"] in _ABOUT:
        subject, _, rest = rest.partition(": ")
        record["subject"] = subject.strip("'")
    return {**record, **({"detail": rest} if rest else {})}
