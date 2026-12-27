#!/usr/bin/env python3
"""Tests for the monitor state, budget watch, registry, policy, and configuration converters, and the folder move."""

from __future__ import annotations

from pathlib import Path

from support import FLEET, MigrateCase

STATE = "fleet-monitor/harbor/state.yaml"
WINDOW = "2026-05-01T12:00:00Z|2026-05-08T12:00:00Z"
NOON = "2026-05-01T08:00:00-04:00"
STOPPED = {"daemon.since": NOON, "heartbeat.at": NOON, "heartbeat.next_tick_due": NOON}
OLD_FOLDER = "config/fleet-monitor/harbor"
NEW_FOLDER = "config/agent-fleet/fleets/harbor"


class MonitorStateTest(MigrateCase):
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
        self.assertEqual(seats["alice@harbor"]["anchor"]["pane_id"], "w1:p1")
        bob = seats["bob@harbor"]
        self.assertEqual((bob["session"]["state"], bob["output_hash"], bob["since"], bob["watch"]["state"]),
                         ("unknown", "ab", NOON, "watched"))
        self.assertEqual(seats["carol@harbor"]["watch"], {"state": "missing", "misses": 2})
        self.assertEqual(dict(result.notes.warnings), {("state-dropped", "unresolved_wakes"): 1})

    def test_seat_with_no_name_is_left_to_the_monitor(self) -> None:
        data, result = self.convert(STATE, """heartbeat: '2026-05-01T12:00:00Z'
next_tick_due: '2026-05-01T12:01:00Z'
captains: {alice: {misses: {'pane:wJ:p6': 1, carol: 2}}}
""", given=STOPPED)
        self.assertEqual(list(data["seats"]), ["carol@harbor"])
        self.assertEqual(dict(result.notes.warnings), {("unnamed-seat-dropped", "pane:wJ:p6"): 1})

    def test_grants_come_from_the_event_log(self) -> None:
        self.put("fleet-monitor/harbor/event_log.yaml.bak-1-rotate", """
- 2026-05-01T12:00:00Z GRANT-ADD a p 2 2026-07-01T00:00:00Z by operator
- 2026-05-01T12:00:00Z GRANT-ADD b p 2 2026-05-02T00:00:00Z by operator
- 2026-05-01T12:00:00Z GRANT-ADD c p 2 2026-05-02T00:00:00Z by operator
- 2026-05-01T12:00:00Z GRANT-ADD d p 2 2026-07-01T00:00:00Z by operator
""")
        self.put("fleet-monitor/harbor/event_log.yaml", """
- 2026-05-01T12:00:00Z GRANT-START p a 2026-05-01T12:00:00Z used=1
- 2026-05-01T12:00:00Z GRANT-REMOVE c by operator
- 2026-05-01T12:00:00Z GRANT-ADD a p 2 2026-07-01T00:00:00Z by operator carried-from x
""")
        data, _ = self.convert(STATE, "captains: {}\n", given=STOPPED)
        self.assertEqual({name: grant["status"] for name, grant in data["grants"].items()},
                         {"a": "started", "b": "expired", "c": "revoked", "d": "granted"})
        self.assertEqual(set(self.gaps(STATE, "captains: {}\n")), {("monitor", name) for name in STOPPED})
        self.put("fleet-monitor/harbor/event_log.yaml", "schema: 1\nkind: agent-fleet-event-log\nevents: []\n")
        self.assertEqual(self.problems(STATE, "captains: {}\n")[0][0], "event-log-already-converted")

    def test_empty_event_log(self) -> None:
        self.put("fleet-monitor/harbor/event_log.yaml", "")
        self.assertEqual(self.convert(STATE, "captains: {}\n", given=STOPPED)[0]["grants"], {})


class BudgetWatchTest(MigrateCase):
    def test_file(self) -> None:
        alert = ("day: '2026-05-01', kind: STOP, pool: p, scope: '', line: 1, values: {}, text: x, "
                 "outcomes: {alice: delivered, bob: error-12, operator: 'error: gone'}, complete: false, logged: true, "
                 "inbox: false")
        done, unsent = alert.replace("complete: false", "complete: true"), alert.replace("alice: delivered, ", "")
        data, _ = self.convert("quartermaster/budget-watch.yaml", f"""pools:
  p:
    last_sample: {{used: 1, read_at: '2026-05-01T12:00:00Z', window: '{WINDOW}'}}
    book:
      a: {{window: '{WINDOW}', recipients: [alice, bob, carol], workers: [bob], {alert}}}
      b: {{window: '{WINDOW}|2026-05-02T12:00:00Z', recipients: [], {done}}}
      c: {{window: '2026-05-01T12:00:00Z', recipients: [], {unsent}}}
      d: {{window: 'moved|{WINDOW}', recipients: [], {alert}}}
      e: {{window: 'length|{WINDOW}', recipients: [], {alert}}}
    amount_markers:
      'STOP|{WINDOW}||None': {{day: '2026-05-01', window: '{WINDOW}'}}
      'AMOUNT|{WINDOW}|big|80.0': {{day: '2026-05-01', window: '{WINDOW}'}}
  q: {{}}
""")
        pool = data["pools"]["p"]
        window = {"start": NOON, "resets": "2026-05-08T08:00:00-04:00"}
        self.assertEqual(pool["last_sample"], {"used": 1, "read_at": NOON, "window": window})
        marker = {"day": "2026-05-01", "window": window, "alert_window": window}
        self.assertEqual(pool["amount_markers"], [{"type": "STOP", "scope": "", "line": None, **marker},
                                                  {"type": "AMOUNT", "scope": "big", "line": 80.0, **marker}])
        first, second, third, fourth, fifth = pool["book"].values()
        self.assertEqual(first["recipients"], [
            {"recipient": "alice@harbor", "outcome": "delivered", "exit_code": None},
            {"recipient": "bob@harbor", "outcome": "error", "exit_code": 12},
            {"recipient": "carol@harbor", "outcome": None, "exit_code": None},
            {"recipient": "operator@harbor", "outcome": "error", "exit_code": None}])
        self.assertEqual((first["state"], first["steps_done"], first["workers"]),
                         ("partly_delivered", ["logged"], [{"recipient": "bob@harbor"}]))
        self.assertEqual((second["state"], second["window"]),
                         ("delivered", {**window, "read_at": "2026-05-02T08:00:00-04:00"}))
        self.assertEqual((third["state"], third["window"]),
                         ("pending", {"read_at": NOON}))
        self.assertEqual([alert["window"] for alert in (fourth, fifth)],
                         [{**window, "drift": "moved"}, {**window, "drift": "mismatch"}])
        self.assertFalse({"complete", "logged", "inbox", "outcomes"} & first.keys())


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
        self.assertEqual(self.problems("fleets/harbor/policy.yaml", "leads: []\ncaptains: []\n"),
                         [("old-and-new-key", "leads and captains")])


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
