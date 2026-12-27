"""Finding a fleet's files, converting them in memory, and writing them with a backup."""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

from . import registry, yaml_lite
from .converters import inbox
from .model import Job, Notes, Settings, Source, is_current

SKIPPED_FOLDERS = frozenset({".git", ".venv", "node_modules", "__pycache__"})
# What a converter raises when an old file lacks a field its format requires or holds the wrong type there.
_SHAPE_ERRORS = (KeyError, TypeError, AttributeError, ValueError)


class MigrateError(Exception):
    """A problem that stops the whole command."""


@dataclass
class Result:
    """One file of the scan: its kind, state (old, current, or problem), notes, and both contents."""

    path: Path
    kind: str
    state: str
    notes: Notes
    before: bytes = b""
    after: str = ""


def find(paths: list[Path]) -> list[Path]:
    """Return every named file, and under each named folder every file whose path is one of the suite's."""
    found: dict[Path, None] = {}
    for path in paths:
        if not path.exists():
            raise MigrateError(f"{path}: no such file or folder")
        for item in _walk(path) if path.is_dir() else [path]:
            found.setdefault(item.resolve())
    return list(found)


def _walk(root: Path) -> Iterator[Path]:
    """Yield the suite's files under root in name order, following no symbolic link."""
    for folder, folders, names in os.walk(root):
        folders[:] = sorted(name for name in folders if name not in SKIPPED_FOLDERS)
        for name in sorted(names):
            path = Path(folder) / name
            if registry.claimant(path) and not path.is_symlink():
                yield path


def scan(paths: list[Path], settings: Settings) -> list[Result]:
    """Return the conversion of every file found, without writing anything."""
    loaded = [_load(path) for path in find(paths)]
    taken = {str(data["id"]) for result, data in loaded
             if result.state == "current" and isinstance(data, dict) and "id" in data}
    for result, data in loaded:
        if result.state == "old":
            _convert(result, data, settings, taken)
    return [result for result, _ in loaded]


def _load(path: Path) -> tuple[Result, object]:
    """Read one file and settle whether it is old, current, or a problem."""
    claimant = registry.claimant(path)
    result = Result(path, claimant.kind if claimant else "unknown", "old", Notes())
    try:
        result.before = path.read_bytes()
        text = result.before.decode("utf-8-sig")
        data = inbox.split(text)[0] if inbox.claims(path) else yaml_lite.loads(text)
    except (OSError, UnicodeDecodeError, yaml_lite.YamlLiteError) as error:
        return _failed(result, "unreadable", str(error)), None
    if is_current(data):
        result.state = "current"
        return result, data
    converter = registry.find(path, data)
    if converter is None:
        return _failed(result, "unrecognized"), None
    result.kind = converter.kind
    return result, data


def _failed(result: Result, code: str, subject: str = "") -> Result:
    result.notes.problem(code, subject)
    result.state = "problem"
    return result


def _convert(result: Result, data: object, settings: Settings, taken: set[str]) -> None:
    """Fill in one old file's new text, or its problems."""
    converter = next(item for item in registry.CONVERTERS if item.kind == result.kind)
    source = Source(result.path, result.before.decode("utf-8-sig"), data, result.path.stat().st_mtime)
    try:
        result.after = converter.convert(Job(source, settings, result.notes, taken))
    except (*_SHAPE_ERRORS, yaml_lite.YamlLiteError) as error:
        _failed(result, "malformed", f"{type(error).__name__}: {error}")
    if result.notes.problems:
        result.state = "problem"


def backup(results: list[Result], folder: Path) -> None:
    """Copy every file about to change into a new folder, under its full path."""
    try:
        folder.mkdir(parents=True, mode=0o700)
        for result in results:
            target = folder / result.path.relative_to(result.path.anchor)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(result.path, target)
            if target.read_bytes() != result.before:
                raise MigrateError(f"{result.path}: changed while it was being converted; nothing was written")
    except OSError as error:
        raise MigrateError(f"backup failed, nothing was written: {error}") from error


def write(result: Result) -> None:
    """Replace one file with its new text in one step, keeping its mode; refuse a file changed since the scan."""
    path = result.path
    try:
        if path.read_bytes() != result.before:
            raise MigrateError(f"{path}: changed while it was being converted; not written")
        handle, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.")
        try:
            with os.fdopen(handle, "w", encoding="utf-8", newline="") as stream:
                stream.write(result.after)
            shutil.copymode(path, name)
            os.replace(name, path)
        except OSError:
            os.unlink(name)
            raise
    except OSError as error:
        raise MigrateError(f"{path}: not written: {error}") from error
