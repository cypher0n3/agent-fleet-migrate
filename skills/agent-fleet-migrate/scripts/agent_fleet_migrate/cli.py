"""The command line: plan, apply, and check."""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import files, names, yaml_lite
from .model import AGENT_TYPES, Settings, records

OK, FOUND, USAGE = 0, 1, 2


@dataclass(frozen=True)
class Io:
    """What the command takes from its host: output, errors, environment, and the time."""

    out: TextIO
    err: TextIO
    env: Mapping[str, str]
    now: datetime

    @classmethod
    def host(cls) -> Io:
        """Return the real ones."""
        return cls(sys.stdout, sys.stderr, os.environ, datetime.now(timezone.utc))


def _name(text: str) -> tuple[str, str]:
    """Read OLD=NAME@FLEET."""
    old, _, new = text.rpartition("=")
    if not old or not names.is_address(new):
        raise argparse.ArgumentTypeError(f"invalid name {text!r}, expected OLD=NAME@FLEET")
    return old, new


def _zone(text: str) -> ZoneInfo:
    try:
        return ZoneInfo(text)
    except (ZoneInfoNotFoundError, ValueError, OSError) as error:
        raise argparse.ArgumentTypeError(f"unknown time zone {text!r}") from error


def parser() -> argparse.ArgumentParser:
    """Return the command's parser."""
    shared = argparse.ArgumentParser(add_help=False)
    shared.add_argument("paths", nargs="+", type=Path, metavar="PATH",
                        help="a file, or a folder to search for files with the suite's usual names")
    shared.add_argument("--fleet", help="fleet of the bare agent names in these files")
    shared.add_argument("--name", action="append", default=[], type=_name, metavar="OLD=NAME@FLEET",
                        help="address to write for an old name; repeat for more")
    shared.add_argument("--agent-type", action="append", default=[], metavar="TYPE",
                        help="agent type to accept besides the suite's own; repeat for more")
    shared.add_argument("--timezone", type=_zone, metavar="ZONE",
                        help="time zone for stored times, such as America/New_York (default: this host's)")
    top = argparse.ArgumentParser(prog="migrate", description="Convert old agent-fleet files to the current formats.")
    commands = top.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", parents=[shared], help="report every change and write nothing")
    apply = commands.add_parser("apply", parents=[shared], help="back up and convert the files")
    apply.add_argument("--force", action="store_true", help="required: confirms that the files may be rewritten")
    apply.add_argument("--jobs-unloaded", action="store_true",
                       help="confirms that every launchd job in a moving configuration folder is unloaded")
    apply.add_argument("--backup-dir", type=Path, metavar="DIR",
                       help="folder that gets the timestamped backup folder "
                            "(default: $XDG_STATE_HOME/agent-fleet-migrate, else ~/.local/state/agent-fleet-migrate)")
    commands.add_parser("check", parents=[shared], help="exit 1 while any file is old or cannot be read")
    return top


def main(argv: list[str], io: Io) -> int:
    """Run one command and return its exit status: 0 done, 1 problems or old files found, 2 wrong usage."""
    args = parser().parse_args(argv)
    if args.command == "apply" and not args.force:
        print("Error: apply rewrites files; read the plan first, then add --force", file=io.err)
        return USAGE
    settings = Settings(args.timezone, io.now, args.fleet, dict(args.name), AGENT_TYPES | set(args.agent_type))
    try:
        results = files.scan(args.paths, settings)
        if args.command == "apply":
            if not args.jobs_unloaded:
                files.refuse_jobs(results)
            return _apply(results, args.backup_dir or _state_folder(io.env), io)
    except files.MigrateError as error:
        print(f"Error: {error}", file=io.err)
        return FOUND
    states = Counter(result.state for result in results)
    _report(args.command, results, io)
    return FOUND if states["problem"] or (args.command == "check" and states["old"]) else OK


def _state_folder(env: Mapping[str, str]) -> Path:
    state = env.get("XDG_STATE_HOME")
    return (Path(state) if state else Path.home() / ".local" / "state") / "agent-fleet-migrate"


def _apply(results: list[files.Result], parent: Path, io: Io) -> int:
    """Convert every old file, or none when any file has a problem."""
    old = [result for result in results if result.state == "old"]
    if any(result.state == "problem" for result in results):
        _report("apply", results, io)
        print("Error: nothing was written; settle the problems above first", file=io.err)
        return FOUND
    if not old:
        _report("apply", results, io)
        return OK
    folder = parent / f"backup-{io.now.astimezone():%Y%m%dT%H%M%S%z}"
    files.backup(old, folder)
    status = OK
    for result in old:
        try:
            files.write(result)
            result.state = "converted"
        except files.MigrateError as error:
            print(f"Error: {error}", file=io.err)
            status = FOUND
    files.remove_empty(results)
    _report("apply", results, io, folder)
    return status


def _report(command: str, results: list[files.Result], io: Io, folder: Path | None = None) -> None:
    """Print the YAML report: a summary, then every file that is not already current."""
    states = Counter(result.state for result in results)
    report: dict[str, object] = {"command": command}
    if folder:
        report["backup"] = str(folder)
    report["summary"] = {"files": len(results), **dict(sorted(states.items()))}
    report["files"] = [_file(result) for result in results if result.state != "current"]
    print(yaml_lite.dumps(report), end="", file=io.out)


def _file(result: files.Result) -> dict[str, object]:
    notes = {"problems": result.notes.problems, "warnings": result.notes.warnings, "changes": result.notes.changes}
    moved = {"new_path": str(result.target)} if result.target != result.path else {}
    return {"path": str(result.path), "kind": result.kind, "state": result.state, **moved,
            **{key: records(value) for key, value in notes.items() if value}}
