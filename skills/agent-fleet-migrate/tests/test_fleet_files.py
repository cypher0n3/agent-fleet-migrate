#!/usr/bin/env python3
"""Tests for the monitor state, budget watch, registry, policy, and configuration converters, and the folder move."""

from __future__ import annotations

from pathlib import Path

from agent_fleet_migrate import yaml_lite
from support import FLEET, MigrateCase

STATE = "fleet-monitor/harbor/state.yaml"
WINDOW = "2026-05-01T12:00:00Z|2026-05-08T12:00:00Z"
NOON = "2026-05-01T08:00:00-04:00"
STOPPED = {"daemon.since": NOON, "heartbeat.at": NOON, "heartbeat.next_tick_due": NOON}
OLD_FOLDER = "config/fleet-monitor/harbor"
NEW_FOLDER = "config/agent-fleet/fleets/harbor"
POLICY = f"{NEW_FOLDER}/policy.yaml"

STATUSES = ["in_progress", "in_review", "blocked", "done"]


class MonitorStateTest(MigrateCase):
    def setUp(self) -> None:
        super().setUp()
        self.put(POLICY, "budget: {pools: [{name: p}]}\n")

    def test_seats(self) -> None:
        data, result = self.convert(STATE, """heartbeat: '2026-05-01T12:00:00Z'
next_tick_due: '2026-05-01T12:01:00Z'
unresolved_wakes: [x]
seat_anchor:
  alice: {server_instance: '1', pane_id: 'w1:p1', kind: claude, session: s-1}
  bob: {pane_id: 'w1:p2', kind: codex, session: null}
captains:
  alice:
    agents:
      bob: {pane: 'w1:p2', kind: codex, hash: ab, since: 1777636800.5}
    misses: {carol: 2}
""", given=STOPPED)
        self.assertEqual(data["heartbeat"], {"at": NOON, "next_tick_due": "2026-05-01T08:01:00-04:00"})
        self.assertEqual(data["daemon"]["state"], "stopped")
        seats = data["seats"]
        self.assertEqual(seats["alice@harbor"]["session"], {"state": "known", "id": "s-1"})
        self.assertEqual(seats["alice@harbor"]["anchor"], {
            "server_instance": "1", "pane_id": "w1:p1", "tui": "claude", "session": "s-1"})
        self.assertEqual([seats[f"{name}@harbor"].get("tui") for name in ("alice", "bob", "carol")],
                         ["claude", "codex", None])
        self.assertNotIn("kind", {key for seat in seats.values() for key in (*seat, *seat.get("anchor", {}))})
        bob = seats["bob@harbor"]
        self.assertEqual((bob["session"]["state"], bob["output_hash"], bob["since"], bob["watch"]["state"]),
                         ("unknown", "ab", NOON, "watched"))
        self.assertEqual(seats["carol@harbor"]["watch"], {"state": "missing", "misses": 2})
        self.assertEqual(dict(result.notes.warnings), {("state-dropped", "unresolved_wakes"): 1})

    def test_seat_with_no_name_is_a_gap(self) -> None:
        self.put("config/agent-fleet/fleets/harbor/hang_watch.yaml", "alice: [bob, 'pane:wJ:p6']\ncarol: []\n")
        self.put("config/agent-fleet/fleet-config.yaml", "fleet: harbor\nagents: {alice: {role: captain}, dave: {}}\n")
        self.put("fleet-monitor/harbor/event_log.yaml", "- 2026-05-01T12:00:00Z agents launch erin pane=wJ:p6\n")
        path = self.put(STATE, """heartbeat: '2026-05-01T12:00:00Z'
next_tick_due: '2026-05-01T12:01:00Z'
seat_anchor: {alice: {pane_id: 'w1:p1', kind: claude}}
captains: {alice: {misses: {'pane:wJ:p6': 1}, agents: {'pane:wJ:p6': {pane: 'wJ:p6', kind: pi, hash: ab, since: 1}}}}
""")
        gaps = {(gap["record"], gap["field"]): [(item["value"], item["source"]) for item in gap["candidates"]]
                for result in self.scan() if result.path == path for gap in result.notes.gaps}
        self.assertEqual(gaps[("seat pane:wJ:p6", "name")], [
            ("erin", "event log"), ("bob", "hang watch"), ("dave@harbor", "agents map")])
        fill = self.fill({}, {str(path): {"*": STOPPED, "seat pane:wJ:p6": {"name": "erin"}}})
        result = next(result for result in self.scan(fill=fill) if result.path == path)
        self.assertEqual(result.state, "old")
        self.assertIn("  erin@harbor:\n", result.after.decode("utf-8"))

    def log(self, *lines: str, backup: str = "") -> None:
        """Write an event log, or a rotated backup of one, whose lines begin at the hour given before each text."""
        text = yaml_lite.dumps([f"{line.partition(' ')[0]}:00:00Z {line.partition(' ')[2]}" for line in lines])
        self.put(f"fleet-monitor/harbor/event_log.yaml{backup}", text)

    def state(self, **given: object) -> dict:
        """Return the new state of a fleet whose old state holds nothing."""
        return self.convert(STATE, "captains: {}\n", given={**STOPPED, **given})[0]

    def test_grants(self) -> None:
        self.put("quartermaster/budget-records.yaml", """records:
  - {id: r1, kind: grant, scope: {fleet: harbor}, until: '2026-07-01T00:00:00Z'}
  - {id: r2, kind: grant, scope: {}, until: '2026-07-01T00:00:00Z'}
  - {id: r3, kind: grant, scope: {fleet: reef}, until: '2026-07-01T00:00:00Z'}
  - {id: r4, kind: grant, scope: {}, until: '2026-05-01T00:00:00Z', supersedes: r2}
  - {id: r5, kind: cap, scope: {}}
""")
        self.log("2026-05-01T12 GRANT-ADD a p 2 2026-07-01T00:00:00Z by operator",
                 "2026-05-01T12 GRANT-ADD b p 2 2026-05-02T00:00:00Z by operator",
                 "2026-05-01T12 GRANT-ADD c p 2 2026-07-01T00:00:00Z by operator",
                 "2026-05-01T12 BUDGET-ADD d grant p 2.0 by operator", backup=".bak-1-rotate")
        self.log("2026-05-01T12 GRANT-ADD a p 2 2026-07-01T00:00:00Z by operator carried-from x",
                 "2026-05-01T13 GRANT-START p a 2026-05-01T12:00:00Z used=1.5",
                 "2026-05-01T13 GRANT-REMOVE c by operator",
                 "2026-05-01T13 GRANT-START p r1 2026-05-01T12:00:00Z used=lost")
        unused = {"started_at": None, "baseline": None}
        self.assertEqual(self.gaps(STATE, "captains: {}\n")[("grant r1", "baseline")], [])
        self.assertEqual(self.state(baseline="4")["grants"], {
            "a": {"status": "started", "started_at": NOON, "baseline": 1.5}, "b": {"status": "expired", **unused},
            "c": {"status": "revoked", **unused}, "d": {"status": "granted", **unused},
            "r1": {"status": "started", "started_at": NOON, "baseline": 4}, "r2": {"status": "revoked", **unused}})

    def test_files_converted_before_the_state_are_a_problem(self) -> None:
        self.put("fleet-monitor/harbor/event_log.yaml", "schema: 1\nkind: agent-fleet-event-log\nevents: []\n")
        self.put("quartermaster/budget-records.yaml", "records:\n  - {id: r1, type: grant}\n")
        self.assertEqual([code for code, _ in self.problems(STATE, "captains: {}\n")],
                         ["event-log-already-converted", "budget-records-already-converted"])

    def test_readings(self) -> None:
        self.put("config/agent-fleet/fleets/harbor/policy.yaml",
                 "budget: {pools: [{name: p, window_hours: 24}, {name: q}]}\n")
        window = "start=2026-05-31T00:00:00Z resets=2026-06-01T00:00:00Z"
        moved = "start=2026-05-31T00:00:00Z resets=2026-06-01T02:00:00Z"
        late = "start=2026-06-01T08:00:00Z resets=2026-06-02T08:00:00Z"
        self.log(f"2026-05-31T02 METER p 2026-05-31T02:00:00Z ok used=4 {window}",
                 f"2026-05-31T20 METER p 2026-05-31T20:00:00Z ok used=6.5 {window} free_resets=1 applicable=false "
                 "free_expires=2026-05-01T12:00:00Z",
                 f"2026-05-31T21 METER p 2026-05-31T21:00:00Z ok used=7 {moved}",
                 f"2026-06-01T08 METER p 2026-06-01T08:00:00Z ok used=0 {late}",
                 f"2026-06-01T09 METER p 2026-06-01T09:00:00Z ok used=0 {late} dry-run",
                 "2026-06-01T10 METER p 2026-06-01T10:00:00Z unreadable: command exited 3 dry-run",
                 f"2026-05-31T02 METER q 2026-05-31T02:00:00Z ok used=4 {window}",
                 f"2026-05-31T03 METER q 2026-05-31T03:00:00Z ok used=4 {moved}",
                 "2026-05-31T04 METER q 2026-05-31T04:00:00Z ok used=1 "
                 "start=2026-05-31T03:30:00Z resets=2026-06-01T05:30:00Z kind=balance_amount",
                 "2026-05-31T02 METER r 2026-05-31T02:00:00Z unreadable: no output")
        found = {result.path.name: result for result in self.scan(
            fill=self.fill({}, {str(self.put(STATE, "captains: {}\n")): {"*": STOPPED}}))}["state.yaml"]
        self.assertEqual(found.state, "old")
        data = yaml_lite.loads(found.after.decode("utf-8"))["readings"]
        pool = data["p"]
        self.assertEqual(pool["latest"], {"read_at": "2026-06-01T06:00:00-04:00", "result": "unreadable",
                                          "dry_run": True, "error": "command_failed"})
        self.assertEqual({key: pool[key] and pool[key]["read_at"][5:13] for key in pool if key != "recent"}, {
            "latest": "06-01T06", "latest_ok": "06-01T05", "latest_live": "06-01T04", "latest_settled": "06-01T05",
            "last_no_drift": "06-01T05", "day_start": "06-01T04"})
        self.assertEqual([(item["read_at"][5:13], item.get("drift"), item.get("early_reset"))
                          for item in pool["recent"]],
                         [("05-31T16", "none", False), ("05-31T17", "mismatch", False), ("06-01T04", "none", False),
                          ("06-01T06", None, None)])
        self.assertEqual({key: pool["recent"][0][key] for key in ("used", "free_resets", "applicable", "free_expires")},
                         {"used": 6.5, "free_resets": 1, "applicable": False, "free_expires": NOON})
        self.assertEqual((data["q"]["latest"]["drift"], data["q"]["latest"]["early_reset"]), ("none", True))
        self.assertEqual(data["q"]["last_no_drift"]["used"], 1)
        self.assertEqual([data[name]["latest_ok"]["type"] for name in ("p", "q")], ["used_percent", "balance_amount"])
        self.assertIsNone(data["r"]["latest_ok"])

    def test_a_moved_window(self) -> None:
        self.log("2026-05-31T02 METER p 2026-05-31T02:00:00Z ok used=4 "
                 "start=2026-05-31T00:00:00Z resets=2026-06-01T00:00:00Z",
                 "2026-05-31T03 METER p 2026-05-31T03:00:00Z ok used=5 "
                 "start=2026-05-31T00:00:00Z resets=2026-06-01T02:00:00Z")
        pool = self.state()["readings"]["p"]
        self.assertEqual((pool["latest"]["drift"], pool["last_no_drift"]["used"]), ("moved", 4))

    def test_small_shifts_of_a_window_add_up_to_a_move(self) -> None:
        self.log(*(f"2026-05-31T0{hour} METER p 2026-05-31T0{hour}:00:00Z ok used={hour} "
                   f"start=2026-05-31T00:00:00Z resets=2026-06-01T0{hour - 2}:{minutes}:00Z"
                   for hour, minutes in ((2, "00"), (3, "00"), (4, "00"))))
        recent = self.state()["readings"]["p"]
        self.assertEqual((recent["latest"]["drift"], recent["last_no_drift"]["used"]), ("moved", 3))

    def test_notional_work(self) -> None:
        self.put(POLICY, f"captains: [{{name: alice, work_area: '{self.root}'}}]\n"
                         "work: {todos: agents/_data/todos.yaml}\nbudget: {pools: [{name: p}, {name: q}]}\n")
        tasks = self.put("agents/_data/todos.yaml", """todos:
  - {id: a, status: in_progress, tags: [notional], claimed_by: s1}
  - id: b
    status: pending
    subtasks:
      - {id: c, status: in_progress, tags: [notional], assignee: {kind: agent, name: s2}}
""")
        self.log("2026-05-01T10 METER p 2026-05-01T10:00:00Z ok used=1 "
                 "start=2026-05-01T00:00:00Z resets=2026-05-01T12:00:00Z",
                 "2026-05-01T10 NOTIONAL-START p s1 claude big high 2026-05-01T10:00:00Z used=1",
                 "2026-05-01T11 NOTIONAL-START p s2 claude big high 2026-05-01T11:00:00Z used=2",
                 "2026-05-01T11 NOTIONAL-START p gone claude big high 2026-05-01T09:00:00Z used=2",
                 *(f"2026-05-01T12 BURN p big high {rate}" for rate in range(12)),
                 "2026-05-01T12 BURN q big low 1.5")
        path = self.put(STATE, "captains: {}\n")
        gaps = next(result for result in self.scan() if result.path == path).notes.gaps
        self.assertEqual([(gap["record"], gap["candidates"][0]["value"]) for gap in gaps if gap["field"] == "resets"],
                         [("notional seat s2", NOON)])
        fill = self.fill({}, {str(path): {"*": {**STOPPED, "resets": NOON}}})
        after = next(result for result in self.scan(fill=fill) if result.path == path).after
        pools = yaml_lite.loads(after.decode("utf-8"))["notional"]
        self.assertEqual(pools["q"], {"seats": {}, "burn_check": None, "burn": {"big": {"low": [1.5]}}})
        pool = pools["p"]
        start = {"started_at": "2026-05-01T06:00:00-04:00", "used": 1, "resets": NOON}
        self.assertEqual(pool["burn_check"], start)
        self.assertEqual(pool["seats"]["s1"], {"tui": "claude", "model": "big", "effort": "high", **start})
        self.assertEqual(list(pool["seats"]), ["s1", "s2"])
        self.assertEqual(pool["burn"], {"big": {"high": list(range(2, 12))}})
        self.assertEqual(self.scan(path, fill=fill)[0].after, after)  # the policy and its task file are not named
        tasks.unlink()
        given = {**STOPPED, "task_status": "done"}
        fill = self.fill({}, {str(path): {"*": given, "notional seat s1": {"task_status": "blocked"}}})
        self.assertEqual(self.gaps(STATE, "captains: {}\n")[("notional seat s1", "task_status")], STATUSES)
        data = yaml_lite.loads(self.scan(path, fill=fill)[0].after.decode("utf-8"))
        self.assertEqual(list(data["notional"]["p"]["seats"]), ["s1"])

    def test_a_task_status_that_is_no_status_is_a_problem(self) -> None:
        self.log("2026-05-01T10 NOTIONAL-START p s1 claude big high 2026-05-01T10:00:00Z used=1")
        path = self.root / STATE
        fill = self.fill({}, {str(path): {"*": {**STOPPED, "resets": NOON, "task_status": "in-progress"}}})
        self.assertIn(("unknown-status", "notional seat s1: in-progress"),
                      self.problems(STATE, "captains: {}\n", fill=fill))

    def test_a_policy_that_names_no_task_file_leaves_notional_work_a_gap(self) -> None:
        self.put(POLICY, "admiral: {name: alice}\nbudget: {pools: [{name: p}]}\n")
        self.log("2026-05-01T10 NOTIONAL-START p s1 claude big high 2026-05-01T10:00:00Z used=1")
        self.assertEqual(self.gaps(STATE, "captains: {}\n")[("notional seat s1", "task_status")], STATUSES)

    def test_paused_notional_work_keeps_its_record_and_its_burn_check(self) -> None:
        self.put(POLICY, f"captains: [{{name: alice, work_area: '{self.root}'}}]\nbudget: {{pools: [{{name: p}}]}}\n")
        self.log(*(f"2026-05-01T1{hour} NOTIONAL-START p s{hour} claude big high 2026-05-01T1{hour}:00:00Z used={hour}"
                   for hour in range(3)))
        path = self.put(STATE, "captains: {}\n")
        fill = self.fill({}, {str(path): {"*": {**STOPPED, "resets": NOON}}})
        for statuses, seats, first in ((("blocked", "in_review", "in_progress"), ["s0", "s1", "s2"], 1),
                                       (("done", "blocked", "blocked"), ["s1", "s2"], 1),
                                       (("done", "pending", "done"), [], None)):
            self.put("agents/_data/todos.yaml", "todos:\n" + "".join(
                f"  - {{id: t{number}, status: {status}, tags: [notional], assignee: s{number}}}\n"
                for number, status in enumerate(statuses)))
            pool = yaml_lite.loads(self.scan(path, fill=fill)[0].after.decode("utf-8"))["notional"].get("p", {})
            with self.subTest(statuses=statuses):
                self.assertEqual(list(pool.get("seats", {})), seats)
                self.assertEqual((pool.get("burn_check") or {}).get("used"), first)

    def test_without_a_policy_the_window_length_is_a_gap(self) -> None:
        self.put(POLICY, "- not a policy\n")
        self.log("2026-05-01T12 METER p 2026-05-01T12:00:00Z ok used=1 "
                 "start=2026-04-29T12:00:00Z resets=2026-05-02T12:00:00Z")
        path = self.put(STATE, "captains: {}\n")
        self.assertIn(("pool p", "window_hours"), self.gaps(STATE, "captains: {}\n"))
        for given, drift in (("24", "mismatch"), ("none", "none")):
            with self.subTest(given=given):
                fill = self.fill({}, {str(path): {"*": {**STOPPED, "window_hours": given}}})
                data = yaml_lite.loads(self.scan(path, fill=fill)[0].after.decode("utf-8"))
                self.assertEqual(data["readings"]["p"]["latest"]["drift"], drift)
        self.put(POLICY, "budget: [\n")
        self.assertIn(("pool p", "window_hours"), self.gaps(STATE, "captains: {}\n"))

    def test_two_seats_with_one_name_are_a_problem(self) -> None:
        text = """seat_anchor:
  bob: {pane_id: 'w1:p1', kind: claude}
  'pane:w1:p2': {pane_id: 'w1:p2', kind: claude}
  'pane:w1:p3': {pane_id: 'w1:p3', kind: claude}
"""
        path = self.put(STATE, text)
        for first, second, taken in (("carol", "carol", "carol@harbor: w1:p2, w1:p3"),
                                     ("bob", "carol", "bob@harbor: bob, w1:p2")):
            with self.subTest(taken=taken):
                fill = self.fill({}, {str(path): {"*": STOPPED, "seat pane:w1:p2": {"name": first},
                                                  "seat pane:w1:p3": {"name": second}}})
                self.assertEqual(self.problems(STATE, text, fill=fill), [("seat-name-taken", taken)])

    def test_notes_and_send_exceptions(self) -> None:
        self.put("agents/_data/decisions.yaml", """meta: {}
answered: []
open:
  - {letter: A, key: 'note:harbor:a:1', context: "Text\\n\\nLevel: urgent"}
  - {letter: B, key: 'note:harbor:a:2', context: "Text\\n\\nLevel: fyi"}
  - {letter: C, key: other}
""")
        sent = 'fleet-send-exception: "x"; target: "w1:p1"; wrapper_error: "none"; result: '
        self.log("2026-05-01T12 NOTIFY note:harbor:a:1 sent", "2026-05-01T12 NOTIFY note:harbor:a:0 sent",
                 "2026-05-31T20 NOTIFY note:harbor:a:2 skipped: quiet hours",
                 "2026-05-31T21 NOTIFY note:harbor:a:3 skipped: rate limit, dropped",
                 "2026-05-31T22 NOTIFY hung:a failed: no display", "2026-05-01T12 NOTIFY note:harbor:a:1 sent",
                 f'2026-05-01T11 {sent}"unknown"', f'2026-05-01T12 {sent}"delivered"')
        path = self.put(STATE, "captains: {}\n")
        gaps = next(result for result in self.scan() if result.path == path).notes.gaps
        self.assertEqual([gap["record"] for gap in gaps if gap["field"] == "level"], ["note note:harbor:a:3"])
        fill = self.fill({}, {str(path): {"*": {**STOPPED, "level": "fyi"}}})
        result = next(result for result in self.scan(fill=fill) if result.path == path)
        data = yaml_lite.loads(result.after.decode("utf-8"))
        held = "2026-05-31T16:00:00-04:00"
        self.assertEqual(data["notes"], {
            "last_shown": {"urgent": NOON}, "held": [{"key": "note:harbor:a:2", "at": held, "cause": "quiet_hours"}],
            "recent": [{"at": held, "level": "fyi", "result": "skipped"},
                       {"at": "2026-05-31T17:00:00-04:00", "level": "fyi", "result": "skipped"}]})
        self.assertEqual({key: item["state"] for key, item in data["notifications"].items()}, {
            "note:harbor:a:1": "sent", "note:harbor:a:0": "sent", "note:harbor:a:2": "held_quiet_hours",
            "note:harbor:a:3": "dropped", "hung:a": "failed"})
        self.assertEqual(data["send_exceptions"], {
            "x": {"target": "w1:p1", "wrapper_error": "none", "result": "delivered", "at": NOON}})
        self.assertEqual(list(result.notes.warnings), [("note-level-unknown", "note:harbor:a:0")])

    def test_empty_event_log(self) -> None:
        self.put("fleet-monitor/harbor/event_log.yaml", "")
        self.assertEqual(self.convert(STATE, "captains: {}\n", given=STOPPED)[0]["grants"], {})


