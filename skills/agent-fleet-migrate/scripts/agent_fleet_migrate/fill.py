"""Values the old files lack: the fill file that supplies them, and the gaps that it does not cover yet.

The tool never makes up a value that the new format requires. It reports the gap with the places it looked in and
what it found there, and the agent that runs the migration writes the value in the fill file.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from . import yaml_lite

ANY_RECORD = "*"
_NUMBER = re.compile(r"\.\d+(?=\.|$)")
EXAMPLE = """\
fill file example (YAML):
  agents:
    alice@harbor: coder
  files:
    /work/agents/_data/todos.yaml:
      task T-1:
        status_history.0.actor: alice@harbor
        blocked_reason: Waits for the new key
      "*":
        status_history.actor: alice@harbor
"""


class FillError(Exception):
    """A fill file that cannot be used."""


@dataclass
class Fill:
    """The fill file: each agent's type, and values by file, record, and field."""

    agents: dict[str, str] = field(default_factory=dict)
    files: dict[str, dict[str, dict[str, object]]] = field(default_factory=dict)
    used: set[tuple[str, ...]] = field(default_factory=set)

    @classmethod
    def load(cls, path: Path) -> Fill:
        """Read a fill file, refusing one of another shape or with an empty value."""
        try:
            data = yaml_lite.load(path)
        except (OSError, ValueError, yaml_lite.YamlLiteError) as error:
            raise FillError(f"{path}: {error}") from error
        if not isinstance(data, dict) or data.keys() - {"agents", "files"}:
            raise FillError(f"{path}: a fill file holds agents and files, and nothing else")
        fill = cls(data.get("agents") or {}, data.get("files") or {})
        for keys, value in fill.entries():
            if value is None or not str(value):
                raise FillError(f"{path}: {' > '.join(keys)} has no value")
        return fill

    def entries(self) -> list[tuple[tuple[str, ...], object]]:
        """Return every value with its keys."""
        try:
            return [*((("agents", name), kind) for name, kind in self.agents.items()),
                    *((("files", path, record, name), value) for path, items in self.files.items()
                      for record, fields in items.items() for name, value in fields.items())]
        except AttributeError as error:
            raise FillError("a fill file maps each file to records, and each record to fields") from error

    def agent_type(self, address: str) -> str | None:
        """Return the type given for an agent."""
        if address in self.agents:
            self.used.add(("agents", address))
        return self.agents.get(address)

    def value(self, path: Path, record: str, name: str) -> object | None:
        """Return the value given for one field, else the one given for that field in every record of the file."""
        items = self.files.get(str(path), {})
        for key, item in ((record, name), (ANY_RECORD, _NUMBER.sub("", name))):
            if item in items.get(key, {}):
                self.used.add(("files", str(path), key, item))
                return items[key][item]
        return None

    def unused(self) -> list[str]:
        """Return the entries that no gap asked for, which are often misspelled."""
        return [" > ".join(keys) for keys, _ in self.entries() if keys not in self.used]
