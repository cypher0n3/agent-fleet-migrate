"""Changing loaded YAML mappings while keeping the comments they were read with."""

from __future__ import annotations

from dataclasses import replace

from . import yaml_lite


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


def renamed(mapping: dict, old: str, new: str) -> None:
    """Rename a key in place, keeping its position and its comments, when it is present."""
    entry = getattr(mapping, "yaml_entries", {}).get(old)
    refill(mapping, {new if key == old else key: value for key, value in mapping.items()})
    if entry and isinstance(mapping, yaml_lite.CommentedMap):
        mapping.yaml_entries[new] = replace(entry, key_text=None)
