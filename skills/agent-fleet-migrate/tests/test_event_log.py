#!/usr/bin/env python3
"""Tests for the event log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from support import MigrateCase

AT = "2026-05-01T08:00:00-04:00"
CASES = {
    "ACK alice wake=20260501-ab": {"event": "ack", "agent": "alice@harbor", "wake_id": "20260501-ab"},
    "OUTCOME alice duty=20260501-ab kind=acted": {
        "event": "outcome", "agent": "alice@harbor", "wake_id": "20260501-ab", "outcome": "acted"},
    "CHECKED alice backlog: two tasks sent": {
        "event": "check-passed", "agent": "alice@harbor", "reason": "backlog", "detail": "two tasks sent"},
    "MISS 2 alice backlog: notice": {
        "event": "check-missed", "count": 2, "agent": "alice@harbor", "reason": "backlog", "detail": "notice"},
    "MISS often alice backlog: notice": {"event": "note", "detail": "MISS often alice backlog: notice"},
    "MISS 2": {"event": "note", "detail": "MISS 2"},
    "agents launch bob pane=w1:p3 session=s-1": {
        "event": "agent-launch", "agent": "bob@harbor", "pane": "w1:p3", "session": "s-1"},
    "agents stop bob pane=w1:p3 failed": {
        "event": "agent-stop", "agent": "bob@harbor", "pane": "w1:p3", "outcome": "failed"},
    "agents launch b:b pane=w1:p3": {"event": "note", "detail": "agents launch b:b pane=w1:p3"},
    "DEGRADED budget: meter unreadable; exit 3": {
        "event": "degraded", "component": "budget", "condition": "meter unreadable", "detail": "exit 3"},
    "RECOVERED budget: meter unreadable": {
        "event": "recovered", "component": "budget", "condition": "meter unreadable"},
    "METER pool-a 2026-05-01T12:00:00Z ok used=4 start=2026-05-01T11:00:00Z": {
        "event": "meter", "pool": "pool-a", "read_at": AT, "outcome": "ok",
        "values": {"used": "4", "start": "2026-05-01T07:00:00-04:00"}},
    "METER pool-a 2026-05-01T12:00:00Z unreadable: exit=3 now": {
        "event": "meter", "pool": "pool-a", "read_at": AT, "outcome": "unreadable", "detail": "exit=3 now"},
    "METER-UP pool-a  prompted=alice relays=bob,carol@reef": {
        "event": "meter-up", "pool": "pool-a", "prompted": ["alice@harbor"], "relays": ["bob@harbor", "carol@reef"]},
    "METER-DOWN pool-a command exited 1 prompted=nobody relays=alice": {
        "event": "meter-down", "pool": "pool-a", "prompted": [], "relays": ["alice@harbor"],
        "detail": "command exited 1"},
    "STOP pool-a used=9 cap=none prompted=alice relays=alice": {
        "event": "stop", "pool": "pool-a", "prompted": ["alice@harbor"], "relays": ["alice@harbor"],
        "values": {"used": "9", "cap": "none"}},
    "STOP pool-a was lifted": {"event": "note", "detail": "STOP pool-a was lifted"},
    "Tide is high": {"event": "note", "detail": "Tide is high"},
    "ACK alice wake=x carried-from event_log.yaml.bak-1-rotate": {
        "event": "ack", "agent": "alice@harbor", "wake_id": "x", "carried_from": "event_log.yaml.bak-1-rotate"},
}


class EventLogTest(MigrateCase):
    def test_lines(self) -> None:
        text = yaml_lite.dumps([f"2026-05-01T12:00:00Z {line}" for line in CASES])
        data, _ = self.convert("event_log.yaml", text)
        self.assertEqual(data["kind"], "agent-fleet-event-log")
        for (line, expected), event in zip(CASES.items(), data["events"], strict=True):
            with self.subTest(line=line):
                self.assertEqual(event, {"at": AT, **expected})

    def test_line_without_a_time_takes_the_one_before_it(self) -> None:
        name = "fleet-monitor/reef/event_log.yaml.bak-20260501T120000-1-rotate"
        data, result = self.convert(name, "- no time\n- 2026-05-01T12:00:00Z ACK alice wake=x\n- again\n", fleet=None)
        self.assertEqual(data["events"], [
            {"at": "2026-06-01T07:00:00-04:00", "event": "note", "detail": "no time", "migrated": True},
            {"at": AT, "event": "ack", "agent": "alice@reef", "wake_id": "x"},
            {"at": AT, "event": "note", "detail": "again", "migrated": True}])
        self.assertEqual(sum(result.notes.warnings.values()), 2)

    def test_empty_log(self) -> None:
        self.assertEqual(self.convert("event_log.yaml", "")[0]["events"], [])
        self.assertEqual(self.problems("event_log.yaml", "- a: 1\n"), [("unrecognized", "")])
