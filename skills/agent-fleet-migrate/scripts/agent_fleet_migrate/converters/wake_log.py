"""Wake logs: a YAML list of the monitor's decisions."""

from __future__ import annotations

import re
from pathlib import Path

from .. import documents, names, times, yaml_lite
from ..model import Job, Output, header

KIND = "wake-log"
_FILES = ("wake_log.yaml", "wake_log.1.yaml")
# The closed lists of the wake cycle specification.
REASONS = frozenset({"stall_likely", "blocked", "work_pending", "routine_duties"})
# Two old reasons for a regular wake that one reason now covers (R-STATE-060).
_ROUTINE = frozenset({"backlog_review", "hourly_duties"})
SKIPS = frozenset({
    "captain_not_wakeable", "input_not_empty", "input_unverified", "compacting", "no_reason", "cooldown", "rate_limit",
    "fleet_busy", "captain_missing", "captain_missing_backoff", "send_missing_backoff", "send_refused",
    "send_ambiguous", "herdr_unreachable", "no_idle_miss_written", "no_idle_operator_card_open",
    "no_idle_admiral_pinged"})
WARNINGS = frozenset({"watch_miss", "watch_drop", "tail_unreadable", "hang_batched", "compacting_unverified",
                      "heartbeat_stale"})
ALARMS = frozenset({"under_dispatch"})
# Old codes whose new spelling is a different word.
_RENAMED = {
    "no_idle_miss": "no_idle_miss_written", "no_idle_operator": "no_idle_operator_card_open",
    "no_idle_admiral_ping": "no_idle_admiral_pinged"}
_SENTENCES = (
    (re.compile(r"policy reload rejected, .*?: (.*)", re.DOTALL), "policy_rejected"),
    (re.compile(r"held notes not sent: (.*)", re.DOTALL), "held_notes_not_sent"),
    (re.compile(r"pending notification drop failed; (.*)", re.DOTALL), "notification_drop_failed"),
    (re.compile(r"no-idle check: (.*)", re.DOTALL), "no_idle_check_failed"),
    (re.compile(r"unreadable wake log moved to (.*)", re.DOTALL), "wake_log_unreadable"),
)
_CODED = re.compile(r"(?P<code>[a-z]+(?:-[a-z]+)*)(?:: ?(?P<rest>.*)| \((?P<paren>[^()]*)\)| already written)?",
                    re.DOTALL)
_EXIT = re.compile(r"exit (?P<exit>\d+): (?P<message>.*)", re.DOTALL)
_MISSES = re.compile(r"(?P<subject>\S+) \((?P<count>\d+)/(?P<limit>\d+)\)")
_FIX = re.compile(r"fix for (?P<subject>[^:]+): (?P<message>.*)", re.DOTALL)
_FULL = re.compile(r"(?P<subject>\S+): fleet full")
# Warnings whose text starts with the seat or task it is about.
_ABOUT = frozenset({"captain_session_changed", "malformed_tags", "seat_name_unrestored", "tail_unreadable",
                    "watch_drop", "watch_drop_failed"})
_CAPTAIN_STATES = {"captain_blocked": "blocked", "captain_unknown": "unknown", "captain_working": "working"}
_RESULTS = {"captain_missing": "captain_missing", "captain_missing_backoff": "captain_missing_backoff",
            "send_missing_backoff": "send_backoff", "send_refused": "not_delivered", "send_ambiguous": "not_delivered",
            "board_unparsable": "board_unreadable"}


def claims(path: Path) -> bool:
    """Return whether path is a wake log or its rotated file."""
    return path.name in _FILES


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a wake log; an empty log parses to None."""
    return claims(path) and (data is None or (isinstance(data, list) and all(isinstance(item, dict) for item in data)))


def convert(job: Job) -> Output:
    """Return the new wake log."""
    entries = [_entry(entry, job, index) for index, entry in enumerate(job.source.data or [], 1)]
    return Output(yaml_lite.dumps({**header(KIND), "entries": entries}), job.source.path)


def _entry(entry: dict, job: Job, index: int) -> dict:
    where = f"entry {index}"
    for old, new in (("lead", "captain"), ("time", "at")):
        if old in entry:
            documents.renamed(entry, old, new)
            job.notes.change("field-renamed", f"{old} to {new}")
    times.convert_field(entry, "at", job, where)
    names.convert_field(entry, "captain", job, where)
    if "wake_id" in entry:
        entry["wake_id"] = times.convert_id(entry["wake_id"], job)
    old_reason = entry.pop("skip_reason", None)
    reason, remedy = skip(old_reason) if old_reason else ({}, {})
    entry["result"] = _result(entry["decision"], str(reason.get("code", "")))
    if reason:
        entry["reason"] = _listed(reason, SKIPS, job)
    if remedy:
        entry["remedy"] = remedy
    if "reasons" in entry:
        entry["reasons"] = [_listed(reason, REASONS, job) for reason in wake_reasons(entry["reasons"])]
    if "warnings" in entry:
        entry["warnings"] = [_listed(_warning(text), WARNINGS, job) for text in entry["warnings"]]
    if "alarm" in entry:
        entry["alarm"] = _listed({"code": names.snake(entry["alarm"])}, ALARMS, job)
    job.notes.change("coded-reasons")
    return entry


def _listed(record: dict[str, object], known: frozenset[str], job: Job) -> dict[str, object]:
    """Return record, warning when the specification's list lacks its code."""
    if record["code"] not in known:
        job.notes.warn("code-not-listed", str(record["code"]))
    return record


