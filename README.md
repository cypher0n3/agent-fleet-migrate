# `agent-fleet-migrate`

## Purpose

This repository holds one skill, `agent-fleet-migrate`, which converts a fleet's old files to the formats that agent-fleet reads now.
You use it once per fleet, and agent-fleet itself keeps no code for the old formats.

## Use

[The skill](skills/agent-fleet-migrate/SKILL.md) gives the steps.
It needs Python 3.11 or newer and nothing else.

## Development

Run `just setup` once, then `just ci` before each push.
Each old format has one module in `skills/agent-fleet-migrate/scripts/agent_fleet_migrate/converters/`, listed in `agent_fleet_migrate/registry.py`.

## License

Code is under the MIT License, and documentation is under CC BY 4.0; see [LICENSE](LICENSE).