class BudgetWatchTest(MigrateCase):
    def setUp(self) -> None:
        super().setUp()
        self.put(POLICY, "budget: {pools: [{name: p}]}\n")

    def test_newest_finished_window(self) -> None:
        for fleet, hour, used in (("harbor", 11, 70), ("reef", 12, 79)):
            self.put(f"fleet-monitor/{fleet}/event_log.yaml",
                     f"- 2026-05-01T{hour}:00:00Z WINDOW-END p used={used} target=100.5 short=21.5\n")
        data, _ = self.convert("quartermaster/budget-watch.yaml", "pools: {p: {down: false}, q: {down: false}}\n")
        self.assertEqual(data["pools"]["p"]["last_window"], {"at": NOON, "used": 79, "target": 100.5, "short": 21.5})
        self.assertIsNone(data["pools"]["q"]["last_window"])

    def test_file(self) -> None:
        window = f"start={WINDOW.replace('|', ' resets=')}"
        longer = "start=2026-05-01T12:00:00Z resets=2026-05-08T14:00:00Z"
        self.put("fleet-monitor/harbor/event_log.yaml", yaml_lite.dumps([
            f"2026-05-01T12:30:00Z METER p 2026-05-01T12:30:00Z ok used=1 {window}",
            "2026-05-01T12:30:09Z STOP p used=1 prompted=alice",
            f"2026-05-01T13:00:00Z METER p 2026-05-01T13:00:00Z ok used=2 {longer}",
            "2026-05-01T13:00:02Z WINDOW-DRIFT p moved prompted=alice",
            "2026-05-01T14:00:00Z AMOUNT p 80 prompted=alice"]))
        alert = ("day: '2026-05-01', pool: p, scope: '', line: 1, values: {}, "
                 "outcomes: {alice: delivered, bob: error-12, operator: 'error: gone'}, complete: false, logged: true, "
                 "inbox: false")
        done, unsent = alert.replace("complete: false", "complete: true"), alert.replace("alice: delivered, ", "")
        data, _ = self.convert("quartermaster/budget-watch.yaml", f"""pools:
  p:
    last_sample: {{used: 1, read_at: '2026-05-01T12:45:00Z', window: '{WINDOW}'}}
    book:
      a: {{window: '{WINDOW}', recipients: [alice, bob, carol], workers: [bob], kind: STOP,
        text: "STOP p used=1 prompted=alice\\nMore", {alert}}}
      b: {{window: '{WINDOW}|2026-05-01T12:30:00Z', recipients: [], kind: JUMP, text: x, {done}}}
      c: {{window: '2026-05-01T12:40:00Z', recipients: [], kind: METER-DOWN, text: x, {unsent}}}
      d: {{window: 'moved|{WINDOW.replace("08T12", "08T14")}', recipients: [], kind: WINDOW-DRIFT,
        text: WINDOW-DRIFT p moved prompted=alice, {alert}}}
    amount_markers:
      'STOP|{WINDOW}||None': {{day: '2026-05-01', window: '{WINDOW}'}}
      'AMOUNT|{WINDOW}|big|80.0': {{day: '2026-05-01', window: '{WINDOW}'}}
  q: {{}}
""".replace(",\n        ", ", "))
        pool = data["pools"]["p"]
        steady = {"start": NOON, "resets": "2026-05-08T08:00:00-04:00", "read_at": "2026-05-01T08:30:00-04:00",
                  "drift": "none", "early_reset": False}
        sampled = "2026-05-01T08:45:00-04:00"
        self.assertEqual(pool["last_sample"], {"used": 1, "read_at": sampled, "window": {**steady, "read_at": sampled}})
        moved = {**steady, "read_at": "2026-05-01T10:00:00-04:00", "drift": "moved"}
        self.assertEqual(pool["amount_markers"], [
            {"type": "STOP", "scope": "", "line": None, "day": "2026-05-01", "window": steady, "alert_window": steady},
            {"type": "AMOUNT", "scope": "big", "line": 80.0, "day": "2026-05-01", "window": moved,
             "alert_window": moved}])
        first, second, third, fourth = pool["book"].values()
        self.assertEqual(first["recipients"], [
            {"recipient": "alice@harbor", "outcome": "delivered", "exit_code": None},
            {"recipient": "bob@harbor", "outcome": "error", "exit_code": 12},
            {"recipient": "carol@harbor", "outcome": None, "exit_code": None},
            {"recipient": "operator@harbor", "outcome": "error", "exit_code": None}])
        self.assertEqual((first["state"], first["steps_done"], first["workers"]),
                         ("partly_delivered", ["logged"], [{"recipient": "bob@harbor"}]))
        self.assertEqual((first["window"], second["state"], second["window"]), (steady, "delivered", steady))
        self.assertEqual((third["state"], third["window"]),
                         ("pending", steady))
        self.assertEqual(fourth["window"], {**steady, "resets": "2026-05-08T10:00:00-04:00", "drift": "moved",
                                            "read_at": "2026-05-01T09:00:00-04:00"})
        self.assertFalse({"complete", "logged", "inbox", "outcomes"} & first.keys())

    def test_window_of_another_length_than_the_policy_says(self) -> None:
        self.put("config/agent-fleet/fleets/harbor/policy.yaml", "budget: {pools: [{name: p, window_hours: 24}]}\n")
        self.put("fleet-monitor/harbor/event_log.yaml", yaml_lite.dumps([
            "2026-05-01T12:00:00Z METER p 2026-05-01T12:00:00Z ok used=1 "
            "start=2026-04-29T12:00:00Z resets=2026-05-02T12:00:00Z"]))
        path = self.put("quartermaster/budget-watch.yaml", f"""pools:
  p: {{last_sample: {{used: 1, read_at: '2026-05-01T12:00:00Z', window: '{WINDOW.replace("08", "02")}'}}}}
""")
        after = next(result for result in self.scan() if result.path == path).after
        self.assertEqual(yaml_lite.loads(after.decode("utf-8"))["pools"]["p"]["last_sample"]["window"], {
            "start": NOON, "resets": "2026-05-02T08:00:00-04:00", "read_at": NOON, "drift": "mismatch",
            "early_reset": False})

    def test_window_that_no_reading_explains_is_a_gap(self) -> None:
        self.put("fleet-monitor/harbor/event_log.yaml", yaml_lite.dumps([
            f"2026-05-01T12:30:00Z METER p 2026-05-01T12:30:00Z ok used=1 start={WINDOW.replace('|', ' resets=')}"]))
        alert = ("day: '2026-05-01', pool: p, scope: '', line: 1, values: {}, recipients: [], outcomes: {}, "
                 "complete: false, logged: false, inbox: false, text: x")
        text = f"""pools:
  p:
    last_sample: {{used: 1, read_at: '2026-05-01T12:45:00Z', window: '2026-05-01T00:00:00Z|2026-05-02T00:00:00Z'}}
    book:
      a: {{kind: STOP, window: '{WINDOW}', {alert}}}
      b: {{kind: WINDOW-DRIFT, window: 'length|{WINDOW}', {alert}}}
  q:
    book:
      a: {{kind: METER-DOWN, window: '2026-05-01T12:00:00Z', {alert}}}
"""
        read = "2026-05-01T08:30:00-04:00"
        sides = {("pool q alert a", f"window.{key}"): []
                 for key in ("start", "resets", "read_at", "drift", "early_reset")}
        name = "quartermaster/budget-watch.yaml"
        self.assertEqual(self.gaps(name, text), {
            ("pool p", "window.drift"): [], ("pool p", "window.early_reset"): [],
            ("pool p alert a", "window.read_at"): [read], ("pool p alert a", "window.drift"): [],
            ("pool p alert a", "window.early_reset"): [], ("pool p alert b", "window.read_at"): [read],
            ("pool p alert b", "window.early_reset"): [], **sides})
        data, _ = self.convert(name, text, given={"window.read_at": read, "window.start": NOON, "window.resets": NOON,
                                                  "window.drift": "moved", "window.early_reset": "true"})
        book = data["pools"]["p"]["book"]
        self.assertEqual((book["a"]["window"]["drift"], book["a"]["window"]["early_reset"]), ("none", False))
        self.assertEqual((book["b"]["window"]["drift"], book["b"]["window"]["early_reset"]), ("mismatch", False))
        self.assertEqual(data["pools"]["q"]["book"]["a"]["window"], {
            "start": NOON, "resets": NOON, "read_at": read, "drift": "moved", "early_reset": True})


