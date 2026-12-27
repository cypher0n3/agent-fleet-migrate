#!/usr/bin/env python3
"""Tests for the event log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from support import MigrateCase

AT = "2026-05-01T08:00:00-04:00"
ALICE = "alice@harbor"
CASES = {
    "ACK alice wake=20260501-ab": {"event": "ack", "subject": ALICE, "data": {"wake_id": "20260501-ab"}},
    "OUTCOME alice duty=123 kind=acted": {
        "event": "outcome", "subject": ALICE, "data": {"wake_id": "123", "outcome": "acted"}},
    "CHECKED alice backlog: two tasks sent": {
        "event": "checked", "subject": ALICE, "data": {"reason": "backlog"}, "detail": "two tasks sent"},
    "MISS 2 alice backlog: notice": {
        "event": "miss", "subject": ALICE, "data": {"count": 2, "reason": "backlog"}, "detail": "notice"},
    "MISS often alice backlog: notice": {"event": "note", "detail": "MISS often alice backlog: notice"},
    "MISS 2": {"event": "note", "detail": "MISS 2"},
    "GRANT-REMOVE g-1 by operator": {"event": "grant_remove", "subject": "g-1", "actor": "operator@harbor"},
    "BURN pool-a big high 1.5": {
        "event": "burn", "subject": "pool-a", "data": {"model": "big", "effort": "high", "rate": 1.5}},
    "agents launch bob pane=w1:p3 session=s-1": {
        "event": "agent_launch", "subject": "bob@harbor", "data": {"pane": "w1:p3", "session": "s-1"}},
    "agents stop bob pane=w1:p3 failed": {
        "event": "agent_stop", "subject": "bob@harbor", "data": {"pane": "w1:p3", "outcome": "failed"}},
    "agents launch b:b pane=w1:p3": {"event": "note", "detail": "agents launch b:b pane=w1:p3"},
    "DEGRADED budget: meter unreadable; exit 3": {
        "event": "degraded", "subject": "budget", "data": {"condition": "meter unreadable"}, "detail": "exit 3"},
    "RECOVERED budget: meter unreadable": {
        "event": "recovered", "subject": "budget", "data": {"condition": "meter unreadable"}},
    "METER pool-a 2026-05-01T12:00:00Z ok used=4 start=2026-05-01T11:00:00Z": {
        "event": "meter", "subject": "pool-a",
        "data": {"read_at": AT, "status": "ok", "used": 4, "start": "2026-05-01T07:00:00-04:00"}},
    "METER pool-a 2026-05-01T12:00:00Z unreadable: exit=3 now": {
        "event": "meter", "subject": "pool-a", "data": {"read_at": AT, "status": "unreadable"},
        "detail": "exit=3 now"},
    "STOP pool-a used=9": {"event": "note", "detail": "STOP pool-a used=9"},
    "Tide is high": {"event": "note", "detail": "Tide is high"},
    "ACK alice wake=x carried-from event_log.yaml.bak-1-rotate": {
        "event": "ack", "subject": ALICE, "data": {"wake_id": "x"}},
}


class EventLogTest(MigrateCase):
    def test_lines(self) -> None:
        text = yaml_lite.dumps([f"2026-05-01T12:00:00Z {line}" for line in CASES])
        data, _ = self.convert("event_log.yaml", text)
        self.assertEqual(data["kind"], "agent-fleet-event-log")
        for (line, expected), event in zip(CASES.items(), data["events"], strict=True):
            with self.subTest(line=line):
                self.assertEqual(event, {"at": AT, **expected})

    def test_ids_take_the_new_time_form(self) -> None:
        text = yaml_lite.dumps(["2026-05-01T12:00:00Z REVIEW-RETRY alice 20260501T120000Z-ab",
                                "2026-05-01T12:00:00Z BUDGET-END p-day-target-20260501T120000Z-2"])
        events = self.convert("event_log.yaml", text)[0]["events"]
        self.assertEqual(events[0]["data"], {"wake_id": "20260501T080000-0400-ab"})
        self.assertEqual(events[1]["subject"], "p-day_target-20260501T080000-0400-2")

    def test_line_without_a_time_is_a_gap(self) -> None:
        name = "fleet-monitor/reef/event_log.yaml.bak-20260501T120000-1-rotate"
        text = "- no time\n- 2026-05-01T12:00:00Z ACK alice wake=x\n- again\n"
        self.assertEqual(self.gaps(name, text, fleet=None),
                         {("line 1", "at"): ["no time"], ("line 3", "at"): [AT, "again"]})
        data, _ = self.convert(name, text, fleet=None, given={"at": AT})
        self.assertEqual(data["events"][2], {"at": AT, "event": "note", "detail": "again"})

    def test_empty_log(self) -> None:
        self.assertEqual(self.convert("event_log.yaml", "")[0]["events"], [])
        self.assertEqual(self.problems("event_log.yaml", "- a: 1\n"), [("unrecognized", "")])
