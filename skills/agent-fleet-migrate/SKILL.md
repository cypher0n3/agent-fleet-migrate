---
name: agent-fleet-migrate
description: Convert a fleet's old-format files to the current agent-fleet formats, one time, with a dry run and a backup. Use this skill when an agent-fleet tool refuses a file because it is in an old format.
---

# Agent Fleet Migrate

This is a one-time migration: run it once for each fleet, then remove the skill.

It converts work logs, task files, decision logs, event logs and their rotated backups, wake logs, monitor state, inbox messages, wake files, alerts, saved messages, the deliverer log, budget watch files, backend registries, policies, and fleet configurations.
It renames inbox messages, alerts, and saved messages to their new ids.
It moves an old `fleet-monitor/<fleet>` configuration folder to `agent-fleet/fleets/<fleet>`, unless the new folder already exists.

## Steps

1. Stop the fleet monitor, the background deliverer, the budget watch, and every agent that writes these files.
2. Run the plan, which writes nothing:

   ```bash
   python3 scripts/migrate.py plan --fleet <fleet> <folder>...
   ```

   Give every folder in one command: the fleet's `agents` folder, its configuration folder, its monitor state folder, and the saved message folder.
   Grant statuses come from the old event log, so convert the monitor's state and event log together.
   A folder search finds only files with their usual names, so name any other file itself.
3. Settle each entry under `problems`:
   - `unresolved-name`: add `--name 'OLD=NAME@FLEET'`.
   - `fleet-needed`: add `--fleet`.
   - Anything else: correct the old file by hand.
4. Show the operator each entry under `warnings`, since those mark values the old file did not hold or that were dropped.
5. With the operator's approval, run the same command with `apply --force` in place of `plan`.
   On macOS, first unload each job that a `launchd-job` warning names with `launchctl bootout`, then add `--jobs-unloaded`.
   It copies every file to a timestamped backup folder first, prints that folder, and writes nothing while any file has a problem.
6. Run `check` with the same arguments; exit 0 means no old file is left.
7. On macOS, load each moved job from its new folder, except one that was disabled.
8. Start the monitor and the agents again.

To undo it, copy the files back from the backup folder, which holds each one under its full path.
