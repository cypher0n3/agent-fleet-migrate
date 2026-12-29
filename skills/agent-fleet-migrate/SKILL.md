---
name: agent-fleet-migrate
description: Convert a fleet's old-format files to the current agent-fleet formats, one time, with a plan, a backup, and a restore. Use this skill when an agent-fleet tool refuses a file with the error old_format.
---

# Agent Fleet Migrate

This is a one-time migration.
Run it once for each fleet, then remove the skill.
Run every command from this skill's folder; `python3 scripts/migrate.py <command> --help` lists the switches.

## When to Use It

Use it when an agent-fleet tool refuses a file with the error `old_format`.
Do not use it for a file that is damaged but current; `check` reports that as `breaks-format`, and the file needs a repair.

## Install It

1. Clone the repository: `git clone https://github.com/cypher0n3/agent-fleet-migrate.git ~/src/agent-fleet-migrate`.
2. Add it to `~/.config/dotagents/external-skills.yaml`:

   ```yaml
   schema: 1
   sources:
     - name: agent-fleet-migrate
       path: ~/src/agent-fleet-migrate/skills
   ```

3. Run `just install` in the dotagents checkout.

## Convert the Files

1. Stop the fleet monitor, the background deliverer, the budget watch, and every other agent that writes these files.
2. Run the plan, which writes nothing:

   ```bash
   python3 scripts/migrate.py plan --fleet <fleet> <folder>... > plan.yaml
   ```

   Give every folder in one command, because the files explain each other: the fleet's `agents` folder, its configuration folder, its monitor state folder, the quartermaster's state folder, and the saved message folder.
   A folder search finds only files with their usual names, so name any other file itself.
3. Settle each entry under `problems`:
   - `unresolved-name`: add `--name 'OLD=NAME@FLEET'`.
   - `fleet-needed`: add `--fleet`.
   - Anything else: show the operator, and correct the old file by hand once they agree.
4. Fill every gap, as [Fill the Gaps](#fill-the-gaps) says, and plan again with `--fill fill.yaml` until the exit status is 0.
   A new plan can show new gaps, such as the type of an agent that you just named.
5. Show the operator the plan's `warnings` and your fill file, and ask for approval to convert the files.
6. Only with that approval, run the same command with `apply --force` in place of `plan`, and note the backup folder that it prints.
   On macOS, first unload each job that a `launchd-job` warning names with `launchctl bootout`, then add `--jobs-unloaded`.
7. Run `check` with the same folders; exit 0 means that every file is current.
8. On macOS, load each moved job from its new folder, except one that was disabled.
9. Start the monitor and the agents again.

## Fill the Gaps

A gap is a value that the new format requires and the old file does not hold.
Never guess one: find it, or ask the operator.

Each entry under `gaps` names the `record`, the `field`, where the tool `checked`, and its `candidates` with their sources.
A candidate is a lead and not an answer, so confirm it at its source.
The plan's `agents` list names each agent whose type is missing.

Look in these places, in this order:

1. The candidates and their sources.
2. The `agents` map of the fleet configuration, for an agent's role.
3. The installed agent definitions, whose file names are the agent types.
4. Git history, which the tool does not read: `git log -p -S '<record id>' -- <file>`.
5. The event log and wake log around that time.
6. The inbox messages of the agents involved.

Ask the operator about every value that is still missing, in one list.

Write the values in a fill file:

```yaml
agents:
  alice@harbor: coder
files:
  /work/agents/_data/todos.yaml:
    task T-1:
      status_history.0.actor: alice@harbor
      blocked_reason: Waits for the new key
    "*":
      status_history.actor: alice@harbor
```

- Use the full path, record, and field that the plan prints.
- `"*"` answers one field, without its number, for every record of that file; use it only when the value is true for all of them.
- Give a time with its offset, such as `2026-05-01T08:00:00-04:00`.
- For `followed_up_at`, write `not_done` when nobody has done the follow-up.
- A card whose silent default passed stays open; to record who acted on it, add `interim.applied_by` and `interim.at` to that card.
- Correct each entry under `fill_unused`; it matched no gap.

## Recover From a Failure

- `apply` that stops before it writes says `nothing was written`: settle the cause and run it again.
- `apply` that fails while writing puts every file back and says `every file was put back`: settle the cause and run it again.
- After an `apply` that was killed, or that could not put the files back, get the operator's approval and run `python3 scripts/migrate.py restore <backup folder> --force`.
  The same command undoes a finished conversion.
- `restore` refuses when a file changed after the conversion and names it.
  Show the operator that file; never delete it to get past the refusal.

## Remove It

Remove the skill once `check` exits 0 for every fleet on this host and the operator agrees that the backup is no longer needed for a restore.

1. Delete its entry from `external-skills.yaml` and run `just install` again.
2. Delete the clone.
3. Leave the backup folder for the operator to delete.
