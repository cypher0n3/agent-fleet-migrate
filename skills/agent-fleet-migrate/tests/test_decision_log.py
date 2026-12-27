#!/usr/bin/env python3
"""Tests for the decision log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from agent_fleet_migrate.converters import decision_log
from support import MigrateCase

OLD = """meta:
  id: harbor
  created: '2026-05-01T12:00:00Z'
  last_ruling: 2
open:
  - letter: AA
    type: decision
    question: Which port?
    options:
      - {id: A, text: North}
      - {id: B, text: South}
    option_history:
      - at: '2026-05-01T13:00:00Z'
        options: [{id: A, text: Old north}]
    silent_default: {text: 'A, the north port', deadline: '2026-05-02T12:00:00Z'}
    status: open
    requester: alice
    owner: operator
    blocks: ['task:T-1', the launch]
    created: '2026-05-01T12:00:00Z'
  - {letter: D, type: question, question: Why?, status: open, created: '2026-05-01T12:00:00Z',
     silent_default: {text: Keep waiting, deadline: '2026-05-02T12:00:00Z'}}
  - {letter: E, type: question, question: When?, status: open, created: '2026-05-01T12:00:00Z',
     silent_default: {text: A later time, deadline: '2026-07-02T12:00:00Z'}}
  - {letter: F, type: question, question: Who?, status: open, created: '2026-05-01T12:00:00Z',
     silent_default: {text: Anyone}}
answered:
  - letter: B
    type: decision
    question: Which flag?
    status: superseded
    created: '2026-05-01T12:00:00Z'
    revisions:
      - option: A
        evidence: {quote: a, where: 'pane w1:p2', when: '2026-05-01T14:00:00Z'}
        recorded_by: {pane: 'w1:p2', agent: alice}
        at: '2026-05-01T14:00:01Z'
    answer:
      option: B
      by: operator
      ruling: 2
      evidence: {quote: b, where: the hallway, when: '2026-05-01T15:00:00Z'}
      recorded_by: {pane: 'w1:p2'}
      at: '2026-05-01T15:00:01Z'
    closed: {reason: Replaced, superseded_by: AA, at: '2026-05-01T16:00:00Z'}
  - {letter: C, type: question, question: Moot?, status: withdrawn, created: '2026-05-01T12:00:00Z',
     closed: {reason: No longer needed, at: '2026-05-01T16:00:00Z'}}