class HostFilesTest(MigrateCase):
    def test_budget_records(self) -> None:
        scope = "scope: {}, source: {text: x, date: '2026-05-01'}"
        data, _ = self.convert("quartermaster/budget-records.yaml", f"""records:
  - {{id: p-day-target-20260501T120000Z, pool: p, kind: day-target, value: 4.5, day: '2026-05-01', {scope},
      set_by: {{role: admiral, name: alice, pane: 'w1:p1'}}, set_at: '2026-05-01T12:00:00Z', due: start+24h}}
  - {{id: p-day-target-20260501T120000Z-2, pool: p, kind: day-target, value: 5.5, day: '2026-05-01', {scope},
      set_by: {{role: operator, name: operator, pane: outside herdr}}, set_at: '2026-05-01T12:00:00Z',
      until: '2026-05-01T12:00:00Z', due: '2026-05-01T12:00:00Z', supersedes: p-day-target-20260501T120000Z}}
  - {{id: own, pool: p, kind: hold, {scope}, set_by: {{role: admiral, name: alice, pane: 'w1:p1'}},
      set_at: '2026-05-01T12:00:00Z'}}
""".replace(",\n      ", ", "))
        first, second, third = data["records"]
        self.assertEqual((first["id"], first["type"], first["set_by"], first["due"]), (
            "p-day_target-20260501T080000-0400", "day_target",
            {"address": "alice@harbor", "role": "admiral", "pane": "w1:p1"}, "start+24h"))
        self.assertEqual((second["supersedes"], second["set_by"]["pane"], second["until"], second["due"]),
                         (first["id"], None, NOON, NOON))
        self.assertEqual(third["id"], "own")

    def test_seat_lists(self) -> None:
        seat = "seats:\n" \
               "  - {fleet: harbor, agent: bob, backend: b, pane: 'w1:p2', started_at: '2026-05-01T12:00:00Z'}\n"
        for name, key in (("backend-seats", "seats"), ("temp-agents", "agents")):
            with self.subTest(name=name):
                data, _ = self.convert(f"quartermaster/{name}.yaml", seat)
                self.assertEqual((data["kind"], data[key][0]["started_at"]), (f"agent-fleet-{name}", NOON))

    def test_hang_watch(self) -> None:
        text = "alice:\n  - bob\n  - w1:p9\n  - pane:wJ:p6\n  - {name: carol}\ncarol: []\n"
        data, _ = self.convert("fleets/harbor/hang_watch.yaml", text)
        self.assertEqual(data["captains"], {
            "alice": [{"name": "bob"}, {"pane": "w1:p9"}, {"pane": "wJ:p6"}, {"name": "carol"}], "carol": []})

    def test_check_in_result_is_left_for_the_next_check_in(self) -> None:
        result = self.scan(self.put("quartermaster/pace.yaml", "generated_at: '2026-05-01T12:00:00Z'\n"))[0]
        self.assertEqual((result.state, list(result.notes.warnings)), ("unused", [("next-check-in-replaces-it", "")]))
        text = f"schema: 1\nkind: agent-fleet-pace\ngenerated_at: {NOON}\n"
        result = self.scan(self.put("quartermaster/pace.yaml", text))[0]
        self.assertEqual(result.state, "current")


