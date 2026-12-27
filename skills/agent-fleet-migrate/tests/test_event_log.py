#!/usr/bin/env python3
"""Tests for the event log converter."""

from __future__ import annotations

from agent_fleet_migrate import yaml_lite
from support import MigrateCase

AT = "2026-05-01T08:00:00-04:00"
ALICE = "alice@harbor"
SAID = {"prompted": [ALICE, "bob@harbor"], "relays": ALICE}
ASKED = "prompted=alice,bob relays=alice"


def event(name: str, subject: str | None = None, detail: str | None = None, actor: str | None = None, /,
          **data: object) -> dict[str, object]:
    """Return a new event without its time."""
    return {"event": name, **({"subject": subject} if subject else {}), **({"actor": actor} if actor else {}),
            **({"data": data} if data else {}), **({"detail": detail} if detail else {})}


def pool(name: str, detail: str | None = None, /, **data: object) -> dict[str, object]:
    """Return a new event about pool-a."""
    return event(name, "pool-a", detail, pool="pool-a", **data)


METERED = "METER pool-a 2026-05-01T12:00:00Z"
WINDOW = "start=2026-05-01T11:00:00Z resets=2026-05-01T12:00:00Z"
METERS = {
    f"{METERED} ok used=4 {WINDOW}": pool(
        "meter", read_at=AT, result="ok", type="used_percent", used=4, start="2026-05-01T07:00:00-04:00", resets=AT),
    f"{METERED} ok used=4.5 {WINDOW} kind=balance_amount free_resets=1 applicable=true "
    "free_expires=2026-05-01T12:00:00Z dry-run": pool(
        "meter", read_at=AT, result="ok", type="balance_amount", used=4.5, start="2026-05-01T07:00:00-04:00",
        resets=AT, free_resets=1, applicable=True, free_expires=AT, dry_run=True),
    f"{METERED} unreadable: command exited 3 dry-run": pool(
        "meter", "command exited 3", read_at=AT, result="unreadable", error="command_failed", dry_run=True),
    f"{METERED} unreadable: command timed out after 10s": pool(
        "meter", "command timed out after 10s", read_at=AT, result="unreadable", error="command_timeout"),
    f"{METERED} unreadable: output is not UTF-8": pool(
        "meter", "output is not UTF-8", read_at=AT, result="unreadable", error="invalid_output"),
    f"{METERED} ok used=4": event("note", None, f"{METERED} ok used=4"),
}
ALERTS = {
    f"STOP pool-a used=9.5 day_target=9 cap=none {ASKED}": pool("stop", used=9.5, day_target=9, cap=None, **SAID),
    f"BREACH pool-a used=9 day_target=9 cap=8 {ASKED}": pool("breach", used=9, day_target=9, cap=8, **SAID),
    "CARRIED pool-a used=9 day_target=9 cap=none prompted=nobody relays=unconfigured": pool(
        "carried", used=9, day_target=9, cap=None, prompted=[], relays=None),
    "FLOOR pool-a used=9 day_target=9 cap=none target=80 projected={'low': 10.0, 'high': 12.5} "
    f"window_projected=unknown {ASKED}": pool(
        "floor", used=9, day_target=9, cap=None, target=80, projected={"low": 10, "high": 12.5},
        window_projected=None, **SAID),
    f"JUMP pool-a from=1 to=9 minutes=5 {ASKED}": pool("jump", **{"from": 1, "to": 9, "minutes": 5}, **SAID),
    f"SPILL pool-a used=100 spills_to=pool-b {ASKED}": pool("spill", used=100, spills_to="pool-b", **SAID),
    f"AMOUNT pool-a 50 spent=5 budget=10 {ASKED}": pool("amount", percent=50, spent=5, budget=10, **SAID),
    f"AMOUNT-WARN pool-a warn=4 spent=5 {ASKED}": pool("amount_warn", warn=4, spent=5, **SAID),
    f"AMOUNT-STOP pool-a spent=5 cap=5 {ASKED}": pool("amount_stop", spent=5, cap=5, **SAID),
    f"EARLY-RESET pool-a used_before=3 at=2026-05-01T12:00:00Z resets=2026-05-01T12:00:00Z {ASKED}": pool(
        "early_reset", used_before=3, read_at=AT, resets=AT, **SAID),
    f"RESET-USABLE pool-a used=99 available=unknown resets=2026-05-01T12:00:00Z {ASKED}": pool(
        "reset_usable", used=99, available=None, resets=AT, **SAID),
    f"RESET-EXPIRING pool-a available=1 expires=2026-05-01T12:00:00Z {ASKED}": pool(
        "reset_expiring", available=1, expires=AT, **SAID),
    f"WINDOW-DRIFT pool-a length {WINDOW} {ASKED}": pool(
        "window_drift", drift="mismatch", start="2026-05-01T07:00:00-04:00", resets=AT, **SAID),
    f"METER-UP pool-a  {ASKED}": pool("meter_up", **SAID),
    f"METER-DOWN pool-a command exited 1 {ASKED}": pool(
        "meter_down", "command exited 1", reason="command_failed", **SAID),
    f"STOP pool-a used=9 {ASKED}": event("note", None, f"STOP pool-a used=9 {ASKED}"),
    f"TIDE pool-a {ASKED}": event("note", None, f"TIDE pool-a {ASKED}"),
    "STOP pool-a used=9": event("note", None, "STOP pool-a used=9"),
}
BUDGET = {
    "GRANT-REMOVE g-1 by operator": event(
        "budget_end", None, None, "operator@harbor", id="g-1", name="operator@harbor"),
    "GRANT-ADD g-1 pool-a 2.5 2026-05-01T12:00:00Z by operator": event(
        "budget_add", "pool-a", f"until {AT}", "operator@harbor", id="g-1", type="grant", pool="pool-a", value=2.5,
        name="operator@harbor"),
    "BUDGET-ADD h-1 hold pool-a none by alice": event(
        "budget_add", "pool-a", None, ALICE, id="h-1", type="hold", pool="pool-a", value=None, name=ALICE),
    "GRANT-START pool-a g-1 2026-05-01T12:00:00Z used=4": pool("grant_start", grant="g-1", read_at=AT, used=4),
    "NOTIONAL-START pool-a s1 a-b big high 2026-05-01T12:00:00Z used=4": pool(
        "notional_start", seat="s1", kind="a-b", model="big", effort="high", read_at=AT, used=4),
    "BURN pool-a big high 1.5": pool("burn", model="big", effort="high", points_per_hour=1.5),
    "BURN pool-a big high often": event("note", None, "BURN pool-a big high often"),
    "WINDOW-END pool-a used=70 target=100.5 short=30.5": pool("window_end", used=70, target=100.5, short=30.5),
    "DAY-END pool-a used=7 day_target=10": pool("day_end", used=7, day_target=10),
    "METER-COMMAND pool-a by alice old one -> new one": event(
        "meter_command", "pool-a", "old one -> new one", ALICE, pool="pool-a", name=ALICE),
    "DELIVERY pool-a METER-DOWN alice delivered": pool(
        "delivery", alert="meter_down", recipient=ALICE, outcome="delivered"),
    "DELIVERY pool-a STOP alice error-20": pool(
        "delivery", alert="stop", recipient=ALICE, outcome="error", exit_code=20),
    "DELIVERY pool-a STOP alice error: no pane": pool(
        "delivery", "no pane", alert="stop", recipient=ALICE, outcome="error"),
    "BUDGET-OVERRIDE harbor alice pool-a over the line": event(
        "budget_override", ALICE, fleet="harbor", agent=ALICE, pool="pool-a", reason="over the line"),
    "OVER-ALLOCATION harbor alice big": event("over_allocation", ALICE, fleet="harbor", agent=ALICE, backend="big"),
    "BACKEND-SET big lanes old=10 new=16 ruling=x by alice": event(
        "backend_set", "big", None, ALICE, key="lanes", old=10, new=16, ruling="x"),
}
WAKES = {
    "ACK alice wake=20260501-ab": event("ack", ALICE, wake_id="20260501-ab"),
    "OUTCOME alice duty=123 kind=none-needed": event(
        "outcome", ALICE, recipient=ALICE, duty="123", kind="none_needed"),
    "OUTCOME alice duty=123 kind=acted note=two tasks sent": event(
        "outcome", ALICE, "note=two tasks sent", recipient=ALICE, duty="123", kind="acted"),
    "CHECKED alice backlog-review: board": event(
        "checked", ALICE, captain=ALICE, reason="routine_duties", outcome="board"),
    "CHECKED alice blocked:bob: two tasks sent": event(
        "checked", ALICE, "two tasks sent", captain=ALICE, reason="blocked", agent="bob@harbor"),
    "MISS 2 alice stall-likely:bob: operator": event(
        "miss", ALICE, captain=ALICE, reason="stall_likely", agent="bob@harbor", count=2, rung="operator"),
    "MISS 2 alice blocked:w1:p2: operator": event(
        "miss", ALICE, "about w1:p2", captain=ALICE, reason="blocked", count=2, rung="operator"),
    "CHECKED alice hourly-duties: minimum working agents reached": event(
        "checked", ALICE, captain=ALICE, reason="routine_duties", outcome="min_working_reached"),
    "REVIEW-WAKE alice blocked:bob@reef x-1": event(
        "review_wake", ALICE, captain=ALICE, reason="blocked", agent="bob@reef", wake_id="x-1"),
    "REVIEW-WAKE alice work-pending x-1": event(
        "review_wake", ALICE, captain=ALICE, reason="work_pending", wake_id="x-1"),
    "MISS often alice backlog: notice": event("note", None, "MISS often alice backlog: notice"),
    "MISS 2": event("note", None, "MISS 2"),
    "NOTIFY hung:a sent": event("notify", "hung:a", key="hung:a", result="sent"),
    "NOTIFY hung:a skipped: quiet-hours": event(
        "notify", "hung:a", "quiet-hours", key="hung:a", result="skipped", cause="quiet_hours"),
    "NOTIFY hung:a skipped: notify-send not found": event(
        "notify", "hung:a", "notify-send not found", key="hung:a", result="skipped", cause="notifier_missing"),
    "NOTIFY hung:a failed: gone": event("notify", "hung:a", "gone", key="hung:a", result="failed"),
    "DEGRADED budget: meter unreadable; exit 3": event(
        "degraded", "budget", "exit 3", component="budget", condition="meter_unreadable"),
    "RECOVERED budget: meter unreadable": event(
        "recovered", "budget", component="budget", condition="meter_unreadable"),
}
BOB = "bob@harbor"
AGENT_LINES = {
    'fleet-send-exception: "x-1"; target: "w1:p1"; wrapper_error: "said \\"no\\""; result: "delivered"': event(
        "send_exception", id="x-1", target="w1:p1", wrapper_error='said "no"', result="delivered"),
    "agents launch bob pane=w1:p3 session=s-1": event("agent_launch", BOB, pane="w1:p3", session="s-1"),
    "agents stop bob pane=w1:p3 failed": event("agent_stop", BOB, pane="w1:p3", outcome="failed"),
    "agents launch b:b pane=w1:p3": event("note", None, "agents launch b:b pane=w1:p3"),
    "agents lane bob moved /a b to /c": event("agent_lane_move", BOB, agent=BOB, old="/a b", new="/c"),
    "agents lane bob map peer=bob-1 lane=x added=alice": event(
        "agent_lane_map", BOB, agent=BOB, peer="bob-1@harbor", lane="x", added=[ALICE]),
    "agents lane bob map peer=bob-1 lane=x added=none": event(
        "agent_lane_map", BOB, agent=BOB, peer="bob-1@harbor", lane="x", added=[]),
    "agents lane bob watch alice bob to bob-1": event(
        "agent_lane_watch", BOB, agent=BOB, captain=ALICE, old=BOB, new="bob-1@harbor"),
    "agents rename bob policy a.b,c": event("agent_rename_policy", BOB, agent=BOB, keys=["a.b", "c"]),
    "agents trust bob home=/a record=/r": event("agent_trust", BOB, agent=BOB, home="/a", record="/r"),
    'agents set bob role old=absent new="coder"': event(
        "agent_entry_change", BOB, agent=BOB, action="set", key="role", old=None, new="coder"),
    'agents remove bob old={"a": 1} new={"a": ...': event(
        "agent_entry_change", BOB, agent=BOB, action="remove", old={"a": 1}, new='{"a": ...'),
    "seat-new bob in w3: watch add under alice": event(
        "seat_new", BOB, "watch add under alice", agent=BOB, workspace="w3"),
    "Tide is high": event("note", None, "Tide is high"),
    "ACK alice wake=x carried-from event_log.yaml.bak-1-rotate": event("ack", ALICE, wake_id="x"),
}
CASES = {**METERS, **ALERTS, **BUDGET, **WAKES, **AGENT_LINES}


class EventLogTest(MigrateCase):
    def test_lines(self) -> None:
        text = yaml_lite.dumps([f"2026-05-01T12:00:00Z {line}" for line in CASES])
        data, result = self.convert("event_log.yaml", text)
        self.assertEqual(data["kind"], "agent-fleet-event-log")
        self.assertEqual(dict(result.notes.warnings), {("event-agent-unresolved", "w1:p2"): 1})
        for (line, expected), found in zip(CASES.items(), data["events"], strict=True):
            with self.subTest(line=line):
                self.assertEqual(found, {"at": AT, **expected})

    def test_ids_take_the_new_time_form(self) -> None:
        text = yaml_lite.dumps(["2026-05-01T12:00:00Z REVIEW-RETRY alice 20260501T120000Z-ab",
                                "2026-05-01T12:00:00Z BUDGET-END p-day-target-20260501T120000Z-2 by alice"])
        events = self.convert("event_log.yaml", text)[0]["events"]
        self.assertEqual(events[0]["data"],
                         {"captain": ALICE, "wake_id": "20260501T080000-0400-ab"})
        self.assertEqual(events[1]["data"]["id"], "p-day_target-20260501T080000-0400-2")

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
