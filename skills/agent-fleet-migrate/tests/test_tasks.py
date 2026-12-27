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
        self.assertEqual(data["meta"], {
            "title": "Board", "created": "2026-05-01T08:00:00-04:00", "updated": MIGRATED})
        self.assertEqual(data["config"], {"ref_kinds": ["chore"]})
        parent = data["todos"][0]
        self.assertEqual((parent["status"], parent["created"]), ("pending", "2026-05-01T08:00:00-04:00"))
        self.assertEqual(parent["status_history"], [{"status": "pending", "at": "2026-05-01T08:00:00-04:00"}])
        self.assertEqual(parent["subtasks"][0]["recorded_at"], "2026-05-01T08:00:00-04:00")

    def test_done_task_takes_its_completion_time(self) -> None:
        task, warnings = self.task("""status: done
completed: '2026-05-03T12:00:00Z'
status_history:
  - status: in_progress
    at: '2026-05-02T12:00:00Z'""")
        self.assertEqual(task["status_history"], [{"status": "in_progress", "at": "2026-05-02T08:00:00-04:00"},
                                                  {"status": "done", "at": "2026-05-03T08:00:00-04:00"}])
        self.assertNotIn("completed", task)
        self.assertEqual(warnings, {})

    def test_history_is_put_in_time_order_and_not_repeated(self) -> None:
        task, _ = self.task("""status: done
status_history:
  - {status: done, at: '2026-05-03T12:00:00Z'}
  - {status: in_progress, at: '2026-05-02T12:00:00Z'}""")
        self.assertEqual([entry["status"] for entry in task["status_history"]], ["in_progress", "done"])

    def test_status_with_no_known_time(self) -> None:
        task, warnings = self.task("status: in_progress\nclaimed_by: alice")
        self.assertEqual(task["status_history"], [
            {"status": "in_progress", "at": MIGRATED, "historical": True, "recorded_at": MIGRATED}])
        self.assertEqual(task["claim"], {"by": {"name": "alice", "fleet": "harbor", "migrated": True}, "at": MIGRATED})
        self.assertIn(("status-time-unknown", "task a"), warnings)

    def test_claim_outside_progress_is_dropped(self) -> None:
        task, warnings = self.task("status: pending\nclaimed_by: alice")
        self.assertNotIn("claim", task)
        self.assertNotIn("claimed_by", task)
        self.assertIn(("claim-dropped", "task a: alice"), warnings)

    def test_reasons(self) -> None:
        task, _ = self.task("status: blocked\nblocked_reason: Waits for b")
        self.assertEqual(task["blocked_reason"], "Waits for b")
        task, _ = self.task("status: blocked")
        self.assertEqual(task["blocked_reason"], "Not recorded before migration.")
        task, _ = self.task("status: cancelled")
        self.assertEqual(task["reason"], "Not recorded before migration.")
        task, warnings = self.task("status: pending\nblocked_reason: Old wait")
        self.assertNotIn("blocked_reason", task)
        self.assertIn(("blocked-reason-dropped", "task a: Old wait"), warnings)

    def test_assignees(self) -> None:
        cases = {
            "alice": {"name": "alice", "fleet": "harbor", "migrated": True},
            "{kind: human, name: Sam Doe}": {"name": "Sam Doe", "type": "human"},
            "{kind: agent, agent_type: coder, requires_human_review: true}": {
                "type": "coder", "requires_human_review": True},
            "{kind: agent, name: alice, agent_type: codex}": {"name": "alice", "fleet": "harbor", "migrated": True,
                                                              "kind": "codex"},
            "{kind: agent, agent_type: bob}": {"name": "bob", "fleet": "harbor", "migrated": True},
            "{kind: agent, name: alice}": {"name": "alice", "fleet": "harbor", "migrated": True},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.task(f"assignee: {text}")[0]["assignee"], expected)
        warnings = self.task("assignee: {kind: agent, agent_type: bob}")[1]
        self.assertIn(("agent-type-was-a-name", "task a: bob"), warnings)
        task, _ = self.task("assignee: {kind: agent, agent_type: bob}", agent_types=frozenset({"bob"}))
        self.assertEqual(task["assignee"], {"type": "bob"})
        task, _ = self.task("assignee: {kind: agent, name: alice, agent_type: coder}")
        self.assertEqual(task["assignee"], {"name": "alice", "fleet": "harbor", "type": "coder"})