class RegistryAndPolicyTest(MigrateCase):
    def test_registry(self) -> None:
        entry = "  - {{name: {}, status: {}}}\n"
        text = "backends:\n" + entry.format("a", "available") + entry.format("b", "reserved")
        self.assertEqual(set(self.gaps("backends.yaml", text)), {
            ("backend a", "set_by"), ("backend a", "set_at"), ("backend b", "set_by"), ("backend b", "set_at"),
            ("backend b", "reserved_for")})
        away = "backends:\n  - {name: a, status: away, away_until: '2026-05-01T08:00:00-04:00'}\n"
        self.assertEqual(set(self.gaps("backends.yaml", away)), {("backend a", "set_by"), ("backend a", "set_at")})
        given = {"set_by": "operator", "set_at": NOON, "reserved_for": "reef"}
        data, _ = self.convert("backends.yaml", text, given=given)
        self.assertEqual(data["kind"], "agent-fleet-backend-registry")
        self.assertEqual(data["backends"][1], {"name": "b", "status": "reserved", "reserved_for": "reef",
                                               "set_by": "operator@harbor", "set_at": NOON})
        text = f"backends:\n  - {{name: a, status: available, set_by: operator@harbor, set_at: '{NOON}'}}\n"
        self.assertEqual(self.convert("backends.yaml", text)[0]["backends"][0]["set_at"], NOON)
        text = (f"backends:\n  - {{name: a, status: available, set_by: operator@harbor, set_at: '{NOON}', kinds: "
                "[codex], load: {kind: ollama_ps, path: /api/ps}}\n")
        backend = self.convert("backends.yaml", text)[0]["backends"][0]
        self.assertEqual((backend["tuis"], backend["load"]), (["codex"], {"type": "ollama_ps", "path": "/api/ps"}))
        self.assertEqual(self.problems("backends.yaml", "backends:\n" + entry.format("c", "odd")),
                         [("unknown-status", "backend c: odd")])

    def test_policy(self) -> None:
        data, result = self.convert("fleets/harbor/policy.yaml", """leads:
  - {name: alice, lead_anchor: x}
coordinator: {name: bob, role: Coordinator}
coordinator_lead: alice
prompting: {duty_seconds: 60, review_seconds: 5}
no_idle: {missing_lead_refire_hours: 2}
budget:
  grants:
    - granted_by: {name: bob, role: admiral}
    - {id: g}
backends: {registry: /home/user/.config/fleet-monitor/harbor/backends.yaml}
""")
        self.assertEqual(data["captains"], [{"name": "alice", "captain_anchor": "x"}])
        self.assertEqual(data["quartermaster"], {"name": "bob", "role": "quartermaster"})
        self.assertEqual(data["prompting"], {"duty_seconds": 60})
        self.assertEqual(dict(result.notes.warnings), {
            ("setting-dropped", "quartermaster_captain: alice"): 1, ("setting-dropped", "review_seconds: 5"): 1})
        self.assertEqual(data["no_idle"], {"missing_captain_refire_hours": 2})
        self.assertEqual(data["backends"]["registry"],
                         "/home/user/.config/agent-fleet/fleets/harbor/backends.yaml")
        for backends in ("{registry: /srv/backends.yaml}", "{limit: 1}"):
            data, _ = self.convert("fleets/harbor/policy.yaml", f"backends: {backends}\n")
            self.assertNotIn("agent-fleet/", str(data["backends"]))
        self.assertEqual(self.problems("fleets/harbor/policy.yaml", "leads: [a]\ncaptains: []\n"),
                         [("rename-conflict", "leads: ['a'], captains: []")])


