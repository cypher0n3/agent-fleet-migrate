#!/usr/bin/env python3
"""Tests for the work log converter."""

from __future__ import annotations

from support import MigrateCase

MIGRATED = "2026-06-01T08:00:00-04:00"
NAME = "worklog/2026-05-usnyc/2026-05-02.yaml"
OLD = """# kept comment
meta:
  id: '2026-05-02'
  timezone: America/New_York
  created: '2026-05-02T13:00:00.123456+00:00'
  last_entry: 2
entries:
  - id: 1
    kind: done
    title: Parser landed
    agent: alice
    refs:
      - pr:12
      - task@tracker:T-4
      - https://example.com/a
      - see the notes
      - unknown:thing
    created: '2026-05-02T09:00:00-04:00'
    recorded_at: '2026-05-02T14:00:00Z'
    appends:
      - at: '2026-01-02T14:00:00Z'
        by: bob@other
        text: Checked again
  - id: 2
    kind: note
    title: Bare
    created: '2026-05-02T10:00:00-04:00'
"""


class WorkLogTest(MigrateCase):
    def test_day_file(self) -> None:
        data, result = self.convert(NAME, OLD)
        self.assertEqual(data["kind"], "agent-fleet-work-log-day")
        self.assertEqual(data["meta"], {"created": "2026-05-02T09:00:00-04:00", "updated": MIGRATED, "last_entry": 2})
        first, second = data["entries"]
        self.assertEqual((first["agent"], first["type"], second["type"]), ("alice@harbor", "done", "note"))
        self.assertEqual(first["created"], "2026-05-02T09:00:00-04:00")
        self.assertEqual(first["recorded_at"], "2026-05-02T10:00:00-04:00")
        self.assertEqual(first["refs"], [
            {"type": "pr", "id": "12"},
            {"type": "task", "tracker": "tracker", "id": "T-4"},
            {"type": "other", "id": "https://example.com/a", "url": "https://example.com/a"},
            {"type": "other", "id": "see the notes"},
            {"type": "other", "id": "unknown:thing"}])
        # A winter time gets the winter offset, whatever the date of the migration.
        self.assertEqual(first["appends"][0], {"at": "2026-01-02T09:00:00-05:00", "by": "bob@other",
                                               "text": "Checked again"})
        self.assertEqual(second["title"], "Bare")
        self.assertIn(b"# kept comment", result.after)

    def test_already_without_the_repeated_fields(self) -> None:
        self.put("worklog/work-log.yaml", "timezone: Asia/Tokyo\n")
        text = "meta:\n  created: '2026-05-02T22:00:00+09:00'\n  last_entry: 0\nentries: []\n"
        data, result = self.convert(NAME, text)
        self.assertEqual(data["entries"], [])
        self.assertEqual(dict(result.notes.changes), {})

    def test_times_keep_the_work_logs_own_zone(self) -> None:
        zones = {"timezone: Asia/Tokyo\n  created: '2026-05-02T13:00:00Z'": None,
                 "created: '2026-05-02T13:00:00Z'": {"timezone": "Asia/Tokyo"}}
        for meta, given in zones.items():
            with self.subTest(meta=meta):
                text = f"meta:\n  {meta}\n  last_entry: 0\nentries: []\n"
                data, _ = self.convert(NAME, text, given=given)
                self.assertEqual(data["meta"]["created"], "2026-05-02T22:00:00+09:00")

    def test_what_the_old_file_lacks_is_a_gap(self) -> None:
        text = ("meta: {last_entry: 1}\nentries:\n  - {id: 1, kind: note, title: T, agent: alice, "
                "created: '2026-05-02T13:00:00Z', appends: [{at: '2026-05-02T13:00:00Z', kind: note, text: x}]}\n")
        self.assertEqual(self.gaps(NAME, text), {
            ("meta", "timezone"): [], ("meta", "created"): ["2026-05-02T13:00:00Z", "2026-06-01T07:00:00-04:00"],
            ("entry 1", "appends.0.by"): ["alice@harbor"]})

    def test_root_file(self) -> None:
        name = "worklog/work-log.yaml"
        data, _ = self.convert(name, "timezone: America/New_York\ncreated: '2026-05-02T09:00:00-04:00'\n")
        self.assertEqual(data, {"schema": 1, "kind": "agent-fleet-work-log-root", "timezone": "America/New_York",
                                "meta": {"created": "2026-05-02T09:00:00-04:00", "updated": MIGRATED}})
        self.assertEqual(self.gaps(name, "timezone: America/New_York\n"),
                         {("root", "created"): ["2026-06-01T07:00:00-04:00"]})

    def test_problems(self) -> None:
        base = "meta:\n  timezone: America/New_York\n  last_entry: 1\nentries:\n" \
               "  - id: 1\n    kind: note\n    title: T\n"
        self.assertEqual(self.problems(NAME, base + "    created: yesterday\n"),
                         [("unreadable-time", "entry 1.created: yesterday")])
        self.assertEqual(self.problems(NAME, base + "    created: 5\n"),
                         [("unreadable-time", "entry 1.created: 5")])
        self.assertEqual(self.problems(NAME, base + "    created: '2026-05-02T09:00:00'\n"),
                         [("unreadable-time", "entry 1.created: 2026-05-02T09:00:00")])
        self.assertEqual(self.problems(NAME, base + "    agent: two words\n"),
                         [("unresolved-name", "entry 1.agent: two words")])
        self.assertIn(("fleet-needed", ""), self.problems(NAME, base + "    agent: alice\n", fleet=None))
        text = "meta: {timezone: America/New_York}\nentries:\n  - text\n"
        self.assertEqual(self.problems(NAME, text)[0][0], "malformed")
        self.assertEqual(self.problems(NAME, "entries: []\n"), [("unrecognized", "")])

    def test_names_given_by_the_caller(self) -> None:
        data, _ = self.convert(NAME, OLD.replace("agent: alice", "agent: two words"),
                               names={"two words": "alice@reef"})
        self.assertEqual(data["entries"][0]["agent"], "alice@reef")
