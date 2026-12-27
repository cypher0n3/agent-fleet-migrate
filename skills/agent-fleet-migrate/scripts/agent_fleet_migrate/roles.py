"""The role names used before captain and quartermaster (R-ARMADA-011)."""

from __future__ import annotations

from . import documents
from .model import Job

_KEYS = {
    "lead": "captain", "leads": "captains", "lead_anchor": "captain_anchor", "coordinator": "quartermaster",
    "coordinator_inbox": "quartermaster_inbox", "coordinator_lead": "quartermaster_captain",
    "coordinator_captain": "quartermaster_captain", "missing_lead_refire_hours": "missing_captain_refire_hours"}
_ROLES = {"lead": "captain", "coordinator": "quartermaster"}


def rename(record: object, job: Job) -> None:
    """Rename one mapping's old role keys and its role value in place; a key given in both forms is a problem."""
    if not isinstance(record, dict):
        return
    for old, new in _KEYS.items():
        if old not in record:
            continue
        if new in record:
            job.notes.problem("old-and-new-key", f"{old} and {new}")
            continue
        documents.renamed(record, old, new)
        job.notes.change("role-name", f"{old} to {new}")
    role = record.get("role")
    if isinstance(role, str) and role.casefold() in _ROLES:
        record["role"] = _ROLES[role.casefold()]
        job.notes.change("role-name", f"{role} to {record['role']}")


def rename_each(records: object, job: Job) -> None:
    """Rename inside every mapping of a list or a mapping of mappings."""
    for record in records.values() if isinstance(records, dict) else records or []:
        rename(record, job)