class ConfigurationTest(MigrateCase):
    def test_roles(self) -> None:
        data, _ = self.convert("agents/fleets.yaml", """fleets:
  harbor:
    meta: {pin_owner: lead}
    agents:
      alice: {role: lead}
      bob: null
""")
        self.assertEqual(data["fleets"]["harbor"],
                         {"meta": {"pin_owner": "captain"}, "agents": {"alice": {"role": "captain"}, "bob": None}})

    def test_a_map_without_roles_asks_for_each(self) -> None:
        self.put(POLICY, "leads: [{name: alice}]\nadmiral: {name: bob}\n")
        text = "fleet: harbor\nagents:\n  alice: {purpose: Plans}\n  bob:\n  captain: {tui: codex, role: null}\n"
        name = "agents/fleet-config.yaml"
        self.assertEqual(self.gaps(name, text), {
            ("agent alice@harbor", "role"): ["captain"], ("agent bob@harbor", "role"): ["admiral"],
            ("agent captain@harbor", "role"): []})
        self.assertEqual(self.gaps(name, "agents: {alice: {}}\n", fleet=None), {("agent alice", "role"): []})
        path = self.put(name, text)
        policy = str(self.root / POLICY)
        gaps = self.scan(path)[0].notes.gaps
        self.assertEqual([gap["checked"] for gap in gaps], [[str(path), policy]] * 3)
        self.assertEqual([gap["candidates"] for gap in gaps], [
            [{"value": "captain", "source": policy}], [{"value": "admiral", "source": policy}], []])
        fill = self.fill({}, {str(path): {"*": {"role": "builder"}, "agent bob@harbor": {"role": "admiral"}}})
        data = yaml_lite.loads(self.scan(path, fill=fill)[0].after.decode("utf-8"))
        self.assertEqual(data["agents"], {
            "alice": {"role": "builder", "purpose": "Plans"}, "bob": {"role": "admiral"},
            "captain": {"role": "builder", "tui": "codex"}})

    def test_a_role_gap_without_a_policy_names_the_folders_searched(self) -> None:
        path = self.put("agents/fleet-config.yaml", "agents: {alice: {}}\n")
        folders = [str(self.root / "config" / name) for name in ("agent-fleet/fleets", "fleet-monitor")]
        for settings, searched in (({}, folders), ({"config_home": None}, [])):
            gap = self.scan(path, fleet=None, **settings)[0].notes.gaps[0]
            self.assertEqual((gap["checked"], gap["candidates"]), ([str(path), *searched], []))

    def test_an_entry_that_is_no_mapping_breaks_the_format(self) -> None:
        for text in ("agents: {alice: codex}\n", "agents: {alice: codex, bob: {}}\n",
                     "agents: {alice: codex, bob: {role: x}}\n"):
            result = self.scan(self.put("agents/fleet-config.yaml", text))[0]
            self.assertEqual(result.notes.gaps, [])
            self.assertEqual(list(result.notes.problems), [("breaks-format", "$.agents.alice: not a mapping")])

    def test_agent_entries_name_their_tui(self) -> None:
        text = "fleet: harbor\nkinds: {sail: {command: sail}}\nagents:\n  alice:\n"
        text += "    kind: codex  # for now\n    role: x\n"
        path = self.put("agents/fleet-config.yaml", text)
        after = self.scan(path)[0].after.decode("utf-8")
        data = yaml_lite.loads(after)
        self.assertEqual((data["tuis"], data["agents"]), (
            {"sail": {"command": "sail"}}, {"alice": {"tui": "codex", "role": "x"}}))
        self.assertIn("tui: codex  # for now", after)

    def test_a_key_under_both_names(self) -> None:
        entry = "agents:\n  alice:\n    # old\n    kind: codex  # now\n    # new\n    tui: {}  # kept\n    role: x\n"
        path = self.put("agents/fleet-config.yaml", entry.format("codex"))
        after = self.scan(path)[0].after.decode("utf-8")
        self.assertTrue(after.endswith("    # old\n    # new\n    tui: codex  # kept  # now\n    role: x\n"), after)
        self.assertEqual(self.problems("agents/fleet-config.yaml", entry.format("claude")),
                         [("rename-conflict", "kind: codex, tui: claude")])

    def test_kinds_file_is_merged_and_removed(self) -> None:
        kinds = self.put("agent-kinds.yaml", "agent_kinds:\n  oar: {command: oar}\n")
        config = self.put("agents/fleet-config.yaml", "fleet: harbor\nkinds:\n  sail: {command: sail}\n")
        backups = self.root / "backups"
        self.assertIn("is inside", self.run_cli("apply", "--force", "--backup-dir", backups, self.root)[2])
        self.assertFalse(backups.exists())
        status, report, _ = self.run_cli("apply", "--force", "--backup-dir", backups, config)
        self.assertEqual((status, report["summary"]), (0, {"files": 1, "converted": 1}))
        self.assertFalse(kinds.exists())
        self.assertIn("oar: {command: oar}", next(backups.rglob("agent-kinds.yaml")).read_text().replace("\n    ", " "))
        self.assertIn("command: oar", config.read_text())
        self.put("agent-kinds.yaml", "agent_kinds:\n  sail: {command: other}\n")
        config.write_text("kinds:\n  sail: {command: sail}\n")
        self.assertEqual(self.scan(config)[0].notes.problems.total(), 1)
        config.unlink()
        self.assertEqual(self.problems("agent-kinds.yaml", "agent_kinds: {}\n"), [("kinds-without-configuration", "")])


