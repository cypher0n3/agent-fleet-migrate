#!/usr/bin/env python3
"""Tests for the task file converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from support import MigrateCase

MIGRATED = "2026-06-01T08:00:00-04:00"
FIRST, SECOND, THIRD = (f"2026-05-0{day}T08:00:00-04:00" for day in (1, 2, 3))
ALICE = {"name": "alice", "fleet": "harbor", "type": "coder"}
ACTOR = {"status_history.actor": "alice"}


class TasksTest(MigrateCase):
    def task(self, body: str, given: dict[str, object] | None = None, **settings: object) -> tuple[dict, dict]:
        """Convert a file with one task made on the first of May and return the task and the warnings."""
        data, result = self.convert("todos.yaml", self.board(body), given={**ACTOR, **(given or {})}, **settings)
        return data["todos"][0], dict(result.notes.warnings)

    @staticmethod
    def board(body: str, created: str = "    created: '2026-05-01T12:00:00Z'\n") -> str:
        lines = "".join(f"    {line}\n" for line in body.splitlines())
        return f"meta: {{created: '2026-05-01T12:00:00Z'}}\ntodos:\n  - id: a\n    title: A\n{created}{lines}"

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
        created: '2026-05-01T12:00:00Z'
        recorded_at: '2026-05-01T12:00:00Z'
        refs: [{kind: pr, id: '12'}]
""", given=ACTOR)
        self.assertEqual(data["kind"], "agent-fleet-todo")
        self.assertEqual(data["meta"], {"title": "Board", "created": FIRST, "updated": MIGRATED})
        self.assertEqual(data["config"], {"ref_types": ["chore"]})
        parent = data["todos"][0]
        self.assertEqual(parent["subtasks"][0]["refs"], [{"type": "pr", "id": "12"}])
        self.assertEqual((parent["status"], parent["created"]), ("pending", FIRST))
        self.assertEqual(parent["status_history"], [{"status": "pending", "at": FIRST, "actor": ALICE}])
        self.assertEqual(parent["subtasks"][0]["recorded_at"], FIRST)

    def test_done_task_takes_its_completion_time(self) -> None:
        task, warnings = self.task("""status: done
completed: '2026-05-03T12:00:00Z'
status_history:
  - status: in_progress
    at: '2026-05-02T12:00:00Z'""")
        self.assertEqual([(entry["status"], entry["at"]) for entry in task["status_history"]],
                         [("pending", FIRST), ("in_progress", SECOND), ("done", THIRD)])
        self.assertNotIn("completed", task)
        self.assertEqual(warnings, {})

    def test_two_completion_times_are_a_gap(self) -> None:
        body = "status: done\ncompleted: '{}'\nstatus_history:\n  - {{status: done, at: '2026-05-02T12:00:00Z'}}"
        task, _ = self.task(body.format("2026-05-02T12:00:00Z"))
        self.assertEqual([entry["at"] for entry in task["status_history"]], [FIRST, SECOND])
        body = body.format("2026-05-03T12:00:00Z")
        self.assertEqual(self.gaps("todos.yaml", self.board(body))[("task a", "completed")], [SECOND, THIRD])
        for given in (SECOND, THIRD):
            with self.subTest(given=given):
                task, _ = self.task(body, {"completed": given})
                self.assertEqual([(entry["status"], entry["at"]) for entry in task["status_history"]],
                                 [("pending", FIRST), ("done", given)])
        fill = self.fill({}, {str(self.root / "todos.yaml"): {"*": {"completed": FIRST}}})
        self.assertIn(("not-a-recorded-done-time", f"task a: {FIRST}"),
                      self.problems("todos.yaml", self.board(body), fill=fill))

    def test_task_finished_again_keeps_both_times(self) -> None:
        task, _ = self.task("""status: done
completed: '2026-05-03T12:00:00Z'
status_history:
  - {status: done, at: '2026-05-01T12:00:00Z'}
  - {status: in_progress, at: '2026-05-02T12:00:00Z'}""")
        self.assertEqual([entry["status"] for entry in task["status_history"]],
                         ["pending", "done", "in_progress", "done"])
        task, _ = self.task("status: pending\ncompleted: '2026-05-02T12:00:00Z'", {"status_history.at": THIRD})
        self.assertEqual([entry["status"] for entry in task["status_history"]], ["pending", "done", "pending"])

    def test_history_is_put_in_time_order_and_not_repeated(self) -> None:
        task, _ = self.task("""status: done
status_history:
  - {status: done, at: '2026-05-03T12:00:00Z'}
  - {status: pending, at: '2026-05-01T12:00:00Z'}
  - {status: in_progress, at: '2026-05-02T12:00:00Z'}""")
        self.assertEqual([entry["status"] for entry in task["status_history"]], ["pending", "in_progress", "done"])

    def test_what_the_old_file_lacks_is_a_gap(self) -> None:
        text = self.board("status: in_progress\nclaimed_by: alice", created="").replace(
            "meta: {created: '2026-05-01T12:00:00Z'}\n", "")
        self.assertEqual(self.gaps("todos.yaml", text), {
            ("meta", "created"): ["2026-06-01T07:00:00-04:00"], ("task a", "created"): [],
            ("task a", "status_history.1.at"): ["2026-06-01T07:00:00-04:00"],
            ("task a", "status_history.0.actor"): [], ("task a", "status_history.1.actor"): ["alice"]})
        for status, field in (("blocked", "blocked_reason"), ("cancelled", "reason"), ("duplicate", "duplicate_of")):
            self.assertIn(("task a", field), self.gaps("todos.yaml", self.board(f"status: {status}")))

    def test_given_time_is_marked_as_entered_later(self) -> None:
        task, _ = self.task("status: in_progress\nclaimed_by: alice", {"status_history.at": "2026-05-02T12:00:00Z"})
        self.assertEqual(task["status_history"][1], {
            "status": "in_progress", "at": SECOND, "actor": ALICE, "historical": True, "recorded_at": MIGRATED})
        self.assertEqual(task["claim"], {"by": ALICE, "at": SECOND})

    def test_claim_outside_progress_is_dropped(self) -> None:
        task, warnings = self.task("status: pending\nclaimed_by: alice")
        self.assertFalse({"claim", "claimed_by"} & task.keys())
        self.assertIn(("claim-dropped", "task a: alice"), warnings)

    def test_reasons(self) -> None:
        later = {"status_history.at": SECOND}
        task, _ = self.task("status: blocked\nblocked_reason: Waits for b", later)
        self.assertEqual(task["blocked_reason"], "Waits for b")
        self.assertEqual(self.task("status: cancelled", {**later, "reason": "Moot"})[0]["reason"], "Moot")
        task, warnings = self.task("status: pending\nblocked_reason: Old wait")
        self.assertNotIn("blocked_reason", task)
        self.assertIn(("blocked-reason-dropped", "task a: Old wait"), warnings)

    def test_assignees(self) -> None:
        cases = {
            "alice": ALICE,
            "{kind: human, name: Sam Doe}": {"name": "Sam Doe", "fleet": "harbor", "type": "human"},
            "{kind: agent, agent_type: reviewer, requires_human_review: true}": {
                **ALICE, "type": "reviewer", "requires_human_review": True},
            "{kind: agent, name: alice, agent_type: codex}": {**ALICE, "tui": "codex"},
            "{kind: agent, agent_type: bob}": {**ALICE, "name": "bob"},
            "{kind: agent, name: alice, agent_type: reviewer}": {**ALICE, "type": "reviewer"},
            "{kind: agent, name: alice, agent_type: watcher}": {**ALICE, "type": "watcher"},
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(self.task(f"assignee: {text}", {"assignee.name": "alice"})[0]["assignee"], expected)

    def test_unknown_type_never_replaces_the_name(self) -> None:
        text = self.board("assignee: {kind: agent, name: dana, agent_type: pilot}")
        result = self.scan(self.put("todos.yaml", text))[0]
        self.assertEqual((result.state, result.notes.agents), ("gaps", {"dana@harbor"}))
        self.assertIn(("agent-type-was-a-name", "task a: pilot"), result.notes.warnings)
        self.assertIn(b"name: dana", result.after)

    def test_a_role_that_is_a_type_needs_no_answer(self) -> None:
        self.put("fleet-config.yaml", "fleet: harbor\nagents:\n  alice: {role: Lead}\n  bob: {role: admiral}\n"
                 "  carol: {role: watcher}\n  dana: {role: quartermaster}\n  erin: {role: captain}\n")
        fill = self.fill({"erin@harbor": "coder"})
        for name, expected in (("alice", "captain"), ("bob", "admiral"), ("carol", "watcher"), ("dana", None),
                               ("erin", "coder"), ("frank", None)):
            path = self.put("todos.yaml", self.board(f"assignee: {name}"))
            result = next(item for item in self.scan(fill=fill) if item.path == path)
            with self.subTest(name=name):
                self.assertEqual(result.notes.agents, set() if expected else {f"{name}@harbor"})
                self.assertEqual(yaml_lite.loads(result.after.decode("utf-8"))["todos"][0]["assignee"].get("type"),
                                 expected)

    def test_type_outside_the_definitions(self) -> None:
        problems = self.problems("todos.yaml", self.board("assignee: alice"), agent_types=frozenset({"x"}),
                                 fill=self.fill({"alice@harbor": "pilot"}))
        self.assertEqual(problems, [("unknown-agent-type", "alice@harbor: pilot")])
        self.assertIn(("fleet-needed", ""), self.problems(
            "todos.yaml", self.board("assignee: {kind: human, name: Sam Doe}"), fleet=None))
