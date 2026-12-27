"""The converters, in the order they are asked about a file."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from .converters import decision_log, event_log, inbox, tasks, wake_log, work_log
from .model import Job


@dataclass(frozen=True)
class Converter:
    """One file kind: whether a path must be this kind, whether content is, and the conversion to new text."""

    kind: str
    claims: Callable[[Path], bool]
    matches: Callable[[Path, object], bool]
    convert: Callable[[Job], str]


CONVERTERS = tuple(Converter(module.KIND, module.claims, module.matches, module.convert)
                   for module in (event_log, wake_log, inbox, work_log, decision_log, tasks))


def claimant(path: Path) -> Converter | None:
    """Return the converter whose files are always at paths like this one, or None."""
    return next((item for item in CONVERTERS if item.claims(path)), None)


def find(path: Path, data: object) -> Converter | None:
    """Return the converter for an old file, or None when no old format matches."""
    return next((item for item in CONVERTERS if item.matches(path, data)), None)
