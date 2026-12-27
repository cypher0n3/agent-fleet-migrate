#!/usr/bin/env python3
"""Tests for the inbox converter."""

from __future__ import annotations

from agent_fleet_migrate import files
from agent_fleet_migrate.converters import inbox
from support import MigrateCase

BOX = "agents/alice/_inbox"
OLD = '---\nfrom: "bob@reef"\nto: "alice"\nsent: "2026-05-01T12:00:00Z"\nsubject: "Hello: you"\n---\n\nBody\n---\nend'
FILE_TIME = "2026-06-01T07:00:00-04:00"


class InboxTest(MigrateCase):
    def message(self, name: str, text: str, **settings: object) -> tuple[dict, str, files.Result]:
        """Convert one message, check that its file is named for its id, and return its fields, body, and result."""
        front, result = self.convert(name, text, **settings)
        self.assertEqual(result.target, result.path.with_name(f"{front['id']}.md"))
        return front, inbox.split(result.after.decode("utf-8"))[1], result

    def test_message(self) -> None:
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=newline):
                front, body, _ = self.message(f"{BOX}/a.md", OLD.replace("\n", newline))
                self.assertEqual(front, {
                    "schema": 1, "kind": "agent-fleet-message", "message_kind": "message",
                    "id": "20260501T080000-0400-bob-alice",
                    "from": "bob@reef", "to": "alice@harbor", "sent": "2026-05-01T08:00:00-04:00",
                    "subject": "Hello: you"})
                self.assertEqual(body, f"{newline}Body{newline}---{newline}end")

    def test_missing_fields_come_from_the_folder_and_file(self) -> None:
        front, _, result = self.message("agents/+docks/_inbox/read/a.md", "---\nfrom: bob\ncolor: red\n---\nx\n")
        self.assertEqual((front["to"], front["sent"]), ("docks@harbor", FILE_TIME))
        self.assertEqual(set(result.notes.warnings), {("sent-from-file-time", ""), ("field-dropped", "color")})

    def test_wake_file(self) -> None:
        text = "WAKE: work-pending, blocked:bob\nx\n"
        front, body, _ = self.message(f"{BOX}/20260501T120000Z-ab12-wake.md", text)
        self.assertEqual(front, {
            "schema": 1, "kind": "agent-fleet-message", "message_kind": "wake",
            "id": "20260501T120000Z-ab12", "from": "fleet-monitor@harbor",
            "to": "alice@harbor", "sent": "2026-05-01T08:00:00-04:00", "expires": "2026-05-01T09:00:00-04:00",
            "reasons": [{"code": "work_pending"}, {"code": "blocked", "subject": "bob"}], "state": "unread"})
        self.assertEqual(body, text)
        front, _, _ = self.message(f"{BOX}/read/odd-wake.md", "Wake up\n")
        self.assertEqual((front["sent"], front["reasons"], front["state"]), (FILE_TIME, [], "read"))

    def test_old_file_names(self) -> None:
        front, _, _ = self.message(f"{BOX}/2026-05-01-Bob-two-the-plan.md", "x\n",
                                   names={"bob": "bob@reef", "Bob-two": "bob-two@reef"})
        self.assertEqual((front["from"], front["subject"], front["sent"]),
                         ("bob-two@reef", "the-plan", "2026-04-30T20:00:00-04:00"))
        front, _, _ = self.message(f"{BOX}/20260501T1200Z-carol.md", "x\n")
        self.assertEqual((front["from"], front["sent"]), ("carol@harbor", "2026-05-01T08:00:00-04:00"))
        self.assertNotIn("subject", front)
        front, _, _ = self.message(f"{BOX}/2026-99-01-carol.md", "x\n")
        self.assertEqual(front["sent"], FILE_TIME)

    def test_problems(self) -> None:
        self.assertEqual(self.problems(f"{BOX}/hello.md", "x\n")[0], ("sender-unknown", ""))
        for text in ("---\nfrom: [\n---\nx\n", "---\n- a\n---\nx\n", "---\nfrom: a\n"):
            with self.subTest(text=text):
                self.assertEqual(self.problems(f"{BOX}/2026-05-01-bob-x.md", text), [("unreadable-front-matter", "")])
        self.assertIn(("unreadable-time", "sent: noon"),
                      self.problems(f"{BOX}/b.md", "---\nfrom: bob\nsent: noon\n---\n"))

    def test_ids_are_unique_across_messages_old_and_current(self) -> None:
        _, _, first = self.message(f"{BOX}/a.md", OLD)
        first.path.unlink()
        self.put(f"{BOX}/{first.target.name}", first.after.decode("utf-8"))
        self.put(f"{BOX}/b.md", OLD)
        self.put("agents/dave/_inbox/c.md", OLD)
        results = self.scan()
        self.assertEqual([result.state for result in results], ["current", "old", "old"])
        self.assertEqual([result.target.stem for result in results[1:]],
                         ["20260501T080000-0400-bob-alice-2", "20260501T080000-0400-bob-alice-3"])

    def test_other_files_are_not_messages(self) -> None:
        for name in (f"{BOX}/.hidden.md", f"{BOX}/notes.txt", f"{BOX}/handoff.yaml", "agents/alice/notes.md"):
            self.put(name, "x")
        self.assertEqual(self.scan(), [])


class AlertTest(MigrateCase):
    def test_open_alert(self) -> None:
        data, result = self.convert(f"{BOX}/budget_STOP_1f_20260501T120000Z.md", "Key: budget:STOP:1f\nToo fast\n")
        opened = "2026-05-01T08:00:00-04:00"
        self.assertEqual(data, {
            "schema": 1, "kind": "agent-fleet-message", "message_kind": "alert",
            "id": "20260501T080000-0400", "key": "budget:STOP:1f",
            "class": "budget", "state": "open", "opened_at": opened, "closed_at": None,
            "from": "fleet-monitor@harbor", "to": "alice@harbor"})
        self.assertEqual(inbox.split(result.after.decode("utf-8"))[1], "Too fast\n")
        self.assertEqual(result.target.name, "20260501T080000-0400.md")
        self.put(f"{BOX}/{result.target.name}", result.after.decode("utf-8"))
        result.path.unlink()
        self.assertEqual([item.state for item in self.scan()], ["current"])

    def test_closed_alert(self) -> None:
        name = f"{BOX}/read/daemon-stale_harbor_20260501T120000Z.md.closed"
        data, result = self.convert(name, "Key: daemon-stale:harbor\nStale\nRECOVERED 20260501T130000Z\n")
        self.assertEqual((data["class"], data["state"], data["closed_at"], result.after.endswith(b"---\nStale\n")),
                         ("daemon_stale", "closed", "2026-05-01T09:00:00-04:00", True))
        data, result = self.convert(name, "Key: daemon-stale:harbor\nStale\n")
        self.assertEqual(data["closed_at"], FILE_TIME)
        self.assertIn(("close-time-unknown", ""), result.notes.warnings)

    def test_damaged_alert(self) -> None:
        self.assertEqual(self.problems(f"{BOX}/a_20260501T120000Z.md", "Key: \n"), [("damaged-alert", "")])
