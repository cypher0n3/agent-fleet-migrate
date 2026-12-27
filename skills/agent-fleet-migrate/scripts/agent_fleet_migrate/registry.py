"""The converters, in the order they are asked about a file."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

from . import yaml_lite
from .converters import (alerts, backends, budget_records, budget_watch, decision_log, deliverer_log, event_log,
                         fleet_config, hang_watch, inbox, monitor_state, pace, policy, saved_message, seats, tasks,
                         wake_log, work_log, work_log_root)
from .model import Job, Output


@dataclass(frozen=True)
class Converter:
    """One file kind: which paths must be this kind, how to parse one, whether content is, and the conversion."""

    kind: str
    claims: Callable[[Path], bool]
    parse: Callable[[str], object]
    matches: Callable[[Path, object], bool]
    convert: Callable[[Job], Output]


CONVERTERS = (*(
    Converter(kind, seats.claims(kind), yaml_lite.loads, seats.matches(kind), seats.convert(kind))
    for kind in (seats.BACKEND_SEATS, seats.TEMP_AGENTS)), *(
    Converter(module.KIND, module.claims, getattr(module, "parse", yaml_lite.loads), module.matches, module.convert)
    for module in (event_log, wake_log, monitor_state, alerts, inbox, saved_message, deliverer_log, budget_watch,
                   budget_records, hang_watch, pace, policy, fleet_config, backends, work_log_root, work_log,
                   decision_log, tasks)))


def claimant(path: Path) -> Converter | None:
    """Return the converter whose files are always at paths like this one, or None."""
    return next((item for item in CONVERTERS if item.claims(path)), None)


def find(path: Path, data: object) -> Converter | None:
    """Return the converter for an old file, or None when no old format matches."""
    return next((item for item in CONVERTERS if item.matches(path, data)), None)
