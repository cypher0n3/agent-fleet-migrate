"""Task files: a mapping with a todos list."""

from __future__ import annotations

from itertools import groupby
from pathlib import Path

from .. import documents, evidence, names, times, yaml_lite
from ..model import Job, Output, header

KIND = "todo"
# TUI kinds that old files sometimes hold where an agent type belongs.
TUI_KINDS = frozenset({"claude", "codex", "cursor", "gemini", "grok", "opencode", "pi", "xorc"})

# The field that a status requires.
_REQUIRED = {"blocked": "blocked_reason", "cancelled": "reason", "superseded": "superseded_by",
             "duplicate": "duplicate_of"}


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
    if "created" not in meta:
        meta["created"] = times.missing(job, "meta", "created", times.file_time(job))
    documents.refill(meta, {**meta, "updated": times.now(job)})
    if isinstance(data.get("config"), dict):
        documents.renamed(data["config"], "ref_kinds", "ref_types", job)
    for task in data["todos"]:
        _task(task, job)
    return Output(yaml_lite.dumps(documents.with_first(data, {**header(KIND), "meta": meta})), job.source.path)


def _task(task: dict, job: Job) -> None:
    where = f"task {task.get('id', task.get('title'))}"
    task.setdefault("status", "pending")
    for key in ("created", "recorded_at"):
        times.convert_field(task, key, job, where)
    for ref in task.get("refs") or []:
        documents.renamed(ref, "kind", "type", job)
    _assignee(task, job, where)
    _history(task, job, where)
    _claim(task, job, where)
    _reasons(task, job, where)
    for child in task.get("subtasks", []):
        _task(child, job)


def _history(task: dict, job: Job, where: str) -> None:
    """Complete the history from the creation and completion times, ending at the current status (R-STATE-010)."""
    history = [dict(entry) for entry in task.pop("status_history", [])]
    for entry in history:
        for key in ("at", "recorded_at"):
            times.convert_field(entry, key, job, f"{where} status_history")
    completed = task.pop("completed", None)
    if completed is not None:
        finished = {"status": "done", "at": times.convert(completed, job, f"{where}.completed")}
        history.append(finished)
        job.notes.change("completed-to-history")
    history.sort(key=lambda entry: times.parse(entry["at"]) or job.settings.now)
    history = _one_completion(history, job, where)
    if not history or history[0]["status"] != "pending":
        history.insert(0, {"status": "pending", "at": _created(task, job, where)})
    if history[-1]["status"] != task["status"]:
        at = times.missing(job, where, f"status_history.{len(history)}.at", times.file_time(job))
        history.append({"status": task["status"], "at": at, "historical": True, "recorded_at": times.now(job)})
    task["status_history"] = [
        {"status": entry["status"], "at": entry["at"], "actor": _actor(task, entry, job, where, number),
         **{key: entry[key] for key in ("historical", "recorded_at") if key in entry}}
        for number, entry in enumerate(history)]
    job.notes.change("status-history")


def _one_completion(history: list[dict], job: Job, where: str) -> list[dict]:
    """Return the history with one entry for each run of done entries; a run with several times is a gap."""
    kept: list[dict] = []
    for status, entries in groupby(history, key=lambda entry: entry["status"]):
        run = list(entries)
        found = list(dict.fromkeys(entry["at"] for entry in run))
        if status != "done" or len(found) == 1:
            kept += run[:1] if status == "done" else run
            continue
        at = times.missing(job, where, "completed", [{"value": item, "source": "recorded done time"} for item in found])
        if at and at not in found:
            job.notes.problem("not-a-recorded-done-time", f"{where}: {at}")
        kept.append({**run[0], "at": at})
    return kept


def _created(task: dict, job: Job, where: str) -> str:
    """Return when a task was created."""
    if "created" not in task:
        task["created"] = times.missing(job, where, "created", evidence.when(_about(task, job)))
    return task["created"]


def _about(task: dict, job: Job, near: str = "") -> list[evidence.Statement]:
    """Return what other files say about a task."""
    return job.settings.evidence.about(str(task["id"]), near) if "id" in task else []


def _actor(task: dict, entry: dict, job: Job, where: str, number: int) -> dict[str, str]:
    """Return who made a status change; the claim is evidence of who started the work."""
    holder = evidence.given(task.get("claimed_by"), "claimed_by") if entry["status"] == "in_progress" else []
    return names.actor(job, where, f"status_history.{number}.actor",
                       [*holder, *evidence.who(_about(task, job, str(entry["at"])))])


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
    """Require the reason of a blocked or cancelled task and drop a reason its status does not allow."""
    status = task["status"]
    if status != "blocked" and "blocked_reason" in task:
        job.notes.warn("blocked-reason-dropped", f"{where}: {task.pop('blocked_reason')}")
    required = _REQUIRED.get(status)
    if required and not task.get(required):
        task[required] = job.value(where, required, [
            {"value": item.text[:200], "source": item.source} for item in _about(task, job)])


def _assignee(task: dict, job: Job, where: str) -> None:
    """Give an assignee the one identity record of name, fleet, type, and TUI (P-06, R-FMT-028)."""
    old = task.get("assignee")
    if old is None:
        return
    job.notes.change("assignee-record")
    record = {"kind": "agent", "name": old} if isinstance(old, str) else old
    if record["kind"] == "human":
        task["assignee"] = names.person(record["name"], job)
        return
    given, name = record.get("agent_type"), record.get("name")
    known = given if given in job.settings.known_types else None
    if given in TUI_KINDS:
        job.notes.warn("agent-type-was-a-tui-kind", f"{where}: {given}")
    elif given is not None and known is None:
        name = name or given
        job.notes.warn("agent-type-was-a-name", f"{where}: {given}")
    if name is None:
        name = names.missing(job, where, "assignee.name", evidence.who(_about(task, job)))
    identity = names.identity(name, job, f"{where}.assignee", known) if name else {}
    task["assignee"] = {**identity, **({"tui": given} if given in TUI_KINDS else {}),
                        **{key: record[key] for key in ("requires_human_review",) if key in record}}
