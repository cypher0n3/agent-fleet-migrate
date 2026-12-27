#!/usr/bin/env python3
"""Tests for the inbox converter."""

from __future__ import annotations

from agent_fleet_migrate import files, yaml_lite
from agent_fleet_migrate.converters import inbox
from support import MigrateCase

BOX = "agents/alice/_inbox"
OLD = '---\nfrom: "bob@reef"\nto: "alice"\nsent: "2026-05-01T12:00:00Z"\nsubject: "Hello: you"\n---\n\nBody\n---\nend'
FILE_TIME = "2026-06-01T07:00:00-04:00"


class InboxTest(MigrateCase):
    def message(self, name: str, text: str, **settings: object) -> tuple[dict, str, files.Result]:
        """Convert one message and return its front matter, body, and result."""
        _, result = self.convert(name, text, **settings)
        front, body = inbox.split(result.after)
        return front or {}, body, result

    def test_message(self) -> None:
        for newline in ("\n", "\r\n"):
            with self.subTest(newline=newline):
                front, body, _ = self.message(f"{BOX}/a.md", OLD.replace("\n", newline))
                self.assertEqual(front, {
                    "schema": 1, "kind": "agent-fleet-message", "id": "20260501T080000-0400",
                    "message_kind": "message", "from": "bob@reef", "to": "alice@harbor",
                    "sent": "2026-05-01T08:00:00-04:00", "subject": "Hello: you"})
                self.assertEqual(body, f"{newline}Body{newline}---{newline}end")

    def test_missing_fields_come_from_the_folder_and_file(self) -> None:
        front, _, result = self.message("agents/+docks/_inbox/read/a.md", "---\nfrom: bob\n---\nx\n")
        self.assertEqual((front["to"], front["sent"]), ("docks@harbor", FILE_TIME))
        self.assertEqual(list(result.notes.warnings), [("sent-from-file-time", "")])

    def test_wake_file(self) -> None:
        front, body, _ = self.message(f"{BOX}/20260501T120000Z-ab12-wake.md", "WAKE: work-pending, blocked:bob\nx\n")
        self.assertEqual((front["message_kind"], front["from"], front["to"]),
                         ("wake", "fleet-monitor@harbor", "alice@harbor"))
        self.assertEqual((front["wake_id"], front["reasons"]),
                         ("20260501T120000Z-ab12", ["work-pending", "blocked:bob"]))
        self.assertEqual(body, "WAKE: work-pending, blocked:bob\nx\n")
        front, _, _ = self.message(f"{BOX}/odd-wake.md", "Wake up\n")
        self.assertEqual(front["sent"], FILE_TIME)
        self.assertNotIn("reasons", front)

    def test_old_file_names(self) -> None:
        names = {"bob-two": "bob-two@reef", "bob": "bob@reef"}
        front, _, _ = self.message(f"{BOX}/2026-05-01-Bob-two-the-plan.md", "x\n",
                                   names={**names, "Bob-two": "bob-two@reef"})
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
        self.put(f"{BOX}/a.md", self.message(f"{BOX}/a.md", OLD)[2].after)
        self.put(f"{BOX}/b.md", OLD)
        self.put("agents/dave/_inbox/c.md", OLD)
        results = self.scan()
        self.assertEqual([result.state for result in results], ["current", "old", "old"])
        self.assertEqual([yaml_lite.loads(result.after.split("---\n")[1])["id"] for result in results[1:]],
                         ["20260501T080000-0400-2", "20260501T080000-0400-3"])

    def test_other_files_are_not_messages(self) -> None:
        self.put(f"{BOX}/.hidden.md", "x")
        self.put(f"{BOX}/notes.txt", "x")
        self.put("agents/alice/notes.md", "x")
        self.assertEqual(self.scan(), [])
