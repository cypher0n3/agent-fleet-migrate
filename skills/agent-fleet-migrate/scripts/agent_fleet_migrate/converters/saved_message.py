"""Saved send messages: <root>/<server>/<pane>/[sent/|dead/]<id>.json, or .sending while one is claimed."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path

from .. import evidence, names, times
from ..model import Job, Output, header

KIND = "saved-message"
_PANE = re.compile(r"(w[0-9A-Za-z]+)-(p[0-9A-Za-z]+)")
_FOLDERS = ("sent", "dead")
_UNSENT = frozenset({"expired", "target_gone", "sender_name_cutover"})
_UNCERTAIN = frozenset({"interrupted_during_send", "send_failed"})
_FAILED = "failed_"


def _pane_folder(path: Path) -> Path:
    return path.parent.parent if path.parent.name in _FOLDERS else path.parent


def claims(path: Path) -> bool:
    """Return whether path is a saved message, old or new."""
    return path.suffix in (".json", ".sending", ".ndjson") and _PANE.fullmatch(_pane_folder(path).name) is not None


def parse(text: str) -> object:
    """Return the record."""
    return json.loads(text)


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is an old saved message."""
    return claims(path) and isinstance(data, dict) and "message_id" in data


def convert(job: Job) -> Output:
    """Return the message as one NDJSON record in its pane's folder (P-02, P-13)."""
    data, path = job.source.data, job.source.path
    created = times.convert(data["created"], job, "created")
    new_id = job.new_id(times.compact(created))
    state, reasons = _state(path, data, job)
    record = {
        **header(KIND), "id": new_id, "state": state, "target": names.address(data["target"], job, "target"),
        "pane": data["pane_id"], "from": names.address(data["from_name"], job, "from"),
        **({"from_pane": data["sender_pane"]} if data.get("sender_pane") else {}), "text": data["text"],
        "digest": hashlib.sha256(data["text"].encode("utf-8")).hexdigest(), "created_at": created,
        "expires_at": times.convert(data["expires"], job, "expires"), "claimed_at": _time(data, "claimed_at", job),
        "sent_at": _time(data, "delivered_at", job), "attempts": data["attempts"], "last_refusal": _refusal(data, job),
        **reasons, "reported_at": _reported(data, job), "tier": 1}
    job.notes.change("saved-message-record")
    text = json.dumps(record, ensure_ascii=False) + "\n"
    return Output(text, _pane_folder(path) / f"{new_id}.ndjson")


def _time(data: dict, key: str, job: Job) -> str | None:
    return times.convert(data[key], job, key) if data.get(key) else None


def _state(path: Path, data: dict, job: Job) -> tuple[str, dict[str, str]]:
    """Return the state that the old folder, file name, and dead reason gave together, and the dead reason fields."""
    if path.parent.name == "sent":
        return "sent", {}
    if path.parent.name != "dead":
        return ("claimed" if path.suffix == ".sending" else "waiting"), {}
    reason = data["dead_reason"]
    if reason == "dropped":
        return "dropped", {}
    if reason in _UNCERTAIN:
        return "dead_possibly_delivered", {"dead_reason": reason}
    if reason.startswith(_FAILED):
        return "dead_unsent", {"dead_reason": "failed", "refusal_reason": reason.removeprefix(_FAILED)}
    if reason not in _UNSENT:
        job.notes.problem("unknown-dead-reason", reason)
    return "dead_unsent", {"dead_reason": reason}


def _reported(data: dict, job: Job) -> str | None:
    """Return when a dead message was reported; the old record says only that it was."""
    if not data.get("reported"):
        return None
    return times.missing(job, "message", "reported_at", evidence.given(data.get("dead_at"), "dead_at"))


def _refusal(data: dict, job: Job) -> dict[str, object] | None:
    """Return the last refusal; the old record held no time for it."""
    old = data.get("last_refusal")
    if not old:
        return None
    at = times.missing(job, "message", "last_refusal.at", [
        *evidence.given(data.get("dead_at"), "dead_at"), *evidence.given(data["created"], "created")])
    status = (data.get("status_at_refusal") or {}).get("agent_status")
    return {"at": at, "status": status, "reason": old["reason"], "detail": old.get("detail", "")}
