#!/usr/bin/env python3
"""Tests for the command line, the file search, and safe writing."""

from __future__ import annotations

import contextlib
import io
import os
import runpy
import stat
import sys
from contextlib import AbstractContextManager
from pathlib import Path
from unittest import mock

from agent_fleet_migrate import cli, formats, safety, yaml_lite
from agent_fleet_migrate.errors import MigrateError
from support import FLEET, MigrateCase

BOARD = """meta: {created: '2026-05-01T12:00:00Z'}
todos:
  - id: a
    title: A
    assignee: alice
    created: '2026-05-01T12:00:00Z'
"""
LOG = "- 2026-05-01T12:00:00Z ACK alice wake=x\n"


class CliTest(MigrateCase):
    def setUp(self) -> None:
        super().setUp()
        self.fleet = self.root / "fleet"
        self.backups = self.root / "backups"
        self.board = self.put("fleet/todos.yaml", BOARD)
        self.log = self.put("fleet/state/event_log.yaml", LOG)
        self.fill_file = self.put("fill.yaml", f"""agents:
  alice@harbor: coder
files:
  {self.board}:
    task a:
      status_history.0.actor: alice
""")
        self.given = ("--fleet", FLEET, "--fill", self.fill_file)

    def apply(self, *more: object) -> tuple[int, dict | None, str]:
        return self.run_cli("apply", "--force", *self.given, "--backup-dir", self.backups, self.fleet, *more)

    def untouched(self) -> None:
        self.assertEqual((self.board.read_text(), self.log.read_text()), (BOARD, LOG))

    def test_plan_reports_and_writes_nothing(self) -> None:
        status, report, _ = self.run_cli("plan", *self.given, self.fleet)
        self.assertEqual((status, report["summary"]), (0, {"files": 2, "old": 2}))
        self.assertEqual([(item["path"], item["kind"], item["state"]) for item in report["files"]],
                         [(str(self.board), "todo", "old"), (str(self.log), "event-log", "old")])
        self.assertNotIn("backup", report)
        self.untouched()

    def test_apply_needs_force(self) -> None:
        status, report, error = self.run_cli("apply", self.fleet)
        self.assertEqual((status, report), (17, None))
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
        self.assertEqual(yaml_lite.load(self.log)["events"][0]["subject"], "alice@harbor")
        self.assertEqual(sorted(path.name for path in self.fleet.iterdir()), ["state", "todos.yaml"])
        self.assertEqual(self.run_cli("check", self.fleet)[:2],
                         (0, {"command": "check", "summary": {"files": 2, "current": 2}, "files": []}))
        self.assertEqual(self.apply()[0], 0)
        self.assertEqual(len(list(self.backups.iterdir())), 1)

    def test_one_problem_stops_the_whole_apply(self) -> None:
        self.put("fleet/decisions.yaml", "a: [\n")
        status, report, error = self.apply()
        self.assertEqual((status, report["summary"]), (1, {"files": 3, "old": 2, "problem": 1}))
        self.assertIn("nothing was written", error)
        self.assertFalse(self.backups.exists())
        self.untouched()

    def test_named_files_of_any_name_are_recognized_by_content(self) -> None:
        board = self.put("fleet/board.yml", BOARD)
        other = self.put("fleet/other.yaml", "a: 1\n")
        report = self.run_cli("plan", "--fleet", FLEET, board, other, board)[1]
        self.assertEqual([(item["kind"], item["state"]) for item in report["files"]],
                         [("todo", "gaps"), ("unknown", "problem")])
        self.assertEqual(self.run_cli("plan", "--fleet", FLEET, self.fleet)[1]["summary"]["files"], 2)

    def test_search_skips_links_and_tool_folders(self) -> None:
        self.put("fleet/.git/todos.yaml", BOARD)
        (self.fleet / "link").mkdir()
        (self.fleet / "link" / "todos.yaml").symlink_to(self.board)
        self.assertEqual(len(self.scan(self.fleet)), 2)

    def test_switches(self) -> None:
        given = "assignee: {kind: agent, name: Al B, agent_type: pilot}"
        self.board.write_text(BOARD.replace("assignee: alice", given))
        self.fill_file.write_text(self.fill_file.read_text().replace("alice@harbor: coder", "alice@harbor: pilot"))
        status, _, error = self.apply("--agent-type", "pilot", "--name", "Al B=al@reef", "--timezone", "Asia/Tokyo")
        self.assertEqual((status, error), (0, ""))
        task = yaml_lite.load(self.board)["todos"][0]
        self.assertEqual((task["created"], task["assignee"]),
                         ("2026-05-01T21:00:00+09:00", {"name": "al", "fleet": "reef", "type": "pilot"}))
        for bad in (("--name", "al"), ("--name", "al=b"), ("--timezone", "No/Where"), ("--timezone", "../x")):
            with self.subTest(bad=bad), contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit):
                self.run_cli("plan", *bad, self.fleet)

    def test_gaps_stop_apply_until_the_fill_file_covers_them(self) -> None:
        self.put("fleet/fleet-config.yaml", "fleet: harbor\nagents:\n  alice: {role: coder, purpose: Builds}\n")
        self.given = ("--fleet", FLEET)
        status, report, error = self.apply()
        self.assertEqual((status, report["summary"]), (10, {"files": 3, "gaps": 1, "old": 2}))
        self.assertIn("--fill", error)
        self.untouched()
        self.assertEqual(self.run_cli("plan", *self.given, self.fleet)[0], 10)
        self.assertEqual(self.run_cli("check", *self.given, self.fleet)[0], 1)
        self.assertEqual(report["agents"], [{
            "address": "alice@harbor", "field": "type", "checked": ["agents map", "agent definitions"],
            "candidates": [{"value": "coder", "source": "agents map role"}],
            "known": {"role": "coder", "purpose": "Builds"}}])
        gap = next(item for item in report["files"] if item["state"] == "gaps")["gaps"][0]
        self.assertEqual((gap["record"], gap["field"], gap["checked"]), (
            "task a", "status_history.0.actor", [str(self.board), "work log", "event log", "inbox"]))

    def test_candidates_come_from_the_fleets_records(self) -> None:
        self.log.write_text("- 2026-05-01T12:00:00Z DELIVERY a sent by bob\n- 2026-05-01T12:00:00Z b by carol\n")
        self.put("fleet/log/2026-05-usnyc/2026-05-01.yaml", "meta: {timezone: America/New_York}\nentries:\n"
                 "  - {id: 1, kind: done, title: Made a, agent: carol, created: '2026-05-01T12:00:01Z'}\n"
                 "  - {id: 2, kind: done, title: Nobody made a, created: '2026-05-01T12:00:01Z'}\n")
        self.put("fleet/bob/_inbox/x.md", "---\nfrom: dave\nsent: noon\n---\nabout a\n")
        self.put("fleet/bob/_inbox/y.md", "---\nfrom: dave\n---\nabout a\n")
        report = self.run_cli("plan", "--fleet", FLEET, self.fleet)[1]
        board = next(item for item in report["files"] if item["path"] == str(self.board))
        self.assertEqual([item["value"] for item in board["gaps"][0]["candidates"]], ["bob", "carol", "dave"])

    def test_bad_fill_files(self) -> None:
        for text, reason in (("- a\n", "holds agents and files"), ("other: {}\n", "holds agents and files"),
                             ("agents: {a@b: ''}\n", "has no value"), ("files: {x: {y: 1}}\n", "maps each file"),
                             ("agents: [\n", "fill.yaml")):
            with self.subTest(text=text):
                self.fill_file.write_text(text)
                status, _, error = self.run_cli("plan", *self.given, self.fleet)
                self.assertEqual(status, 1)
                self.assertIn(reason, error)
        self.fill_file.write_text("agents: {alice@harbor: coder, nobody@harbor: coder}\n")
        self.assertEqual(self.run_cli("plan", *self.given, self.fleet)[1]["fill_unused"], ["agents > nobody@harbor"])

    def test_agent_types_come_from_the_definitions(self) -> None:
        for path in (self.home / ".claude" / "agents").iterdir():
            path.write_text("# Not a definition\n")
        self.assertIn("--agent-sources", self.run_cli("plan", *self.given, self.fleet)[2])
        self.assertEqual(self.run_cli("check", *self.given, self.fleet)[0], 1)
        self.put("types/coder.md", "---\nname: coder\n---\n")
        self.assertEqual(self.run_cli("plan", *self.given, "--agent-sources", self.root / "types", self.fleet)[0], 0)

    def test_missing_path(self) -> None:
        self.assertIn("no such file", self.run_cli("plan", self.root / "nowhere")[2])

    def test_default_backup_folder(self) -> None:
        env = {"XDG_STATE_HOME": str(self.root / "state")}
        report = self.run_cli("apply", "--force", *self.given, self.board, env=env)[1]
        self.assertEqual(Path(report["backup"]).parent, self.root / "state" / "agent-fleet-migrate")
        report = self.run_cli("apply", "--force", *self.given, self.log)[1]
        self.assertEqual(Path(report["backup"]).parent, self.home / ".local" / "state" / "agent-fleet-migrate")

    def test_two_runs_in_one_second_keep_two_backups(self) -> None:
        first = Path(self.apply()[1]["backup"])
        self.assertEqual(self.run_cli("restore", "--force", first)[0], 0)
        self.assertEqual(self.apply()[1]["backup"], f"{first}-1")
        self.assertTrue(first.is_dir())

    def test_backup_failure_writes_nothing(self) -> None:
        self.backups.write_text("in the way")
        status, _, error = self.apply()
        self.assertEqual(status, 1)
        self.assertIn("backup failed", error)
        self.untouched()

    def test_file_changed_during_the_run_is_left_alone(self) -> None:
        results = self.scan(self.log)
        self.log.write_text("[]\n")
        with self.assertRaisesRegex(MigrateError, "nothing was written"):
            safety.backup(results, self.backups)
        self.log.write_text(LOG)
        safety.backup(results, self.root / "second")
        self.log.write_text("[]\n")
        with self.assertRaisesRegex(MigrateError, "putting the files back failed too: nothing was put back"):
            safety.write_all(results, self.root / "second")
        self.assertEqual(self.log.read_text(), "[]\n")

    def test_backup_folder_inside_a_scanned_folder_is_refused(self) -> None:
        self.backups = self.fleet / "backups"
        status, _, error = self.apply()
        self.assertEqual(status, 1)
        self.assertIn("is inside", error)
        self.assertFalse(self.backups.exists())
        self.untouched()

    def failing(self, name: str) -> AbstractContextManager[object]:
        """Return a patch that fails the first replacement of a file of this name."""
        real, left = os.replace, [name]

        def replace(source: str, target: Path) -> None:
            if Path(target).name in left:
                left.clear()
                raise OSError("disk full")
            real(source, target)

        return mock.patch.object(safety.os, "replace", replace)

    def test_failed_write_puts_every_file_back(self) -> None:
        note = self.put("fleet/alice/_inbox/a.md", "---\nfrom: bob\nsent: '2026-05-01T12:00:00Z'\n---\nx\n")
        old = self.put("fleet/fleet-monitor/reef/policy.yaml", "leads: []\n")
        old.parent.chmod(0o750)
        before = {path: path.read_bytes() for path in self.fleet.rglob("*") if path.is_file()}
        with self.failing("todos.yaml"):
            status, report, error = self.apply()
        self.assertEqual((status, report), (1, None))
        self.assertIn("disk full; every file was put back", error)
        self.assertEqual({path: path.read_bytes() for path in self.fleet.rglob("*") if path.is_file()}, before)
        self.assertFalse((self.fleet / "agent-fleet").exists())
        self.assertTrue(note.exists())
        self.assertEqual(self.apply()[0], 0)  # beside the failed run's backup of the same second

    def test_restore_undoes_an_apply(self) -> None:
        self.put("fleet/alice/_inbox/a.md", "---\nfrom: bob\nsent: '2026-05-01T12:00:00Z'\n---\nx\n")
        folder = self.put("fleet/fleet-monitor/reef/policy.yaml", "leads: []\n").parent
        folder.chmod(0o750)
        before = {path: path.read_bytes() for path in self.fleet.rglob("*") if path.is_file()}
        backup = self.apply()[1]["backup"]
        self.assertFalse(folder.exists())
        self.assertEqual(self.run_cli("restore", backup)[0], 17)
        converted = self.board.read_text()
        self.board.write_text("mine: 1\n")
        status, _, error = self.run_cli("restore", backup, "--force")
        self.assertEqual(status, 1)
        self.assertIn(f"changed since the conversion: {self.board}", error)
        self.board.write_text(converted)
        status, report, _ = self.run_cli("restore", backup, "--force")
        self.assertEqual((status, len(report["restored"])), (0, 4))
        self.assertEqual({path: path.read_bytes() for path in self.fleet.rglob("*") if path.is_file()}, before)
        self.assertEqual(stat.S_IMODE(folder.stat().st_mode), 0o750)
        self.assertIn("not a backup", self.run_cli("restore", self.fleet, "--force")[2])

    def test_check_tells_damaged_and_unknown_files_from_current_ones(self) -> None:
        head = "schema: {}\nkind: agent-fleet-{}\n"
        cases = {
            head.format(1, "event-log") + "events: []\n": ("current", []),
            head.format(1, "event-log"): ("problem", ["breaks-format"]),
            head.format(1, "tide-table"): ("problem", ["unknown-kind"]),
            head.format(2, "event-log"): ("problem", ["newer-schema"]),
            head.format("one", "event-log"): ("problem", ["damaged"])}
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.log.write_text(text)
                result = self.scan(self.log)[0]
                self.assertEqual((result.state, [code for code, _ in result.notes.problems]), expected)
        for data in (None, {"schema": 1}, {"schema": 0, "kind": "agent-fleet-todo"}):
            self.assertEqual(formats.standing(data), "old")

    def test_format_errors(self) -> None:
        state = {"at": "2026-05-01T08:00:00-04:00", "next_tick_due": None}
        daemon = {"state": "stopped", "backoff_seconds": -1, "since": state["at"]}
        maps = {key: {} for key in ("captains", "checks", "wakes", "episodes", "degraded", "notifications", "readings",
                                    "notional", "send_exceptions", "grants")}
        maps["notes"] = {"last_shown": {}, "held": [], "recent": []}
        found = formats.errors({
            "schema": 1, "kind": "agent-fleet-monitor-state", "meta": {"created": "noon", "updated": state["at"]},
            "heartbeat": state, "daemon": daemon, "seats": {"a": {"state": True}}, **maps})
        self.assertEqual(found, ["$.meta.created: 'noon' has the wrong form", "$.heartbeat.next_tick_due: not a string",
                                 "$.daemon.backoff_seconds: -1 is below 0", "$.seats.a.state: not a string"])
        self.assertIn("$.quartermaster_captain: a removed field", formats.errors(
            {"schema": 1, "kind": "agent-fleet-policy", "quartermaster_captain": "x"}))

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