def _result(decision: str, code: str) -> str:
    """Return the tick result that an old decision and its reason mean."""
    if decision == "wake":
        return "delivered"
    return _RESULTS.get(code, "error" if decision == "error" else "skipped")


def wake_reasons(texts: list[str]) -> list[dict[str, object]]:
    """Return a wake's reasons, each once; what follows a reason's colon is the agent it is about."""
    reasons: list[dict[str, object]] = []
    for text in texts:
        code, _, subject = text.partition(":")
        code = names.snake(code)
        reason = {"code": "routine_duties" if code in _ROUTINE else code, **({"subject": subject} if subject else {})}
        if reason not in reasons:
            reasons.append(reason)
    return reasons


def skip(text: str) -> tuple[dict[str, object], dict[str, object]]:
    """Return a skip or error reason and its remedy, which old entries hold only for a missing captain."""
    for pattern, code in _SENTENCES:
        sentence = pattern.fullmatch(text)
        if sentence:
            return {"code": code, "detail": {"message": sentence[1]}}, {}
    match = _CODED.fullmatch(text)
    if match is None:
        return {"code": "other", "detail": {"message": text}}, {}
    code = names.snake(match["code"])
    rest = match["rest"] or match["paren"] or ""
    if code in _CAPTAIN_STATES:
        return {"code": "captain_not_wakeable", "detail": {"state": _CAPTAIN_STATES[code]}}, {}
    if code.endswith("captain_missing") and rest == "backoff":
        return {"code": "captain_missing_backoff" if code == "captain_missing" else "send_missing_backoff"}, {}
    if code == "captain_missing":
        message, _, remedy = rest.partition("; ")
        return {"code": code, "detail": {"message": message}}, _remedy(remedy)
    if code.startswith("send_"):
        return _send(code.removeprefix("send_"), rest), {}
    key = "cause" if code == "input_unverified" else "message"
    detail = {"detail": {key: rest}} if rest else {}
    return {"code": _RENAMED.get(code, code), **detail}, {}


def _remedy(text: str) -> dict[str, object]:
    """Return the fix for a missing captain as a code and a command."""
    rename = re.match(r"run herdr agent rename <pane> (\S+)", text)
    if rename:
        return {"code": "rename_pane", "command": ["herdr", "agent", "rename", "<pane>", rename[1]]}
    return {"code": "restart_agent"} if text else {}


def _send(outcome: str, rest: str) -> dict[str, object]:
    """Return why a wake send did not deliver."""
    failed = _EXIT.fullmatch(rest)
    facts = {"exit_code": int(failed["exit"]), "message": failed["message"]} if failed else {"message": rest}
    if outcome == "ambiguous":
        return {"code": "send_ambiguous", "detail": facts}
    return {"code": "send_refused", "detail": {"send_outcome": outcome, **facts}}


def _warning(text: str) -> dict[str, object]:
    """Return a warning; the fix for a missing seat and a full fleet put their subject before the code's words."""
    fix, full, match = _FIX.fullmatch(text), _FULL.fullmatch(text), _CODED.fullmatch(text)
    if fix:
        return {"code": "seat_fix", "subject": fix["subject"], "message": fix["message"]}
    if full:
        return {"code": "fleet_full", "subject": full["subject"]}
    if match is None:
        return {"code": "other", "message": text}
    code, rest = names.snake(match["code"]), match["rest"] or match["paren"] or ""
    misses = _MISSES.fullmatch(rest)
    if misses:
        return {"code": code, "subject": misses["subject"], "count": int(misses["count"]),
                "limit": int(misses["limit"])}
    record: dict[str, object] = {"code": code}
    if code in _ABOUT:
        subject, _, rest = rest.partition(": ")
        record["subject"] = subject.strip("'")
    return {**record, **({"message": rest} if rest else {})}
