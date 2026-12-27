"""Shared setup for the tests: a scratch folder of synthetic old files, and one run over it.

The test recipe puts scripts/ on the import path.
"""

from __future__ import annotations

import io
import os
import shutil
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from zoneinfo import ZoneInfo

from agent_fleet_migrate import cli, files, formats, model, yaml_lite
from agent_fleet_migrate.converters import inbox
from agent_fleet_migrate.fill import Fill
from agent_fleet_migrate.result import Result

NOW = datetime(2026, 6, 1, 12, 0, 0, tzinfo=timezone.utc)
ZONE = "America/New_York"
FLEET = "harbor"
TYPES = frozenset({"coder", "reviewer"})
AGENTS = {f"{name}@harbor": "coder" for name in ("alice", "bob", "carol")}


class MigrateCase(unittest.TestCase):
    """A test with its own folder, holding only what the test writes."""

    def setUp(self) -> None:
        self.root = Path(tempfile.mkdtemp()).resolve()
        self.addCleanup(shutil.rmtree, self.root)
        self.home = self.root / "home"
        for name in TYPES:
            self.put(f"home/.claude/agents/{name}.md", "---\nname: x\n---\n")

    def put(self, name: str, text: str) -> Path:
        """Write text to a file under the test's folder, last changed one hour before NOW."""
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text, encoding="utf-8", newline="")
        os.utime(path, (NOW.timestamp() - 3600,) * 2)
        return path

    def scan(self, *paths: Path, fleet: str | None = FLEET, **settings: object) -> list[Result]:
        """Return the conversions of paths, or of the whole folder."""
        given = {"agent_types": TYPES, "config_home": self.root / "config", **settings}
        chosen = model.Settings(ZoneInfo(ZONE), NOW, fleet, **given)
        return files.scan(list(paths) or [self.root], chosen)

    def convert(self, name: str, text: str, *, given: dict[str, object] | None = None,
                **settings: object) -> tuple[dict, Result]:
        """Convert one file that must succeed, with values for its gaps, and return the new data, which is current."""
        path = self.put(name, text)
        fill = Fill(AGENTS, {str(path): {"*": given or {}}})
        result = self.scan(path, fill=fill, **settings)[0]
        self.assertEqual(result.notes.gaps, [])
        self.assertEqual((result.state, dict(result.notes.problems)), ("old", {}))
        text = result.after.decode("utf-8")
        data = inbox.split(text)[0] if text.startswith("---") else yaml_lite.loads(text)
        self.assertIsNone(formats.standing(data))
        self.assertEqual(list(data)[:2], ["schema", "kind"])
        return data, result

    @staticmethod
    def fill(agents: dict[str, str], files_given: dict[str, dict] | None = None) -> Fill:
        """Return a fill file's content."""
        return Fill(agents, files_given or {})

    def gaps(self, name: str, text: str, **settings: object) -> dict[tuple[str, str], list[object]]:
        """Return the gaps of one file, each with the values of its candidates."""
        result = self.scan(self.put(name, text), **settings)[0]
        self.assertEqual(result.state, "gaps")
        return {(gap["record"], gap["field"]): [item["value"] for item in gap["candidates"]]
                for gap in result.notes.gaps}

    def problems(self, name: str, text: str, **settings: object) -> list[tuple[str, str]]:
        """Return the problems of one file that must not convert."""
        result = self.scan(self.put(name, text), **settings)[0]
        self.assertEqual(result.state, "problem")
        return list(result.notes.problems)

    def run_cli(self, *argv: object, env: dict[str, str] | None = None) -> tuple[int, dict | None, str]:
        """Run the command line and return its status, its report, and its error text."""
        out, err = io.StringIO(), io.StringIO()
        status = cli.main([str(arg) for arg in argv], cli.Io(out, err, env or {}, NOW, self.home))
        return status, yaml_lite.loads(out.getvalue()), err.getvalue()
