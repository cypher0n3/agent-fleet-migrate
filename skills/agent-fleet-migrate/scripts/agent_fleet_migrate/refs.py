"""Old text references to the task file's typed reference shape (P-10)."""

from __future__ import annotations

import re

from .model import Job

KINDS = frozenset({
    "initiative", "epic", "feature", "story", "task", "subtask", "bug", "spike", "issue", "pr", "milestone",
    "release", "sprint", "requirement", "spec", "project", "component", "module", "area", "system", "document",
    "section", "book", "part", "chapter", "scene", "character", "plot-thread", "location", "level", "quest",
    "mechanic", "asset", "encounter", "build", "other"})
_URL = re.compile(r"https?://\S+")
_TYPED = re.compile(r"(?P<kind>[a-z][a-z0-9_-]*)(?:@(?P<tracker>[a-z][a-z0-9_-]*))?:(?P<id>\S.*)")


def typed(text: str) -> dict[str, str]:
    """Return one reference; text in no known form is kept whole under the kind other."""
    if _URL.fullmatch(text):
        return {"kind": "other", "id": text, "url": text}
    match = _TYPED.fullmatch(text)
    if match is None or match["kind"] not in KINDS:
        return {"kind": "other", "id": text}
    tracker = {"tracker": match["tracker"]} if match["tracker"] else {}
    return {"kind": match["kind"], **tracker, "id": match["id"]}


def convert_field(record: dict, key: str, job: Job) -> None:
    """Convert a list of text references in place when it is present."""
    if key in record:
        record[key] = [typed(str(item)) for item in record[key]]
        job.notes.change("typed-refs", key)
