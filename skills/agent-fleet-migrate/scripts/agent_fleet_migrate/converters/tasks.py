"""Task files: a mapping with a todos list."""

from __future__ import annotations

from pathlib import Path

from .. import documents, names, times, yaml_lite
from ..model import Job, Output, header

KIND = "todo"
NOT_RECORDED = "Not recorded before migration."
# TUI kinds that old files sometimes hold where an agent type belongs.
TUI_KINDS = frozenset({"claude", "codex", "cursor", "gemini", "grok", "opencode", "pi", "xorc"})


def claims(path: Path) -> bool:
    """Return whether path has the task file's usual name."""
    return path.name == "todos.yaml"


def matches(_path: Path, data: object) -> bool:
    """Return whether data is a task file."""
    return isinstance(data, dict) and isinstance(data.get("todos"), list)


def convert(job: Job) -> Output:
    """Return the new task file."""
    data = job.source.data
    meta = data.get("meta") or {}
    times.convert_field(meta, "created", job, "meta")
    documents.refill(meta, {**meta, "created": meta.get("created", times.modified(job)), "updated": times.now(job)})
    for task in data["todos"]:
        _task(task, job)
    return Output(yaml_lite.dumps(documents.with_first(data, {**header(KIND), "meta": meta})), job.source.path)


def _task(task: dict, job: Job) -> None:
    where = f"task {task.get('id', task.get('title'))}"
    task.setdefault("status", "pending")
    for key in ("created", "recorded_at"):
        times.convert_field(task, key, job, where)
    _assignee(task, job, where)
    _history(task, job, where)
    _claim(task, job, where)
    _reasons(task, job, where)
    for child in task.get("subtasks", []):
        _task(child, job)


def _history(task: dict, job: Job, where: str) -> None:
    """Complete the history from the creation and completion times, ending at the current status (R-STATE-010)."""
    past = task.pop("status_history", [])
    for entry in past:
        for key in ("at", "recorded_at"):
            times.convert_field(entry, key, job, f"{where} status_history")
    history = sorted((dict(entry) for entry in past), key=lambda entry: times.parse(entry["at"]) or job.settings.now)
    if "created" in task and (not history or history[0]["status"] != "pending"):
        history.insert(0, {"status": "pending", "at": task["created"]})
    completed = task.pop("completed", None)
    status = task["status"]
    if not history or history[-1]["status"] != status:
        history.append({"status": status, **_changed(completed if status == "done" else None, job, where)})
    if completed is not None:
        job.notes.change("field-removed", "completed")
    task["status_history"] = history
    job.notes.change("status-history")


def _changed(completed: object, job: Job, where: str) -> dict[str, object]:
    """Return when the current status began; a time the old file did not hold is marked as entered later."""
    if completed is not None:
        return {"at": times.convert(completed, job, f"{where}.completed")}
    job.notes.warn("status-time-unknown", where)
    return {"at": times.now(job), "historical": True, "recorded_at": times.now(job)}


def _claim(task: dict, job: Job, where: str) -> None:
    """Move claimed_by to a claim with its time, only on a task in progress (R-STATE-041, P-16)."""
    holder = task.pop("claimed_by", None)
    if holder is None:
        return
    if task["status"] != "in_progress":
        job.notes.warn("claim-dropped", f"{where}: {holder}")
        return
    task["claim"] = {"by": names.identity(holder, job, f"{where}.claimed_by"), "at": task["status_history"][-1]["at"]}
    job.notes.change("claim-record")


def _reasons(task: dict, job: Job, where: str) -> None:
    """Give a blocked or cancelled task its required reason and drop a reason its status does not allow."""
    status = task["status"]
    if status != "blocked" and "blocked_reason" in task:
        job.notes.warn("blocked-reason-dropped", f"{where}: {task.pop('blocked_reason')}")
    required = {"blocked": "blocked_reason", "cancelled": "reason"}.get(status)
    if required and not task.get(required):
        task[required] = NOT_RECORDED
        job.notes.warn("reason-unknown", where)


def _assignee(task: dict, job: Job, where: str) -> None:
    """Give an assignee the one identity record of name, fleet, type, and TUI kind (P-06, R-FMT-028)."""
    old = task.get("assignee")
    if old is None:
        return
    job.notes.change("assignee-record")
    if isinstance(old, str):
        task["assignee"] = names.identity(old, job, f"{where}.assignee")
        return
    if old["kind"] == "human":
        task["assignee"] = {"name": old["name"], "type": "human"}
        return
    given = old.get("agent_type")
    record: dict[str, object] = names.identity(old["name"], job, f"{where}.assignee") if "name" in old else {}
    if given in job.settings.agent_types:
        record = {**{key: value for key, value in record.items() if key != "migrated"}, "type": given}
    elif given in TUI_KINDS:
        record["kind"] = given
        job.notes.warn("agent-type-was-a-tui-kind", f"{where}: {given}")
    elif given is not None:
        record = names.identity(given, job, f"{where}.assignee")
        job.notes.warn("agent-type-was-a-name", f"{where}: {given}")
    if "requires_human_review" in old:
        record["requires_human_review"] = old["requires_human_review"]
    task["assignee"] = record
