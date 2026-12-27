"""Finding a fleet's files, converting them in memory, and writing them with a backup."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from pathlib import Path

from . import folders, registry, yaml_lite
from .model import Job, Notes, Settings, Source, is_current

SKIPPED_FOLDERS = frozenset({".git", ".venv", "node_modules", "__pycache__"})
# What a converter raises when an old file lacks a field its format requires or holds the wrong type there.
_SHAPE_ERRORS = (KeyError, TypeError, AttributeError, ValueError, yaml_lite.YamlLiteError)


class MigrateError(Exception):
    """A problem that stops the whole command."""


@dataclass
class Result:
    """One file of the scan: its kind, state, notes, both contents, and where it goes."""

    path: Path
    kind: str
    state: str  # old, current, unused, or problem; converted after a write
    notes: Notes = field(default_factory=Notes)
    before: bytes = b""
    after: bytes = b""
    target: Path = Path()
    absorbs: tuple[Path, ...] = ()

    def fail(self, code: str, subject: str = "") -> None:
        """Record why this file cannot be converted."""
        self.notes.problem(code, subject)
        self.state = "problem"


def find(paths: list[Path]) -> list[Path]:
    """Return every named file, and under each named folder every file that belongs to the suite."""
    found: dict[Path, None] = {}
    for path in paths:
        if not path.exists():
            raise MigrateError(f"{path}: no such file or folder")
        for item in _walk(path.resolve()) if path.is_dir() else [path.resolve()]:
            found.setdefault(item)
    return list(found)


def _walk(root: Path) -> Iterator[Path]:
    """Yield the suite's files under root in name order, and every file of an old configuration folder."""
    for folder, below, names in os.walk(root):
        below[:] = sorted(name for name in below if name not in SKIPPED_FOLDERS)
        for name in sorted(names):
            path = Path(folder) / name
            if folders.old_folder(path) or (registry.claimant(path) and not path.is_symlink()):
                yield path


def scan(paths: list[Path], settings: Settings) -> list[Result]:
    """Return the conversion of every file found, without writing anything."""
    loaded = [_load(path) for path in find(paths)]
    taken = {str(data["id"]) for result, data in loaded
             if result.state == "current" and isinstance(data, dict) and "id" in data}
    for result, data in loaded:
        if result.state == "old" and result.kind != "folder-file":
            _convert(result, data, settings, taken)
    results = [result for result, _ in loaded]
    _check_targets(results)
    return results


def _load(path: Path) -> tuple[Result, object]:
    """Read one file and settle whether it is old, current, or a problem."""
    converter = registry.claimant(path)
    old = folders.old_folder(path)
    result = Result(path, converter.kind if converter else "unknown", "old", target=folders.new_place(path))
    if old and folders.new_folder(old).exists():
        result.state = "unused"
        result.notes.warn("old-folder-unused", str(old))
        return result, None
    if old and (converter is None or path.is_symlink()):
        _carry(result, old)
        return result, None
    try:
        result.before = path.read_bytes()
        text = result.before.decode("utf-8-sig")
        data = (converter.parse if converter else yaml_lite.loads)(text)
    except (OSError, ValueError, yaml_lite.YamlLiteError) as error:
        result.fail("unreadable", str(error))
        return result, None
    if is_current(data) and old is None:
        result.state = "current"
        return result, data
    converter = registry.find(path, data)
    if converter is None:
        result.fail("unrecognized")
        return result, None
    result.kind = converter.kind
    return result, data


def _carry(result: Result, old: Path) -> None:
    """Fill in a file that only moves with its folder; a launchd job file also names the new folder."""
    result.kind = "folder-file"
    if result.path.is_symlink():
        result.fail("link-in-old-folder")
        return
    result.before = result.after = result.path.read_bytes()
    result.notes.change("moved")
    if folders.is_job(result.path):
        text = folders.job_text(result.before, old)
        result.notes.warn("launchd-job", result.path.stem)
        if text is None:
            result.notes.warn("launchd-job-not-text", result.path.stem)
        else:
            result.after = text


def _convert(result: Result, data: object, settings: Settings, taken: set[str]) -> None:
    """Fill in one old file's new content, or its problems."""
    converter = next(item for item in registry.CONVERTERS if item.kind == result.kind)
    source = Source(result.path, result.before.decode("utf-8-sig"), data, result.path.stat().st_mtime)
    try:
        output = converter.convert(Job(source, settings, result.notes, taken))
    except _SHAPE_ERRORS as error:
        result.fail("malformed", f"{type(error).__name__}: {error}")
        return
    result.after = output.text.encode("utf-8")
    result.target = folders.new_place(output.path)
    result.absorbs = output.absorbs
    if result.target != result.path:
        result.notes.change("moved")
    if result.notes.problems:
        result.state = "problem"


def _check_targets(results: list[Result]) -> None:
    """Refuse a new place that two files share or that another file already has."""
    old = [result for result in results if result.state == "old"]
    count = Counter(result.target for result in old)
    for result in old:
        if count[result.target] > 1 or (result.target != result.path and result.target.exists()):
            result.fail("place-taken", str(result.target))


def refuse_jobs(results: list[Result]) -> None:
    """Stop when a launchd job file would move, because a loaded job would keep running from the old folder."""
    jobs = [result.path.stem for result in results if result.state == "old" and folders.is_job(result.path)]
    if jobs:
        raise MigrateError(f"nothing was written; unload these jobs, then add --jobs-unloaded: {', '.join(jobs)}")


def backup(results: list[Result], folder: Path) -> None:
    """Copy every file about to change into a new folder, under its full path."""
    try:
        folder.mkdir(parents=True, mode=0o700)
        for result in results:
            for path in (result.path, *result.absorbs):
                target = folder / path.relative_to(path.anchor)
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, target)
            if (folder / result.path.relative_to(result.path.anchor)).read_bytes() != result.before:
                raise MigrateError(f"{result.path}: changed while it was being converted; nothing was written")
    except OSError as error:
        raise MigrateError(f"backup failed, nothing was written: {error}") from error


def write(result: Result) -> None:
    """Write one file's new content at its place in one step, then remove the old files it replaces."""
    path, target = result.path, result.target
    try:
        if path.read_bytes() != result.before:
            raise MigrateError(f"{path}: changed while it was being converted; not written")
        target.parent.mkdir(parents=True, exist_ok=True)
        handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
        try:
            with os.fdopen(handle, "wb") as stream:
                stream.write(result.after)
            shutil.copymode(path, name)
            os.replace(name, target)
        except OSError:
            os.unlink(name)
            raise
        for old in (path, *result.absorbs):
            if old != target:
                old.unlink()
    except OSError as error:
        raise MigrateError(f"{path}: not written: {error}") from error


def remove_empty(results: list[Result]) -> None:
    """Remove each old configuration folder that a move left empty, and saved messages' empty sent and dead folders."""
    left = {folder for result in results if result.state == "converted" and result.target.parent != result.path.parent
            for folder in result.path.parents if not result.target.is_relative_to(folder)}
    for folder in sorted(left, key=lambda path: len(path.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
