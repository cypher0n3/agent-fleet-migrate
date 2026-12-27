"""One file of the scan."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .model import Notes


@dataclass
class Result:
    """One file: its kind, state, notes, both contents, where it goes, and the other files it takes in."""

    path: Path
    kind: str
    state: str  # old, current, unused, gaps, or problem; converted after a write
    notes: Notes = field(default_factory=Notes)
    before: bytes = b""
    after: bytes = b""
    target: Path = Path()
    absorbs: dict[Path, bytes] = field(default_factory=dict)

    def fail(self, code: str, subject: str = "") -> None:
        """Record why this file cannot be converted."""
        self.notes.problem(code, subject)
        self.state = "problem"

    def originals(self) -> dict[Path, bytes]:
        """Return every old file that the new one replaces, with its content when it was read."""
        return {self.path: self.before, **self.absorbs}
