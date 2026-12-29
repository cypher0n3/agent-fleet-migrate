"""The command line: plan, apply, and check."""

from __future__ import annotations

import argparse
import os
import sys
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import TextIO
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from . import definitions, evidence, files, names, safety, yaml_lite
from .errors import MigrateError
from .fill import EXAMPLE, Fill, FillError
from .model import Settings, records
from .result import Result

OK, FOUND, USAGE = 0, 1, 2
GAPS = 10  # a refusal that a better input clears
APPROVAL = 17  # a refusal that only the user's approval clears


@dataclass(frozen=True)
class Io:
    """What the command takes from its host: output, errors, environment, and the time."""

    out: TextIO
    err: TextIO
    env: Mapping[str, str]
    now: datetime
    home: Path = field(default_factory=Path.home)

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
    shared.add_argument("--agent-sources", type=Path, metavar="DIR",
                        help="folder of the agent definitions, whose file names are the agent types "
                             "(default: agent_sources beside the skills folder, else ~/.claude/agents)")
    shared.add_argument("--agent-type", action="append", default=[], metavar="TYPE",
                        help="agent type to accept besides the installed definitions; repeat for more")
    shared.add_argument("--timezone", type=_zone, metavar="ZONE",
                        help="time zone for stored times, such as America/New_York (default: this host's)")
    shared.add_argument("--fill", type=Path, metavar="FILE", help="YAML file of values that the old files lack")
    top = argparse.ArgumentParser(prog="migrate", description="Convert old agent-fleet files to the current formats.",
                                  epilog=EXAMPLE, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = top.add_subparsers(dest="command", required=True)
    commands.add_parser("plan", parents=[shared], help="report every change and write nothing")
    apply = commands.add_parser("apply", parents=[shared], help="back up and convert the files")
    apply.add_argument("--force", action="store_true", help="required: the user approved rewriting the files")
    apply.add_argument("--jobs-unloaded", action="store_true",
                       help="confirms that every launchd job in a moving configuration folder is unloaded")
    apply.add_argument("--backup-dir", type=Path, metavar="DIR",
                       help="folder that gets the timestamped backup folder "
                            "(default: $XDG_STATE_HOME/agent-fleet-migrate, else ~/.local/state/agent-fleet-migrate)")
    restore = commands.add_parser("restore", help="put a backup's files back and remove the new ones")
    restore.add_argument("backup", type=Path, metavar="BACKUP", help="the backup folder that apply printed")
    restore.add_argument("--force", action="store_true", help="required: the user approved undoing the conversion")
    commands.add_parser("check", parents=[shared], help="exit 1 while any file is old or cannot be read")
    return top


def main(argv: list[str], io: Io) -> int:
    """Run one command and return its exit status.

    0 done, 1 problems or old files found, 2 wrong usage, 10 values are missing, 17 needs the user's approval.
    """
    args = parser().parse_args(argv)
    if args.command in ("apply", "restore") and not args.force:
        print(f"Error: {args.command} rewrites files; get the user's explicit approval, then add --force", file=io.err)
        return APPROVAL
    try:
        return _restore(args.backup, io) if args.command == "restore" else _convert(args, io)
    except (MigrateError, FillError) as error:
        print(f"Error: {error}", file=io.err)
        return FOUND


def _restore(folder: Path, io: Io) -> int:
    restored = safety.restore(folder)
    print(yaml_lite.dumps({"command": "restore", "backup": str(folder), "restored": restored}), end="", file=io.out)
    return OK


def _convert(args: argparse.Namespace, io: Io) -> int:
    """Run plan, apply, or check."""
    places = [args.agent_sources] if args.agent_sources else definitions.folders(io.home)
    types = definitions.types(places) | set(args.agent_type)
    if not types and args.command != "check":
        raise MigrateError("no agent definitions found; name their folder with --agent-sources")
    settings = Settings(args.timezone, io.now, args.fleet, dict(args.name), types,
                        Fill.load(args.fill) if args.fill else Fill(), config_home=_config_home(io))
    results = files.scan(args.paths, settings)
    if args.command == "apply":
        if not args.jobs_unloaded:
            files.refuse_jobs(results)
        parent = args.backup_dir or _state_folder(io)
        safety.refuse_inside(parent, args.paths)
        return _apply(results, settings, parent, io)
    states = Counter(result.state for result in results)
    _report(args.command, results, settings, io)
    if states["problem"] or (args.command == "check" and states["old"] + states["gaps"]):
        return FOUND
    return GAPS if states["gaps"] else OK


def _config_home(io: Io) -> Path:
    home = io.env.get("XDG_CONFIG_HOME")
    return Path(home) if home else io.home / ".config"


def _state_folder(io: Io) -> Path:
    state = io.env.get("XDG_STATE_HOME")
    return (Path(state) if state else io.home / ".local" / "state") / "agent-fleet-migrate"


def _apply(results: list[Result], settings: Settings, parent: Path, io: Io) -> int:
    """Convert every old file, or none when any file has a problem."""
    old = [result for result in results if result.state == "old"]
    if any(result.state == "problem" for result in results):
        _report("apply", results, settings, io)
        print("Error: nothing was written; settle the problems above first", file=io.err)
        return FOUND
    if any(result.state == "gaps" for result in results):
        _report("apply", results, settings, io)
        print("Error: nothing was written; give the values under gaps and agents in a --fill file, then run it again",
              file=io.err)
        return GAPS
    if not old:
        _report("apply", results, settings, io)
        return OK
    folder = safety.unused(parent / f"backup-{io.now.astimezone():%Y%m%dT%H%M%S%z}")
    safety.backup(old, folder)
    safety.write_all(old, folder)
    for result in old:
        result.state = "converted"
    _report("apply", results, settings, io, folder)
    return OK


def _report(command: str, results: list[Result], settings: Settings, io: Io, folder: Path | None = None) -> None:
    """Print the YAML report: a summary, then every file that is not already current."""
    states = Counter(result.state for result in results)
    report: dict[str, object] = {"command": command}
    if folder:
        report["backup"] = str(folder)
    report["summary"] = {"files": len(results), **dict(sorted(states.items()))}
    agents = sorted(set().union(*(result.notes.agents for result in results)))
    if agents:
        report["agents"] = [_agent(address, settings) for address in agents]
    unused = settings.fill.unused()
    if unused:
        report["fill_unused"] = unused
    report["files"] = [_file(result) for result in results if result.state != "current"]
    print(yaml_lite.dumps(report), end="", file=io.out)


def _agent(address: str, settings: Settings) -> dict[str, object]:
    """Return an agent whose type is needed, with what the agents map says about it."""
    known = settings.evidence.known(address)
    fits = [given for key in ("agent_type", "role") for given in evidence.given(known.get(key), f"agents map {key}")
            if given["value"] in settings.agent_types]
    return {"address": address, "field": "type", "checked": ["agents map", "agent definitions"], "candidates": fits,
            **({"known": known} if known else {})}


def _file(result: Result) -> dict[str, object]:
    notes = {"problems": result.notes.problems, "warnings": result.notes.warnings, "changes": result.notes.changes}
    moved = {"new_path": str(result.target)} if result.target != result.path else {}
    return {"path": str(result.path), "kind": result.kind, "state": result.state, **moved,
            **{key: records(value) for key, value in notes.items() if value},
            **({"gaps": result.notes.gaps} if result.notes.gaps else {})}
