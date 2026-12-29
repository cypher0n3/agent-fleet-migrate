#!/usr/bin/env python3
"""Tests for the decision log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from agent_fleet_migrate.converters import decision_log
from support import AGENTS, MigrateCase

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
    blocks: ['task:T-1', the launch, 'pr@github:a/b#1', 'https://example.com/a']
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


ALICE = {"name": "alice", "fleet": "harbor", "type": "coder"}
OPERATOR = {"name": "operator", "fleet": "harbor", "type": "human"}
GIVEN = {"history.actor": "alice", "answer.by": "operator", "answer.recorded_by.agent": "alice",
         "followed_up_at": "not_done", "blocks.type": "card", "created": "2026-05-01T12:00:00Z"}
OPENED = {"status": "open", "at": "2026-05-01T08:00:00-04:00", "actor": ALICE}
CLOSED = "2026-05-01T12:00:00-04:00"


class DecisionLogTest(MigrateCase):
    def test_log(self) -> None:
        data, result = self.convert("decisions.yaml", block(OLD), given=GIVEN)
        self.assertEqual(list(data), ["schema", "kind", "meta", "cards"])
        self.assertEqual(list(data["meta"]), ["id", "created", "updated", "last_ruling"])
        cards = {card["letter"]: card for card in data["cards"]}
        self.assertEqual(list(cards), ["B", "C", "D", "E", "F", "AA"])
        first = cards["AA"]
        self.assertEqual((first["type"], first["blocking"], first["supersedes"]), ("decision", False, ["B"]))
        self.assertEqual((first["requester"], first["owner"]), ("alice@harbor", "operator@harbor"))
        self.assertEqual(first["blocks"], [
            {"type": "task", "id": "T-1"}, {"type": "card", "id": "the launch"},
            {"type": "pull_request", "tracker": "github", "id": "a/b#1"},
            {"type": "url", "id": "https://example.com/a", "url": "https://example.com/a"}])
        self.assertEqual(first["option_history"][0]["at"], "2026-05-01T09:00:00-04:00")
        self.assertEqual((first["archived_at"], first["followed_up_at"]), (None, None))
        self.assertEqual(cards["C"]["history"], [OPENED, {"status": "withdrawn", "at": CLOSED, "actor": ALICE}])
        self.assertEqual(cards["C"]["archived_at"], None)
        self.assertEqual(dict(result.notes.warnings), {
            ("silent-default-passed", "card AA"): 1, ("silent-default-passed", "card D"): 1,
            ("earlier-answers-to-history", "card B"): 1})

    def test_passed_default_stays_open_unless_someone_acted(self) -> None:
        cards = self.convert("decisions.yaml", block(OLD), given=GIVEN)[0]["cards"]
        for card, text in zip(cards[2:], ("Keep waiting", "A later time", "Anyone", "A, the north port"), strict=True):
            self.assertEqual((card["status"], card["context"]), ("open", f"Old silent default: {text}"))
        path = str(self.root / "decisions.yaml")
        due = "2026-05-02T08:00:00-04:00"
        given = {"*": GIVEN, "card AA": {"interim.applied_by": "bob", "interim.at": due},
                 "card D": {"interim.applied_by": "bob", "interim.at": due, "interim.option": "A"}}
        result = self.scan(self.root / "decisions.yaml", fill=self.fill(AGENTS, {path: given}))[0]
        cards = {card["letter"]: card for card in yaml_lite.loads(result.after.decode("utf-8"))["cards"]}
        bob = {**ALICE, "name": "bob"}
        self.assertEqual(cards["AA"]["interim"], {
            "option": "A", "reason": "Old silent default: A, the north port", "applied_by": bob, "at": due})
        self.assertEqual(cards["AA"]["history"], [OPENED, {"status": "interim", "at": due, "actor": bob}])
        self.assertEqual(cards["D"]["interim"]["option"], "A")

    def test_applied_default_with_an_unknown_actor_is_a_gap(self) -> None:
        self.put("decisions.yaml", block(OLD))
        path, at = self.root / "decisions.yaml", "2026-05-03T08:00:00-04:00"
        given = {"*": GIVEN, "card F": {"interim.at": at, "interim.option": "A"}}
        result = self.scan(path, fill=self.fill(AGENTS, {str(path): given}))[0]
        found = [(gap["record"], gap["field"]) for gap in result.notes.gaps]
        self.assertEqual(found, [("card F", "interim.applied_by")])
        given["card F"]["interim.applied_by"] = "bob"
        result = self.scan(path, fill=self.fill(AGENTS, {str(path): given}))[0]
        card = next(card for card in yaml_lite.loads(result.after.decode("utf-8"))["cards"] if card["letter"] == "F")
        bob = {**ALICE, "name": "bob"}
        self.assertEqual((card["status"], card["interim"]), ("interim", {
            "option": "A", "reason": "Old silent default: Anyone", "applied_by": bob, "at": at}))
        self.assertEqual(card["history"][-1], {"status": "interim", "at": at, "actor": bob})

    def test_answered_card(self) -> None:
        card = self.convert("decisions.yaml", block(OLD), given=GIVEN)[0]["cards"][0]
        answered = card["history"][1]
        self.assertIn("quote: a", answered.pop("note"))
        self.assertEqual(card["history"], [
            OPENED, {"status": "answered", "at": "2026-05-01T10:00:01-04:00", "actor": OPERATOR},
            {"status": "superseded", "at": CLOSED, "actor": ALICE}])
        self.assertEqual(card["closed"], {"note": "Replaced", "superseded_by": "AA", "at": CLOSED})
        self.assertEqual(card["answer"]["recorded_by"], {"pane": "w1:p2", "agent": "alice@harbor"})
        self.assertEqual(card["answer"]["evidence"], {
            "quote": "b", "where": {"type": "channel", "ref": "the hallway"}, "when": "2026-05-01T11:00:00-04:00"})

    def test_what_the_old_file_lacks_is_a_gap(self) -> None:
        gaps = self.gaps("decisions.yaml", block(OLD).replace("      by: operator\n", ""))
        self.assertEqual(gaps[("card B", "answer.by")], ["operator"])
        self.assertNotIn(("card B", "history.1.actor"), gaps)
        self.assertEqual(gaps[("card B", "answer.recorded_by.agent")], ["w1:p2"])
        self.assertEqual(gaps[("card B", "followed_up_at")], ["not_done"])
        self.assertEqual({name for name in gaps if name[0] == "card C"}, {
            ("card C", "history.0.actor"), ("card C", "history.1.actor"), ("card C", "followed_up_at")})

    def card(self, given: dict[str, object] | None = None, **fields: object) -> dict:
        """Convert a log with one open question and return the card."""
        card = {"letter": "A", "type": "question", "status": "open", "created": "2026-05-01T12:00:00Z", **fields}
        text = yaml_lite.dumps({"meta": {"last_ruling": 0}, "open": [card], "answered": []})
        return self.convert("decisions.yaml", text, given={**GIVEN, **(given or {})})[0]["cards"][0]

    def test_a_blocked_item_of_no_known_type_is_a_gap(self) -> None:
        gaps = self.gaps("decisions.yaml", block(OLD))
        self.assertEqual(gaps[("card AA", "blocks.1.type")], ["card", "issue", "pull_request", "task", "url"])

    def test_kinds(self) -> None:
        card = self.card(question="blocked: need direction: which way?")
        self.assertEqual((card["blocking"], card["type"], card["question"]), (True, "question", "which way?"))
        self.assertEqual(self.card(question="blocked: need direction")["question"], "blocked: need direction")
        card = self.card(question="Look", context="Level: urgent\nLink: notes.md\nCaptain: alice\nMore")
        self.assertEqual((card["type"], card["context"]), ("note", "More"))
        self.assertEqual(card["note"], {"level": "urgent", "link": "notes.md", "captain": "alice@harbor"})
        self.assertNotIn("context", self.card(question="Look", context="Level: fyi"))

    def test_own_history_is_merged(self) -> None:
        card = self.card(question="Q", history=[
            {"status": "deferred", "at": "2026-05-02T12:00:00Z", "by": "bob", "note": "Later"},
            {"status": "open", "at": "2026-05-01T12:00:00Z", "actor": "bob"},
            {"status": "open", "at": "2026-05-03T12:00:00Z"}])
        self.assertEqual([(entry["status"], entry["actor"]["name"], entry.get("note")) for entry in card["history"]],
                         [("open", "bob", None), ("deferred", "bob", "Later"), ("open", "alice", None)])
        fields = {"letter": "A", "type": "question", "question": "Q", "status": "open",
                  "created": "2026-05-01T12:00:00Z"}
        for more, code in (({"history": [{"status": "deferred", "at": "2026-05-02T12:00:00Z"}]},
                            "history-ends-at-another-status"),
                           ({"revisions": [{"at": "2026-05-02T12:00:00Z"}]}, "answer-was-cleared")):
            text = yaml_lite.dumps({"meta": {"last_ruling": 0}, "answered": [], "open": [{**fields, **more}]})
            self.assertEqual(self.problems("decisions.yaml", text), [(code, "card A")])

    def test_times_that_the_card_already_has(self) -> None:
        seen = {"history": [{"status": "deferred", "at": "2026-05-02T12:00:00Z"}], "status": "deferred"}
        card = self.card(question="Q", revisit_at="2026-07-01T12:00:00Z", **seen)
        self.assertEqual(card["revisit_at"], "2026-07-01T08:00:00-04:00")
        card = self.card({"revisit_at": "2026-07-01T13:00:00Z"}, question="Q", revisit_at="2026-07-01", **seen)
        self.assertEqual(card["revisit_at"], "2026-07-01T09:00:00-04:00")
        closed = {"status": "withdrawn", "closed": {"reason": "Moot", "at": "2026-05-02T12:00:00Z"}}
        card = self.card(question="Q", archived_at="2026-05-03T12:00:00Z", followed_up_at="2026-05-04T12:00:00Z",
                         **closed)
        self.assertEqual((card["closed"]["at"], card["archived_at"], card["followed_up_at"]), (
            "2026-05-02T08:00:00-04:00", "2026-05-03T08:00:00-04:00", "2026-05-04T08:00:00-04:00"))
        card = self.card({"followed_up_at": "2026-05-04T12:00:00Z"}, question="Q", **closed)
        self.assertEqual(card["followed_up_at"], "2026-05-04T08:00:00-04:00")

    def test_recorder_that_the_old_file_names(self) -> None:
        text = block(OLD).replace("recorded_by: {pane: 'w1:p2'}", "recorded_by: {pane: outside herdr, agent: bob}")
        card = self.convert("decisions.yaml", text, given=GIVEN)[0]["cards"][0]
        self.assertEqual(card["answer"]["recorded_by"], {"pane": None, "agent": "bob@harbor"})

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
        _, result = self.convert("decisions.yaml", text, given=GIVEN)
        self.assertIn(("replacement-missing", "card A: Z"), result.notes.warnings)
