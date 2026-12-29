"""Changing loaded YAML mappings while keeping the comments they were read with."""

from __future__ import annotations

from dataclasses import replace

from . import yaml_lite
from .model import Job
from .yaml_lite.nodes import Entry


def with_first(mapping: dict, first: dict[str, object]) -> dict:
    """Put first's keys at the start of mapping, in place, and return it."""
    rest = {key: value for key, value in mapping.items() if key not in first}
    return refill(mapping, {**first, **rest})


def refill(mapping: dict, items: dict[str, object]) -> dict:
    """Replace mapping's items in place, keeping the comments of the keys that stay."""
    entries = dict(getattr(mapping, "yaml_entries", {}))
    mapping.clear()
    mapping.update(items)
    if isinstance(mapping, yaml_lite.CommentedMap):
        mapping.yaml_entries.update({key: entry for key, entry in entries.items() if key in items})
    return mapping


def renamed(mapping: dict, old: str, new: str, job: Job) -> None:
    """Rename a key in place, when it is present, keeping its position and its comments.

    When both keys are present, the old one goes if they say the same; otherwise it is a problem and both stay.
    """
    if old not in mapping:
        return
    if new in mapping and mapping[old] != mapping[new]:
        job.notes.problem("rename-conflict", f"{old}: {mapping[old]}, {new}: {mapping[new]}")
        return
    entries = getattr(mapping, "yaml_entries", {})
    entry = _joined(entries.get(old), entries.get(new))
    if new in mapping:
        refill(mapping, {key: value for key, value in mapping.items() if key != old})
    else:
        refill(mapping, {new if key == old else key: value for key, value in mapping.items()})
    if entry and isinstance(mapping, yaml_lite.CommentedMap):
        mapping.yaml_entries[new] = entry
    job.notes.change("field-renamed", f"{old} to {new}")


def _joined(old: Entry | None, new: Entry | None) -> Entry | None:
    """Return the entry of a renamed key with the comments of both keys."""
    if old is None or new is None:
        return replace(old, key_text=None) if old else new
    trailing = new.trailing if old.trailing.strip() in new.trailing else new.trailing + old.trailing
    return replace(new, before=[*old.before, *new.before], trailing=trailing)
