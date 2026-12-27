"""What a converter reads and returns."""

from __future__ import annotations

from collections import Counter
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from datetime import datetime, tzinfo
from pathlib import Path

from .evidence import ROLE_TYPES, SOURCES, Evidence
from .fill import Fill
from .formats import KIND_PREFIX, SCHEMA


@dataclass
class Notes:
    """Counted changes, warnings, and problems of one file, each a code and the thing it is about."""

    changes: Counter[tuple[str, str]] = field(default_factory=Counter)
    warnings: Counter[tuple[str, str]] = field(default_factory=Counter)
    problems: Counter[tuple[str, str]] = field(default_factory=Counter)
    gaps: list[dict[str, object]] = field(default_factory=list)
    agents: set[str] = field(default_factory=set)  # agents whose type is not known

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
    agent_types: frozenset[str] = frozenset()
    fill: Fill = field(default_factory=Fill)
    evidence: Evidence = field(default_factory=Evidence)
    config_home: Path | None = None  # holds the policies of the fleets whose policy is not among the scanned files

    @property
    def known_types(self) -> frozenset[str]:
        """The types an agent can have: the defined ones and the built-in ones."""
        return self.agent_types | ROLE_TYPES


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
    zone: tzinfo | None = field(init=False)  # of the times it writes; a work log has its own

    def __post_init__(self) -> None:
        self.zone = self.settings.zone

    def value(self, record: str, name: str, candidates: Iterable[dict] = (),
              checked: tuple[str, ...] = SOURCES) -> str | None:
        """Return the fill file's value for a field that the old file lacks, or record the gap and return None."""
        found = self.settings.fill.value(self.source.path, record, name)
        if found is None:
            self.notes.gaps.append({"record": record, "field": name, "checked": [str(self.source.path), *checked],
                                    "candidates": list(candidates)})
            return None
        self.notes.change("filled", name)
        return str(found)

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
    absorbs: Mapping[Path, bytes] = field(default_factory=dict)


def header(name: str) -> dict[str, object]:
    """Return the two fields every new file begins with (R-FMT-025)."""
    return {"schema": SCHEMA, "kind": KIND_PREFIX + name}
