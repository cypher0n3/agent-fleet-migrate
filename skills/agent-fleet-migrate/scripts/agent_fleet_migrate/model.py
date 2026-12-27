"""What a converter reads and returns."""

from __future__ import annotations

from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from pathlib import Path

SCHEMA = 1
KIND_PREFIX = "agent-fleet-"
# The agent definitions the suite ships; --agent-type adds to them (R-FMT-028, R-FMT-034).
AGENT_TYPES = frozenset({
    "architect", "coder", "docs-writer", "feature-author", "investigator", "planner", "researcher", "reviewer",
    "reviewer-go", "spec-author", "test-runner"})


@dataclass
class Notes:
    """Counted changes, warnings, and problems of one file, each a code and the thing it is about."""

    changes: Counter[tuple[str, str]] = field(default_factory=Counter)
    warnings: Counter[tuple[str, str]] = field(default_factory=Counter)
    problems: Counter[tuple[str, str]] = field(default_factory=Counter)

    def change(self, code: str, subject: str = "") -> None:
        """Record something the new file says differently."""
        self.changes[(code, subject)] += 1

    def warn(self, code: str, subject: str = "") -> None:
        """Record something a person should look at after the conversion."""
        self.warnings[(code, subject)] += 1

    def problem(self, code: str, subject: str = "") -> None:
        """Record something that stops this file from being converted."""
        self.problems[(code, subject)] += 1


def records(counter: Counter[tuple[str, str]]) -> list[dict[str, object]]:
    """Return counted notes as records for the report."""
    return [{"code": code, **({"subject": subject} if subject else {}), "count": count}
            for (code, subject), count in counter.items()]


@dataclass(frozen=True)
class Settings:
    """What the caller said, the same for every file."""

    zone: tzinfo | None  # None is the host's own zone, with the offset it had at each time
    now: datetime
    fleet: str | None = None
    names: Mapping[str, str] = field(default_factory=dict)
    agent_types: frozenset[str] = AGENT_TYPES


@dataclass(frozen=True)
class Source:
    """One old file: its path, text, parsed YAML when it is YAML, and modification time."""

    path: Path
    text: str
    data: object
    modified: float


@dataclass
class Job:
    """One conversion: the file, the caller's settings, the notes, and the message ids already taken."""

    source: Source
    settings: Settings
    notes: Notes = field(default_factory=Notes)
    taken_ids: set[str] = field(default_factory=set)

    def new_id(self, base: str) -> str:
        """Return base, with a number from 2 up when another item already has it (R-FMT-035)."""
        number, found = 1, base
        while found in self.taken_ids:
            number += 1
            found = f"{base}-{number}"
        self.taken_ids.add(found)
        return found


@dataclass(frozen=True)
class Output:
    """What one old file becomes: new text, where it belongs, and other old files whose content it now holds."""

    text: str
    path: Path
    absorbs: tuple[Path, ...] = ()


def header(name: str) -> dict[str, object]:
    """Return the two fields every new file begins with (R-FMT-025)."""
    return {"schema": SCHEMA, "kind": KIND_PREFIX + name}


def is_current(data: object) -> bool:
    """Return whether data names a schema and an agent-fleet kind; its shape is never consulted (R-COMPAT-004)."""
    if not isinstance(data, dict):
        return False
    kind, schema = data.get("kind"), data.get("schema")
    if not isinstance(schema, int) or isinstance(schema, bool) or schema < SCHEMA:
        return False
    return isinstance(kind, str) and kind.startswith(KIND_PREFIX)
