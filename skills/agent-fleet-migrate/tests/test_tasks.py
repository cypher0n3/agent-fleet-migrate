#!/usr/bin/env python3
"""Tests for the task file converter."""

from __future__ import annotations

from support import MigrateCase

MIGRATED = "2026-06-01T08:00:00-04:00"


class TasksTest(MigrateCase):
    def task(self, body: str, **settings: object) -> tuple[dict, dict]:
        """Convert a file with one task and return the task and the warnings."""
        lines = "".join(f"    {line}\n" for line in body.splitlines())
        data, result = self.convert("todos.yaml", f"todos:\n  - id: a\n{lines}", **settings)
        return data["todos"][0], dict(result.notes.warnings)

    def test_document(self) -> None:
        data, _ = self.convert("todos.yaml", """meta:
  title: Board
  created: '2026-05-01T12:00:00Z'
  updated: '2026-05-02T12:00:00Z'
config:
  ref_kinds: [chore]
todos:
  - title: Parent
    created: '2026-05-01T12:00:00Z'
    subtasks:
      - id: child
        title: Child
        status: pending
        recorded_at: '2026-05-01T12:00:00Z'
""")
        self.assertEqual(data["kind"], "agent-fleet-todo")
        self.assertEqual(data["meta"]["updated"], "2026-05-02T08:00:00-04:00")
        self.assertEqual(data["config"], {"ref_kinds": ["chore"]})
        parent = data["todos"][0]
        self.assertEqual((parent["status"], parent["created"]), ("pending", "2026-05-01T08:00:00-04:00"))
        self.assertNotIn("history", parent)
        self.assertEqual(parent["subtasks"][0]["recorded_at"], "2026-05-01T08:00:00-04:00")

    def test_done_task_takes_its_completion_time(self) -> None:
        task, warnings = self.task("""status: done
completed: '2026-05-03T12:00:00Z'
status_history:
  - status: in_progress
    at: '2026-05-02T12:00:00Z'""")
        self.assertEqual(task["history"], [{"status": "in_progress", "at": "2026-05-02T08:00:00-04:00"},
                                           {"status": "done", "at": "2026-05-03T08:00:00-04:00"}])
        self.assertNotIn("completed", task)
        self.assertNotIn("status_history", task)
        self.assertEqual(warnings, {})

    def test_history_is_put_in_time_order_and_not_repeated(self) -> None:
        task, _ = self.task("""status: done
status_history:
  - {status: done, at: '2026-05-03T12:00:00Z'}
  - {status: in_progress, at: '2026-05-02T12:00:00Z'}""")
        self.assertEqual([entry["status"] for entry in task["history"]], ["in_progress", "done"])

    def test_status_with_no_known_time(self) -> None:
        task, warnings = self.task("status: in_progress\nclaimed_by: alice")
        self.assertEqual(task["history"], [{"status": "in_progress", "at": MIGRATED, "migrated": True}])
        self.assertEqual(task["claim"], {"name": "alice", "fleet": "harbor", "at": MIGRATED})
        self.assertIn(("status-time-unknown", "task a"), warnings)

    def test_claim_outside_progress_is_dropped(self) -> None:
        task, warnings = self.task("status: pending\nclaimed_by: alice")
        self.assertNotIn("claim", task)
        self.assertNotIn("claimed_by", task)
        self.assertEqual(warnings, {("claim-dropped", "task a: alice"): 1})

    def test_reasons(self) -> None:
        task, _ = self.task("status: blocked\nblocked_reason: Waits for b")
        self.assertEqual(task["blocked_reason"], "Waits for b")
        task, _ = self.task("status: blocked")
        self.assertEqual(task["blocked_reason"], "Not recorded before migration.")
        task, _ = self.task("status: cancelled")
        self.assertEqual(task["reason"], "Not recorded before migration.")
        task, warnings = self.task("status: pending\nblocked_reason: Old wait")
        self.assertNotIn("blocked_reason", task)
        self.assertEqual(warnings, {("blocked-reason-dropped", "task a: Old wait"): 1})

    def test_assignees(self) -> None:
        self.assertEqual(self.task("assignee: alice")[0]["assignee"],
                         {"kind": "agent", "name": "alice", "fleet": "harbor"})
        human = {"kind": "human", "name": "Sam Doe"}
        self.assertEqual(self.task("assignee: {kind: human, name: Sam Doe}")[0]["assignee"], human)
        self.assertEqual(self.task("assignee: {kind: agent, agent_type: coder}")[0]["assignee"],
                         {"kind": "agent", "agent_type": "coder"})
        task, warnings = self.task("assignee: {kind: agent, agent_type: codex}")
        self.assertEqual(task["assignee"], {"kind": "agent"})
        self.assertEqual(warnings, {("agent-type-unknown", "task a: codex"): 1})
        task, warnings = self.task("assignee: {kind: agent, agent_type: bob}")
        self.assertEqual(task["assignee"], {"kind": "agent", "name": "bob", "fleet": "harbor"})
        self.assertEqual(warnings, {("agent-type-was-a-name", "task a: bob"): 1})
        task, _ = self.task("assignee: {kind: agent, agent_type: bob}", agent_types=frozenset({"bob"}))
        self.assertEqual(task["assignee"]["agent_type"], "bob")
