"""Backing up, writing every file or none, and putting a backup back."""

from __future__ import annotations

import hashlib
import os
import shutil
import tempfile
from pathlib import Path

from . import yaml_lite
from .errors import MigrateError
from .result import Result

MANIFEST = "manifest.yaml"


def refuse_inside(folder: Path, paths: list[Path]) -> None:
    """Refuse a backup folder inside a converted folder, where the next search would find the copies."""
    for path in paths:
        if folder.resolve().is_relative_to(path.resolve()):
            raise MigrateError(f"nothing was written; the backup folder {folder} is inside {path}; "
                               "name another with --backup-dir")


def unused(folder: Path) -> Path:
    """Return folder, with a number from 1 up after its name when another run has already made it."""
    number, found = 0, folder
    while found.exists():
        number += 1
        found = folder.with_name(f"{folder.name}-{number}")
    return found


def backup(results: list[Result], folder: Path) -> None:
    """Copy every file about to change into a new folder, under its full path, with a manifest of the new files."""
    try:
        folder.mkdir(parents=True, mode=0o700)
        for result in results:
            for path, content in result.originals().items():
                copy = _copy_of(folder, path)
                copy.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, copy)
                if copy.read_bytes() != content:
                    raise MigrateError(f"{path}: changed while it was being converted; nothing was written")
        yaml_lite.dump(_manifest(results), folder / MANIFEST)
    except OSError as error:
        raise MigrateError(f"backup failed, nothing was written: {error}") from error


def _manifest(results: list[Result]) -> dict[str, object]:
    """Return what a restore needs: each new file with its hash, the old files it replaces, and the folders."""
    new = {folder for result in results for folder in result.target.parents if not folder.exists()}
    old = {folder for result in results for folder in result.path.parents if not result.target.is_relative_to(folder)}
    return {
        "files": [{"new_path": str(result.target), "sha256": _hash(result.after),
                   "old_paths": [str(path) for path in result.originals()]} for result in results],
        "new_folders": [str(folder) for folder in sorted(new, reverse=True)],
        "old_folders": [{"path": str(folder), "mode": folder.stat().st_mode & 0o7777} for folder in sorted(old)]}


def write_all(results: list[Result], folder: Path) -> None:
    """Write every file; at the first failure, put every file back from the backup."""
    try:
        for result in results:
            _write(result)
    except (OSError, MigrateError) as error:
        try:
            restore(folder)
        except (OSError, MigrateError) as second:
            raise MigrateError(f"{error}; putting the files back failed too: {second}; "
                               f"settle that, then run: migrate restore {folder} --force") from error
        raise MigrateError(f"{error}; every file was put back") from error
    _remove_empty(results)


def _write(result: Result) -> None:
    """Write one file's new content at its place in one step, then remove the old files it replaces."""
    for path, content in result.originals().items():
        if path.read_bytes() != content:
            raise MigrateError(f"{path}: changed while it was being converted")
    result.target.parent.mkdir(parents=True, exist_ok=True)
    _replace(result.target, result.after, result.path)
    for path in result.originals():
        if path != result.target:
            path.unlink()


def _replace(target: Path, content: bytes, like: Path) -> None:
    """Write content to target in one step, with another file's mode and times."""
    handle, name = tempfile.mkstemp(dir=target.parent, prefix=f".{target.name}.")
    try:
        with os.fdopen(handle, "wb") as stream:
            stream.write(content)
        shutil.copymode(like, name)
        os.replace(name, target)
    except OSError:
        os.unlink(name)
        raise


def _remove_empty(results: list[Result]) -> None:
    """Remove each old folder that the moves left empty."""
    left = {folder for result in results for folder in result.path.parents
            if not result.target.is_relative_to(folder)}
    for folder in sorted(left, key=lambda path: len(path.parts), reverse=True):
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()


def restore(folder: Path) -> list[str]:
    """Put a backup's files back and remove the new ones; refuse when a file has changed since the conversion."""
    try:
        manifest = yaml_lite.load(folder / MANIFEST)
    except (OSError, yaml_lite.YamlLiteError) as error:
        raise MigrateError(f"{folder}: not a backup of this tool: {error}") from error
    changed = [path for item in manifest["files"] for path in _changed(item, folder)]
    if changed:
        raise MigrateError(f"nothing was put back; changed since the conversion: {', '.join(changed)}")
    for item in manifest["old_folders"]:
        if not Path(item["path"]).is_dir():
            Path(item["path"]).mkdir(parents=True)
            Path(item["path"]).chmod(item["mode"])
    restored = []
    for item in manifest["files"]:
        for name in item["old_paths"]:
            copy = _copy_of(folder, Path(name))
            _replace(Path(name), copy.read_bytes(), copy)
            shutil.copystat(copy, name)
            restored.append(name)
        if item["new_path"] not in item["old_paths"]:
            Path(item["new_path"]).unlink(missing_ok=True)
    for name in manifest["new_folders"]:
        if Path(name).is_dir() and not any(Path(name).iterdir()):
            Path(name).rmdir()
    return restored


def _changed(item: dict, folder: Path) -> list[str]:
    """Return the paths of one conversion that hold neither what it wrote nor what the backup has."""
    known = {name: {_hash(_copy_of(folder, Path(name)).read_bytes())} for name in item["old_paths"]}
    known.setdefault(item["new_path"], set()).add(item["sha256"])
    return [name for name, hashes in known.items()
            if Path(name).exists() and _hash(Path(name).read_bytes()) not in hashes]


def _copy_of(folder: Path, path: Path) -> Path:
    return folder / path.relative_to(path.anchor)


def _hash(content: bytes) -> str:
    return hashlib.sha256(content).hexdigest()