class OldFolderTest(MigrateCase):
    def setUp(self) -> None:
        super().setUp()
        self.old = self.root / OLD_FOLDER
        self.new = self.root / NEW_FOLDER
        self.put(f"{OLD_FOLDER}/policy.yaml", "leads: []\n")
        self.job = self.put(f"{OLD_FOLDER}/launchd/fleet-monitor.harbor.plist",
                            f"<string>{self.old}/policy.yaml</string>")
        self.put(f"{OLD_FOLDER}/hang_watch.yaml", "alice: [bob]\n")
        self.put(f"{OLD_FOLDER}/notes.txt", "kept\n")

    def apply(self, *switches: str) -> tuple[int, dict | None, str]:
        return self.run_cli("apply", "--force", *switches, "--fleet", FLEET, "--backup-dir", self.root / "backups",
                            self.root / "config")

    def test_folder_moves_whole(self) -> None:
        status, _, error = self.apply()
        self.assertEqual(status, 1)
        self.assertIn("--jobs-unloaded", error)
        self.assertTrue(self.job.exists())
        status, report, _ = self.apply("--jobs-unloaded")
        self.assertEqual((status, report["summary"]), (0, {"files": 4, "converted": 4}))
        self.assertFalse(self.old.parent.exists())
        self.assertIn("captains: []", (self.new / "policy.yaml").read_text())
        self.assertIn("kind: agent-fleet-hang-watch", (self.new / "hang_watch.yaml").read_text())
        self.assertEqual((self.new / "launchd" / self.job.name).read_text(), f"<string>{self.new}/policy.yaml</string>")
        moved = {Path(item["path"]).name: item for item in report["files"]}
        self.assertEqual(moved["policy.yaml"]["new_path"], str(self.new / "policy.yaml"))
        self.assertEqual(moved[self.job.name]["warnings"][0]["code"], "launchd-job")
        self.assertEqual(self.run_cli("check", self.root / "config")[0], 0)

    def test_binary_job_moves_as_it_is(self) -> None:
        self.job.write_bytes(b"bplist\xff")
        self.assertEqual(self.apply("--jobs-unloaded")[0], 0)
        self.assertEqual((self.new / "launchd" / self.job.name).read_bytes(), b"bplist\xff")

    def test_link_is_a_problem(self) -> None:
        (self.old / "link").symlink_to(self.job)
        self.assertEqual(self.apply("--jobs-unloaded")[0], 1)
        self.assertTrue(self.old.exists())

    def test_old_folder_beside_a_new_one_is_left(self) -> None:
        self.new.mkdir(parents=True)
        status, report, _ = self.apply()
        self.assertEqual((status, report["summary"]), (0, {"files": 4, "unused": 4}))
        self.assertTrue(self.job.exists())
