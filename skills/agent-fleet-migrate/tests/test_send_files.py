#!/usr/bin/env python3
"""Tests for the saved message and deliverer log converters."""

from __future__ import annotations

import json

from support import MigrateCase

SERVER = "herdr-send/default"
PANE = f"{SERVER}/w1-p2"
OLD = {
    "message_id": "20260501T120000000001Z-ab12", "pane_id": "w1:p2", "target": "bob", "tui": "claude", "text": "Hi",
    "sender_pane": None, "from_name": "alice@reef", "created": "2026-05-01T12:00:00+00:00",
    "expires": "2026-05-01T12:30:00+00:00", "expires_ts": 1777638600.5, "attempts": 0, "last_refusal": None}
CREATED = "2026-05-01T08:00:00-04:00"


class SavedMessageTest(MigrateCase):
    def message(self, name: str, **fields: object) -> dict:
        """Convert one saved message and check that its new file is directly in the pane's folder."""
        result = self.scan(self.put(f"{PANE}/{name}", json.dumps({**OLD, **fields})))[0]
        self.assertEqual(dict(result.notes.problems), {})
        self.assertEqual(result.after.count(b"\n"), 1)
        data = json.loads(result.after)
        self.assertEqual(result.target, self.root / PANE / f"{data['id']}.ndjson")
        return data

    def test_waiting(self) -> None:
        data = self.message("a.json")
        self.assertEqual(len(data.pop("digest")), 64)
        self.assertEqual(data, {
            "schema": 1, "kind": "agent-fleet-saved-message", "id": "20260501T080000-0400", "state": "waiting",
            "target": "bob@harbor", "pane": "w1:p2", "from": "alice@reef", "text": "Hi", "created_at": CREATED,
            "expires_at": "2026-05-01T08:30:00-04:00", "claimed_at": None, "sent_at": None, "attempts": 0,
            "last_refusal": None, "reported_at": None, "tier": 1})

    def test_claimed_and_sent(self) -> None:
        data = self.message("a.sending", claimed_at=OLD["created"], sender_pane="w1:p9")
        self.assertEqual((data["state"], data["claimed_at"], data["from_pane"]), ("claimed", CREATED, "w1:p9"))
        data = self.message("sent/a.json", delivered_at=OLD["created"])
        self.assertEqual((data["state"], data["sent_at"]), ("sent", CREATED))

    def test_dead(self) -> None:
        cases = {"expired": ("dead_unsent", "expired", None), "dropped": ("dropped", None, None),
                 "send_failed": ("dead_possibly_delivered", "send_failed", None),
                 "failed_no_profile": ("dead_unsent", "failed", "no_profile")}
        for reason, expected in cases.items():
            with self.subTest(reason=reason):
                data = self.message("dead/a.json", dead_reason=reason, reported=False)
                self.assertEqual((data["state"], data.get("dead_reason"), data.get("refusal_reason")), expected)
                self.assertIsNone(data["reported_at"])
        refusal = {"code": 10, "reason": "typed_text", "detail": "A draft"}
        fields = {**OLD, "dead_reason": "expired", "reported": True, "dead_at": OLD["created"], "last_refusal": refusal,
                  "status_at_refusal": {"agent_status": "idle"}}
        name = f"{PANE}/dead/a.json"
        self.assertEqual(self.gaps(name, json.dumps(fields)), {
            ("message", "last_refusal.at"): [OLD["created"]] * 2, ("message", "reported_at"): [OLD["created"]]})
        given = {"last_refusal.at": CREATED, "reported_at": CREATED}
        fill = self.fill({}, {str(self.root / name): {"message": given}})
        data = json.loads(self.scan(self.root / name, fill=fill)[0].after)
        self.assertEqual(data["reported_at"], CREATED)
        self.assertEqual(data["last_refusal"],
                         {"at": CREATED, "status": "idle", "reason": "typed_text", "detail": "A draft"})

    def test_problems(self) -> None:
        self.assertEqual(self.problems(f"{PANE}/dead/a.json", json.dumps({**OLD, "dead_reason": "odd"})),
                         [("unknown-dead-reason", "odd")])
        self.assertEqual(self.problems(f"{PANE}/b.json", "{")[0][0], "unreadable")

    def test_apply_leaves_one_flat_folder(self) -> None:
        for name in ("a.json", "sent/b.json"):
            self.put(f"{PANE}/{name}", json.dumps(OLD))
        self.put(f"{SERVER}/w1-p3/dead/c.json", json.dumps({**OLD, "dead_reason": "expired"}))
        kept = self.put(f"{SERVER}/w1-p3/dead/notes.txt", "x")
        folder = self.root / "herdr-send"
        status, _, _ = self.run_cli("apply", "--force", "--fleet", "harbor", "--timezone", "America/New_York",
                                    "--backup-dir", self.root / "backups", folder)
        self.assertEqual(status, 0)
        self.assertEqual(sorted(path.name for path in (self.root / PANE).iterdir()),
                         ["20260501T080000-0400-2.ndjson", "20260501T080000-0400.ndjson"])
        self.assertTrue(kept.exists())
        self.assertEqual(self.run_cli("check", folder)[1]["summary"], {"files": 3, "current": 3})


class DelivererLogTest(MigrateCase):
    def test_log(self) -> None:
        stamp, item = "2026-05-01T12:00:00+00:00 w1:p2", "20260501T120000000001Z-ab12"
        lines = ("started", f"sent {item} steer=enter", f"dead {item}: expired", f"dead {item}: dropped",
                 f"target_gone {item}", "error no message", "exit 5 events")
        text = "".join(f"{stamp} {line}\n" for line in lines) + "torn\n"
        data, result = self.convert("herdr-send/deliverer.log", text)
        self.assertEqual(result.target.name, "deliverer_log.yaml")
        self.assertEqual(data["records"][0], {"at": CREATED, "pane": "w1:p2", "event": "started", "detail": {}})
        self.assertEqual([(record["event"], record["detail"]) for record in data["records"][1:]], [
            ("sent", {"message_id": item, "reason": "steer=enter"}), ("expired", {"message_id": item}),
            ("killed", {"message_id": item, "reason": "dropped"}), ("target_gone", {"message_id": item}),
            ("error", {"reason": "no message"})])
        self.assertEqual(dict(result.notes.warnings), {("line-dropped", "exit"): 1, ("line-dropped", "torn"): 1})
        self.put("herdr-send/deliverer_log.yaml", result.after.decode("utf-8"))
        self.assertEqual({item.path.name: item.state for item in self.scan()},
                         {"deliverer.log": "problem", "deliverer_log.yaml": "current"})
