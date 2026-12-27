#!/usr/bin/env python3
"""Tests for the wake log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from support import MigrateCase

SKIPS = {
    "quiet-hours": {"code": "quiet-hours"},
    "captain-missing (backoff)": {"code": "captain-missing", "detail": "backoff"},
    "send-busy: exit 11: the seat is working": {"code": "send-busy", "exit_code": 11, "detail": "the seat is working"},
    "policy reload rejected, keeping the last good policy: bad key": {"code": "policy-rejected", "detail": "bad key"},
    "no-idle-operator (card open)": {"code": "no-idle-operator", "detail": "card open"},
    "input-unverified:no box": {"code": "input-unverified", "detail": "no box"},
    "no-idle check: exit 1": {"code": "no-idle-check-failed", "detail": "exit 1"},
    "Something else": {"code": "other", "detail": "Something else"},
    "new-code: text": {"code": "other", "detail": "new-code: text"},
}
WARNINGS = {
    "watch-miss: bob (2/3)": {"code": "watch-miss", "subject": "bob", "count": 2, "limit": 3},
    "watch-drop: bob": {"code": "watch-drop", "subject": "bob"},
    "tail-unreadable: bob: gone": {"code": "tail-unreadable", "subject": "bob", "detail": "gone"},
    "fix for bob: find its pane": {"code": "seat-fix", "subject": "bob", "remedy": "find its pane"},
    "work-pending: fleet full": {"code": "fleet-full", "subject": "work-pending"},
    "malformed-tags: 't-1'": {"code": "malformed-tags", "subject": "t-1"},
    "pool-low: 1 unstarted pool tasks, minimum 3": {
        "code": "pool-low", "detail": "1 unstarted pool tasks, minimum 3"},
}


class WakeLogTest(MigrateCase):
    def test_wake(self) -> None:
        data, result = self.convert("wake_log.yaml", yaml_lite.dumps([{
            "time": "2026-05-01T12:00:00Z", "decision": "wake", "lead": "alice",
            "reasons": ["work-pending", "blocked:bob", "odd"], "warnings": list(WARNINGS),
            "alarm": "under-dispatch", "wake_id": "x"}]))
        self.assertEqual(data["kind"], "agent-fleet-wake-log")
        self.assertEqual(data["entries"], [{
            "at": "2026-05-01T08:00:00-04:00", "decision": "wake", "captain": "alice@harbor",
            "reasons": [{"code": "work-pending"}, {"code": "blocked", "subject": "bob"},
                        {"code": "other", "detail": "odd"}],
            "warnings": list(WARNINGS.values()), "alarm": {"code": "under-dispatch"}, "wake_id": "x"}])
        self.assertIn(("field-renamed", "lead to captain"), result.notes.changes)

    def test_skips(self) -> None:
        entries = [{"at": "2026-05-01T12:00:00Z", "decision": "skip", "skip_reason": text} for text in SKIPS]
        data, result = self.convert("wake_log.1.yaml", yaml_lite.dumps(entries))
        self.assertEqual([entry["skip_reason"] for entry in data["entries"]], list(SKIPS.values()))
        self.assertEqual(dict(result.notes.warnings), {
            ("reason-code-unknown", "entry 8"): 1, ("reason-code-unknown", "entry 9"): 1})

    def test_remedy_is_its_own_field(self) -> None:
        text = "captain-missing: herdr agent name alice not found in workspace w1; rename the pane or edit the policy"
        data, _ = self.convert("wake_log.yaml", yaml_lite.dumps([{"decision": "skip", "skip_reason": text}]))
        self.assertEqual(data["entries"][0], {
            "decision": "skip",
            "skip_reason": {"code": "captain-missing", "detail": "herdr agent name alice not found in workspace w1"},
            "remedy": "rename the pane or edit the policy"})

    def test_empty_log(self) -> None:
        self.assertEqual(self.convert("wake_log.yaml", "")[0]["entries"], [])