"""


def block(text: str) -> str:
    """Return text with its flow mappings that span lines joined, since the YAML subset reads one-line ones."""
    return text.replace(",\n     ", ", ")


class DecisionLogTest(MigrateCase):
    def test_log(self) -> None:
        data, result = self.convert("decisions.yaml", block(OLD))
        self.assertEqual(list(data), ["schema", "kind", "meta", "cards"])
        cards = {card["letter"]: card for card in data["cards"]}
        self.assertEqual(list(cards), ["B", "C", "D", "E", "F", "AA"])
        self.assertFalse([card for card in data["cards"] if "silent_default" in card])

        opened = {"status": "open", "at": "2026-05-01T08:00:00-04:00"}
        first = cards["AA"]
        due = "2026-05-02T08:00:00-04:00"
        self.assertEqual((first["status"], first["type"], first["blocking"]), ("interim", "decision", False))
        self.assertEqual(first["interim"], {
            "option": "A", "reason": "Old silent default, past its deadline: A, the north port", "at": due})
        self.assertEqual(first["history"], [{**opened, "by": {"name": "alice", "fleet": "harbor"}},
                                            {"status": "interim", "at": due}])
        self.assertEqual((first["requester"], first["owner"]), ("alice@harbor", "operator@harbor"))
        self.assertEqual(first["blocks"], [{"kind": "task", "id": "T-1"}, {"kind": "other", "id": "the launch"}])
        self.assertEqual(first["option_history"][0]["at"], "2026-05-01T09:00:00-04:00")
        self.assertEqual((first["archived_at"], first["followed_up_at"]), (None, None))

        self.assertNotIn("option", cards["D"]["interim"])
        self.assertEqual((cards["E"]["status"], cards["E"]["context"]), ("open", "Old silent default: A later time"))
        self.assertEqual((cards["F"]["status"], cards["F"]["context"]), ("open", "Old silent default: Anyone"))

        second = cards["B"]
        closed = "2026-05-01T12:00:00-04:00"
        self.assertEqual(second["history"], [
            opened, {"status": "answered", "at": "2026-05-01T10:00:01-04:00", "by": {
                "name": "operator", "fleet": "harbor", "type": "human"}},
            {"status": "superseded", "at": closed}])
        self.assertEqual(second["closed"], {"note": "Replaced", "superseded_by": "AA", "at": closed})
        self.assertEqual((first["supersedes"], "supersedes" in second), (["B"], False))
        self.assertEqual(second["archived_at"], "2026-06-01T08:00:00-04:00")
        self.assertEqual(second["revisions"][0]["recorded_by"], {"pane": "w1:p2", "agent": "alice@harbor"})
        self.assertEqual(second["revisions"][0]["evidence"]["where"], {"kind": "pane", "ref": "w1:p2"})
        self.assertEqual(second["answer"]["evidence"], {
            "quote": "b", "where": {"kind": "channel", "ref": "the hallway"}, "when": "2026-05-01T11:00:00-04:00"})
        self.assertEqual(cards["C"]["history"], [opened, {"status": "withdrawn", "at": closed}])
        self.assertEqual(dict(result.notes.warnings), {
            ("silent-default-to-interim", "card AA"): 1, ("silent-default-to-interim", "card D"): 1,
            ("archive-time-unknown", ""): 2})
        self.assertEqual(list(data["meta"]), ["id", "created", "updated", "last_ruling"])

    def card(self, **fields: str) -> dict:
        """Convert a log with one open question and return the card."""
        card = {"letter": "A", "type": "question", "status": "open", "created": "2026-05-01T12:00:00Z", **fields}
        text = yaml_lite.dumps({"meta": {"last_ruling": 0}, "open": [card], "answered": []})
        return self.convert("decisions.yaml", text)[0]["cards"][0]

    def test_kinds(self) -> None:
        card = self.card(question="blocked: need direction: which way?")
        self.assertEqual((card["blocking"], card["type"], card["question"]), (True, "question", "which way?"))
        self.assertEqual(self.card(question="blocked: need direction")["question"], "blocked: need direction")
        card = self.card(question="Look", context="Level: urgent\nLink: notes.md\nCaptain: alice\nMore")
        self.assertEqual((card["type"], card["context"]), ("note", "More"))
        self.assertEqual(card["note"], {"level": "urgent", "link": "notes.md", "captain": "alice@harbor"})
        self.assertNotIn("context", self.card(question="Look", context="Level: fyi"))

    def test_places(self) -> None:
        for text, expected in (("w1:p2", ("pane", "w1:p2")), ("alice thread", ("session", "alice")),
                               ("https://example.com/x", ("url", "https://example.com/x")),
                               ("notes/day.md", ("file", "notes/day.md")), ("by phone", ("channel", "by phone"))):
            with self.subTest(text=text):
                self.assertEqual(tuple(decision_log.place(text).values()), expected)

    def test_replacement_that_is_not_in_the_log(self) -> None:
        text = yaml_lite.dumps({"meta": {"last_ruling": 0}, "answered": [], "open": [{
            "letter": "A", "type": "question", "question": "Q", "status": "superseded",
            "created": "2026-05-01T12:00:00Z",
            "closed": {"reason": "Moved", "superseded_by": "Z", "at": "2026-05-01T12:00:00Z"}}]})
        _, result = self.convert("decisions.yaml", text)
        self.assertIn(("replacement-missing", "card A: Z"), result.notes.warnings)
