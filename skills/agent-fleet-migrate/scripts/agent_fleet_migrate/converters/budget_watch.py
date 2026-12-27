"""The budget watch file, which holds each pool's last sample and its alerts (P-09, P-11)."""

from __future__ import annotations

import re
from pathlib import Path

from .. import budget_state, documents, names, old_log, times, yaml_lite
from ..model import Job, Output, header
from ..watch_windows import Windows

KIND = "budget-watch"
# Old drift states and their new names; a length that differs from the expected one is a mismatch.
_DRIFTS = {"moved": "moved", "length": "mismatch"}
_FAILED = re.compile(r"error-(\d+)")
_OUTCOMES = frozenset({"delivered", "queued", "missing", "blocked"})


def claims(path: Path) -> bool:
    """Return whether path is the budget watch file."""
    return path.name == "budget-watch.yaml"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a budget watch file."""
    return claims(path) and isinstance(data, dict) and isinstance(data.get("pools"), dict)


def convert(job: Job) -> Output:
    """Return the new budget watch file."""
    data = job.source.data
    folders = job.source.path.parent.parent.glob("fleet-monitor/*")
    lines = sorted((line for folder in folders for line in old_log.read(folder, job)), key=lambda line: line.at)
    ended, windows = budget_state.last_windows(lines, job), Windows(lines, job)
    for name, pool in data["pools"].items():
        where = f"pool {name}"
        sample = pool.get("last_sample")
        if sample:
            times.convert_field(sample, "read_at", job, where)
            window = {**_window(sample["window"], job, where), "read_at": sample["read_at"]}
            sample["window"] = windows.complete(window, name, where)
        pool["last_window"] = ended.get(name)
        for key, alert in pool.get("book", {}).items():
            at = windows.judged(alert["kind"], name, alert["day"], alert["text"].partition("\n")[0])
            _alert(alert, job, where)
            alert["window"] = windows.complete(alert["window"], name, f"{where} alert {key}", at)
        if "amount_markers" in pool:
            pool["amount_markers"] = [_marker(key, marker, windows, name)
                                      for key, marker in pool["amount_markers"].items()]
    return Output(yaml_lite.dumps(documents.with_first(data, header(KIND))), job.source.path)


def _window(text: str, job: Job, where: str) -> dict[str, object]:
    """Return a window as its own fields; old alerts joined the reading's time or a drift state to it."""
    parts = text.split("|")
    drift = {"drift": _DRIFTS[parts.pop(0)]} if parts[0] in _DRIFTS else {}
    stamps = [times.convert(part, job, f"{where}.window") for part in parts]
    job.notes.change("window-fields")
    if len(stamps) == 1:
        return {"read_at": stamps[0]}
    start, resets, *read = stamps
    return {"start": start, "resets": resets, **({"read_at": read[0]} if read else {}), **drift}


def _marker(key: str, marker: dict, windows: Windows, pool: str) -> dict[str, object]:
    """Return a sent-once marker as a record, with the fields that its old key joined: kind, window, scope, line."""
    kind, _, rest = key.partition("|")
    window, scope, line = rest.rsplit("|", 2)
    where, at = f"pool {pool} marker {key}", windows.judged(kind, pool, marker["day"])
    job = windows.job
    job.notes.change("marker-record")
    return {"type": kind, "scope": scope, "line": None if line == "None" else float(line), "day": marker["day"],
            **{name: windows.complete(_window(text, job, where), pool, where, at)
               for name, text in (("window", marker["window"]), ("alert_window", window))}}


def _alert(alert: dict, job: Job, where: str) -> None:
    documents.renamed(alert, "kind", "type")
    alert["window"] = _window(alert["window"], job, where)
    outcomes = alert.pop("outcomes")
    told = [*alert["recipients"], *(name for name in outcomes if name not in alert["recipients"])]
    alert["recipients"] = [{"recipient": names.address(name, job, where), **_outcome(outcomes.get(name))}
                           for name in told]
    if "workers" in alert:
        alert["workers"] = [{"recipient": names.address(name, job, where)} for name in alert["workers"]]
    reached = "delivered" in outcomes.values()
    alert["state"] = "delivered" if alert.pop("complete") else "partly_delivered" if reached else "pending"
    alert["steps_done"] = [step for step in ("logged", "inbox") if alert.pop(step)]
    job.notes.change("alert-delivery-record")


def _outcome(text: str | None) -> dict[str, object]:
    """Return an old outcome as its code and exit code; a recipient not tried yet has neither."""
    if text is None:
        return {"outcome": None, "exit_code": None}
    if text in _OUTCOMES:
        return {"outcome": text, "exit_code": None}
    failed = _FAILED.fullmatch(text)
    return {"outcome": "error", "exit_code": int(failed[1]) if failed else None}
