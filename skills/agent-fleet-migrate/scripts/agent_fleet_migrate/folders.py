"""The old fleet configuration folder, fleet-monitor/<fleet>, and its new place, agent-fleet/fleets/<fleet>.

The monitor's state folder has the same name, so a folder is the old configuration only when it holds a policy.
"""

from __future__ import annotations

from pathlib import Path

OLD_ROOT = "fleet-monitor"
LOCK_SUFFIX = ".lock"


def old_folder(path: Path) -> Path | None:
    """Return the old configuration folder that holds path, or None."""
    return next((folder for folder in path.parents
                 if folder.parent.name == OLD_ROOT and (folder / "policy.yaml").is_file()), None)


def new_folder(old: Path) -> Path:
    """Return where an old configuration folder belongs."""
    return old.parent.parent / "agent-fleet" / "fleets" / old.name


def new_place(path: Path) -> Path:
    """Return where a file belongs: its new folder when it is in an old one, else where it is."""
    old = old_folder(path)
    return new_folder(old) / path.relative_to(old) if old else path


def is_job(path: Path) -> bool:
    """Return whether path is a launchd job file."""
    return path.suffix == ".plist" and path.parent.name == "launchd"


def job_text(before: bytes, old: Path) -> bytes | None:
    """Return a launchd job file naming the new folder, or None when it is not UTF-8 text."""
    try:
        text = before.decode("utf-8")
    except UnicodeDecodeError:
        return None
    return text.replace(str(old), str(new_folder(old))).encode("utf-8")
