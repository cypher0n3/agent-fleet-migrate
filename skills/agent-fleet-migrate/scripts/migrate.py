#!/usr/bin/env python3
"""Convert a fleet's old-format files to the current agent-fleet formats, one time."""

from __future__ import annotations

import sys

from agent_fleet_migrate import cli

if __name__ == "__main__":
    sys.exit(cli.main(sys.argv[1:], cli.Io.host()))
