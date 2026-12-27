#!/usr/bin/env python3
"""Tests for the command line, the file search, and safe writing."""

from __future__ import annotations

import contextlib
import io
import os
import runpy
import stat
import sys
from pathlib import Path
from unittest import mock

from agent_fleet_migrate import cli, files, yaml_lite
from support import FLEET, MigrateCase

BOARD = "todos:\n  - id: a\n    assignee: alice\n"
LOG = "- 2026-05-01T12:00:00Z ACK alice wake=x\n"


class CliTest(MigrateCase):
    def setUp(self) -> None:
        super().setUp()
        self.fleet = self.root / "fleet"
        self.backups = self.root / "backups"
        self.board = self.put("fleet/todos.yaml", BOARD)
        self.log = self.put("fleet/state/event_log.yaml", LOG)

    def apply(self, *more: object) -> tuple[int, dict | None, str]:
        return self.run_cli("apply", "--force", "--fleet", FLEET, "--backup-dir", self.backups, self.fleet, *more)

    def untouched(self) -> None:
        self.assertEqual((self.board.read_text(), self.log.read_text()), (BOARD, LOG))

    def test_plan_reports_and_writes_nothing(self) -> None:
        status, report, _ = self.run_cli("plan", "--fleet", FLEET, self.fleet)
        self.assertEqual((status, report["summary"]), (0, {"files": 2, "old": 2}))
        self.assertEqual([(item["path"], item["kind"], item["state"]) for item in report["files"]],
                         [(str(self.board), "todo", "old"), (str(self.log), "event-log", "old")])
        self.assertNotIn("backup", report)
        self.untouched()

    def test_apply_needs_force(self) -> None:
        status, report, error = self.run_cli("apply", self.fleet)
        self.assertEqual((status, report), (2, None))
        self.assertIn("--force", error)
        self.untouched()

    def test_apply_backs_up_converts_and_then_finds_nothing_old(self) -> None:
        self.board.chmod(0o640)
        self.assertEqual(self.run_cli("check", "--fleet", FLEET, self.fleet)[0], 1)
        status, report, _ = self.apply()
        self.assertEqual((status, report["summary"]), (0, {"files": 2, "converted": 2}))
        saved = Path(report["backup"])
        self.assertEqual(saved.parent, self.backups)
        self.assertEqual((saved / self.board.relative_to("/")).read_text(), BOARD)
        self.assertEqual((saved / self.log.relative_to("/")).read_text(), LOG)
        self.assertEqual(stat.S_IMODE(self.board.stat().st_mode), 0o640)
        self.assertEqual(yaml_lite.load(self.log)["events"][0]["agent"], "alice@harbor")
        self.assertEqual(sorted(path.name for path in self.fleet.iterdir()), ["state", "todos.yaml"])
        self.assertEqual(self.run_cli("check", self.fleet)[:2],
                         (0, {"command": "check", "summary": {"files": 2, "current": 2}, "files": []}))
        self.assertEqual(self.apply()[0], 0)
        self.assertEqual(len(list(self.backups.iterdir())), 1)

    def test_one_problem_stops_the_whole_apply(self) -> None:
        broken = self.put("fleet/decisions.yaml", "a: [\n")
        status, report, error = self.apply()
        self.assertEqual((status, report["summary"]), (1, {"files": 3, "old": 2, "problem": 1}))
        self.assertIn("nothing was written", error)
        self.assertFalse(self.backups.exists())
        self.untouched()
        self.assertEqual(self.run_cli("plan", "--fleet", FLEET, broken)[0], 1)

    def test_named_files_of_any_name_are_recognized_by_content(self) -> None:
        board = self.put("fleet/board.yml", BOARD)
        other = self.put("fleet/other.yaml", "a: 1\n")
        report = self.run_cli("plan", "--fleet", FLEET, board, other, board)[1]
        self.assertEqual([(item["kind"], item["state"]) for item in report["files"]],
                         [("todo", "old"), ("unknown", "problem")])
        self.assertEqual(self.run_cli("plan", "--fleet", FLEET, self.fleet)[1]["summary"]["files"], 2)

    def test_search_skips_links_and_tool_folders(self) -> None:
        self.put("fleet/.git/todos.yaml", BOARD)
        (self.fleet / "link").mkdir()
        (self.fleet / "link" / "todos.yaml").symlink_to(self.board)
        self.assertEqual(len(self.scan(self.fleet)), 2)

    def test_switches(self) -> None:
        self.board.write_text("todos:\n  - id: a\n    created: '2026-05-01T12:00:00Z'\n"
                              "    assignee: {kind: agent, agent_type: pilot}\n  - id: b\n    assignee: Al B\n")
        status, _, error = self.apply("--agent-type", "pilot", "--name", "Al B=al@reef", "--timezone", "Asia/Tokyo")
        self.assertEqual((status, error), (0, ""))
        first, second = yaml_lite.load(self.board)["todos"]
        self.assertEqual((first["created"], first["assignee"]["agent_type"]), ("2026-05-01T21:00:00+09:00", "pilot"))
        self.assertEqual(second["assignee"], {"kind": "agent", "name": "al", "fleet": "reef"})
        for bad in (("--name", "al"), ("--name", "al=b"), ("--timezone", "No/Where"), ("--timezone", "../x")):
            with self.subTest(bad=bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_cli("plan", *bad, self.fleet)

    def test_missing_path(self) -> None:
        self.assertIn("no such file", self.run_cli("plan", self.root / "nowhere")[2])

    def test_default_backup_folder(self) -> None:
        env = {"XDG_STATE_HOME": str(self.root / "state")}
        report = self.run_cli("apply", "--force", "--fleet", FLEET, self.board, env=env)[1]
        self.assertEqual(Path(report["backup"]).parent, self.root / "state" / "agent-fleet-migrate")
        with mock.patch.object(Path, "home", return_value=self.root):
            report = self.run_cli("apply", "--force", "--fleet", FLEET, self.log)[1]
        self.assertEqual(Path(report["backup"]).parent, self.root / ".local" / "state" / "agent-fleet-migrate")

    def test_backup_failure_writes_nothing(self) -> None:
        self.backups.write_text("in the way")
        status, _, error = self.apply()
        self.assertEqual(status, 1)
        self.assertIn("backup failed", error)
        self.untouched()

    def test_file_changed_during_the_run_is_left_alone(self) -> None:
        results = self.scan(self.board)
        self.board.write_text("todos: []\n")
        with self.assertRaisesRegex(files.MigrateError, "nothing was written"):
            files.backup(results, self.backups)
        with self.assertRaisesRegex(files.MigrateError, "not written"):
            files.write(results[0])
        self.assertEqual(self.board.read_text(), "todos: []\n")

    def test_failed_write_keeps_the_old_file_and_goes_on(self) -> None:
        real = os.replace

        def replace(source: str, target: Path) -> None:
            if Path(target) == self.log:
                raise OSError("disk full")
            real(source, target)

        with mock.patch.object(files.os, "replace", replace):
            status, report, error = self.apply()
        self.assertEqual((status, report["summary"]), (1, {"files": 2, "converted": 1, "old": 1}))
        self.assertIn("disk full", error)
        self.assertEqual(self.log.read_text(), LOG)
        self.assertEqual([path.name for path in self.log.parent.iterdir()], ["event_log.yaml"])

    def test_unreadable_text(self) -> None:
        self.board.write_bytes(b"\xff\xfe")
        self.assertEqual(self.scan(self.board)[0].state, "problem")

    def test_script(self) -> None:
        script = Path(cli.__file__).resolve().parents[1] / "migrate.py"
        out = io.StringIO()
        with mock.patch.object(sys, "argv", ["migrate", "check", str(self.root / "fleet")]), \
                contextlib.redirect_stdout(out), self.assertRaises(SystemExit) as caught:
            runpy.run_path(str(script), run_name="__main__")
        self.assertEqual(caught.exception.code, 1)
        self.assertEqual(yaml_lite.loads(out.getvalue())["command"], "check")
        runpy.run_path(str(script), run_name="other")
