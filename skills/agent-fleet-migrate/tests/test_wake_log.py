#!/usr/bin/env python3
"""Tests for the wake log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from support import MigrateCase

# Each old skip or error text with its reason, tick result, and remedy.
SKIPS = {
    "no-reason": ({"code": "no_reason"}, "skipped", None),
    "captain-blocked": ({"code": "captain_not_wakeable", "detail": {"state": "blocked"}}, "skipped", None),
    "captain-missing (backoff)": ({"code": "captain_missing_backoff"}, "captain_missing_backoff", None),
    "send-captain-missing (backoff)": ({"code": "send_missing_backoff"}, "send_backoff", None),
    "send-busy: exit 11: the seat is working": (
        {"code": "send_refused", "detail": {"send_outcome": "busy", "exit_code": 11, "message": "the seat is working"}},
        "not_delivered", None),
    "send-ambiguous: gone": ({"code": "send_ambiguous", "detail": {"message": "gone"}}, "not_delivered", None),
    "input-unverified:no_frame": ({"code": "input_unverified", "detail": {"cause": "no_frame"}}, "skipped", None),
    "no-idle-operator (card open)": (
        {"code": "no_idle_operator_card_open", "detail": {"message": "card open"}}, "skipped", None),
    "no-idle-miss already written": ({"code": "no_idle_miss_written"}, "skipped", None),
    "captain-missing: alice not found; run herdr agent rename <pane> alice on the pane": (
        {"code": "captain_missing", "detail": {"message": "alice not found"}}, "captain_missing",
        {"code": "rename_pane", "command": ["herdr", "agent", "rename", "<pane>", "alice"]}),
    "captain-missing: alice not found; restart the agent": (
        {"code": "captain_missing", "detail": {"message": "alice not found"}}, "captain_missing",
        {"code": "restart_agent"}),
    "captain-missing": ({"code": "captain_missing", "detail": {"message": ""}}, "captain_missing", None),
    "quiet-hours": ({"code": "quiet_hours"}, "skipped", None),
    "policy reload rejected, keeping the last good policy: bad key": (
        {"code": "policy_rejected", "detail": {"message": "bad key"}}, "skipped", None),
    "Something else": ({"code": "other", "detail": {"message": "Something else"}}, "skipped", None),
}
WARNINGS = {
    "watch-miss: bob (2/3)": {"code": "watch_miss", "subject": "bob", "count": 2, "limit": 3},
    "heartbeat-stale": {"code": "heartbeat_stale"},
    "watch-drop: bob": {"code": "watch_drop", "subject": "bob"},
    "tail-unreadable: bob: gone": {"code": "tail_unreadable", "subject": "bob", "message": "gone"},
    "fix for bob: find its pane": {"code": "seat_fix", "subject": "bob", "message": "find its pane"},
    "work-pending: fleet full": {"code": "fleet_full", "subject": "work-pending"},
    "malformed-tags: 't-1'": {"code": "malformed_tags", "subject": "t-1"},
    "Odd words": {"code": "other", "message": "Odd words"},
}


class WakeLogTest(MigrateCase):
    def test_wake(self) -> None:
        data, result = self.convert("wake_log.yaml", yaml_lite.dumps([{
            "time": "2026-05-01T12:00:00Z", "decision": "wake", "lead": "alice",
            "reasons": ["work-pending", "blocked:bob", "backlog-review", "hourly-duties"], "warnings": list(WARNINGS),
            "alarm": "under-dispatch", "wake_id": "x"}]))
        self.assertEqual(data["kind"], "agent-fleet-wake-log")
        self.assertEqual(data["entries"], [{
            "at": "2026-05-01T08:00:00-04:00", "decision": "wake", "captain": "alice@harbor", "result": "delivered",
            "reasons": [{"code": "work_pending"}, {"code": "blocked", "subject": "bob"},
                        {"code": "routine_duties"}],
            "warnings": list(WARNINGS.values()), "alarm": {"code": "under_dispatch"}, "wake_id": "x"}])
        self.assertIn(("field-renamed", "lead to captain"), result.notes.changes)
        self.assertIn(("code-not-listed", "seat_fix"), result.notes.warnings)

    def test_skips(self) -> None:
        entries = [{"at": "2026-05-01T12:00:00Z", "decision": "skip", "skip_reason": text} for text in SKIPS]
        data, result = self.convert("wake_log.1.yaml", yaml_lite.dumps(entries))
        for (text, expected), entry in zip(SKIPS.items(), data["entries"], strict=True):
            with self.subTest(text=text):
                self.assertEqual((entry["reason"], entry["result"], entry.get("remedy")), expected)
        self.assertEqual(dict(result.notes.warnings), {
            ("code-not-listed", code): 1 for code in ("quiet_hours", "policy_rejected", "other")})

    def test_error(self) -> None:
        text = yaml_lite.dumps([{"time": "2026-05-01T12:00:00Z", "decision": "error", "skip_reason": "It broke"}])
        self.assertEqual(self.convert("wake_log.yaml", text)[0]["entries"][0]["result"], "error")

    def test_empty_log(self) -> None:
        self.assertEqual(self.convert("wake_log.yaml", "")[0]["entries"], [])
