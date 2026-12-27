"""Old text references to the task file's typed reference shape (P-10)."""

from __future__ import annotations

import re

from .model import Job

TYPES = frozenset({
    "initiative", "epic", "feature", "story", "task", "subtask", "bug", "spike", "issue", "pr", "milestone",
    "release", "sprint", "requirement", "spec", "project", "component", "module", "area", "system", "document",
    "section", "book", "part", "chapter", "scene", "character", "plot-thread", "location", "level", "quest",
    "mechanic", "asset", "encounter", "build", "other"})
CARD_TYPES = ("card", "issue", "pull_request", "task", "url")
_URL = re.compile(r"https?://\S+")
_TYPED = re.compile(r"(?P<kind>[a-z][a-z0-9_-]*)(?:@(?P<tracker>[a-z][a-z0-9_-]*))?:(?P<id>\S.*)")


def typed(text: str) -> dict[str, str]:
    """Return one reference; text in no known form is kept whole under the type other."""
    if _URL.fullmatch(text):
        return {"type": "other", "id": text, "url": text}
    match = _TYPED.fullmatch(text)
    if match is None or match["kind"] not in TYPES:
        return {"type": "other", "id": text}
    tracker = {"tracker": match["tracker"]} if match["tracker"] else {}
    return {"type": match["kind"], **tracker, "id": match["id"]}


def convert_blocks(card: dict, job: Job, where: str) -> None:
    """Convert what a card blocks to card references in place; a type outside their closed list is a gap."""
    if "blocks" not in card:
        return
    card["blocks"] = [_card_ref(str(item), job, where, number) for number, item in enumerate(card["blocks"])]
    job.notes.change("typed-refs", "blocks")


def _card_ref(text: str, job: Job, where: str, number: int) -> dict[str, str]:
    if _URL.fullmatch(text):
        return {"type": "url", "id": text, "url": text}
    match = _TYPED.fullmatch(text)
    known = {"pr": "pull_request"}.get(match["kind"], match["kind"]) if match else None
    if match and known in CARD_TYPES:
        return {"type": known, **({"tracker": match["tracker"]} if match["tracker"] else {}), "id": match["id"]}
    given = job.value(where, f"blocks.{number}.type", [
        {"value": value, "source": f"type of {text}"} for value in CARD_TYPES])
    return {**({"type": given} if given else {}), "id": text}


def convert_field(record: dict, key: str, job: Job) -> None:
    """Convert a list of text references in place when it is present."""
    if key in record:
        record[key] = [typed(str(item)) for item in record[key]]
        job.notes.change("typed-refs", key)
