"""Decision logs: a mapping with meta and the open and answered card sections."""

from __future__ import annotations

import re
from pathlib import Path

from .. import documents, names, refs, times, yaml_lite
from ..model import Job, header

KIND = "decision-log"
_OPTION = re.compile(r"(?:option\s+)?([A-Z])(?:$|[\s,.:;)-].*)", re.DOTALL)
_PANE = re.compile(r"(?:pane\s+)?(w\w+:p\w+)")
_THREAD = re.compile(r"(\S+)\s+thread")


def claims(path: Path) -> bool:
    """Return whether path has the decision log's usual name."""
    return path.name in ("decisions.yaml", "decision-log.yaml")


def matches(_path: Path, data: object) -> bool:
    """Return whether data is a decision log."""
    return isinstance(data, dict) and isinstance(data.get("meta"), dict) \
        and all(isinstance(data.get(section), list) for section in ("open", "answered"))


def convert(job: Job) -> str:
    """Return the new decision log, with every card in one list in letter order (R-FMT-008)."""
    data = job.source.data
    times.convert_field(data["meta"], "created", job, "meta")
    cards = [_card(card, job, archived=False) for card in data["open"]]
    cards += [_card(card, job, archived=True) for card in data["answered"]]
    cards.sort(key=lambda card: (len(card["letter"]), card["letter"]))
    job.notes.change("one-card-list")
    return yaml_lite.dumps(documents.refill(data, {**header(KIND), "meta": data["meta"], "cards": cards}))


def _card(card: dict, job: Job, *, archived: bool) -> dict:
    where = f"card {card['letter']}"
    for key in ("created", "recorded_at"):
        times.convert_field(card, key, job, where)
    for entry in card.get("option_history", []):
        times.convert_field(entry, "at", job, f"{where} option_history")
    for key in ("requester", "owner"):
        names.convert_field(card, key, job, where)
    refs.convert_field(card, "blocks", job)
    _default(card, job, where)
    _resolution(card, job, where)
    if archived:
        card["archived_at"] = times.now(job)
        job.notes.warn("archive-time-unknown")
    return card


def _default(card: dict, job: Job, where: str) -> None:
    """Replace a silent default: an open card past its deadline becomes interim, others keep a note (R-STATE-050)."""
    default = card.pop("silent_default", None)
    if default is None:
        return
    deadline = times.parse(default.get("deadline"))
    if card["status"] != "open" or deadline is None or deadline > job.settings.now:
        card["note"] = f"Old silent default: {default['text']}"
        job.notes.change("silent-default-to-note")
        return
    at = times.written(deadline, job)
    match = _OPTION.fullmatch(default["text"].strip())
    known = {option["id"] for option in card.get("options", [])}
    option = {"option": match[1]} if match and match[1] in known else {}
    card["status"] = "interim"
    card["interim"] = {**option, "reason": f"Old silent default, past its deadline: {default['text']}"}
    card["history"] = [{"status": "interim", "at": at, "migrated": True}]
    job.notes.warn("silent-default-to-interim", where)


def _resolution(card: dict, job: Job, where: str) -> None:
    """Convert the answers and closing fields, and record the closing status in the history (R-STATE-023)."""
    answers = [*card.get("revisions", []), *([card["answer"]] if "answer" in card else [])]
    for answer in answers:
        _answer(answer, job, where)
    history = [{"status": "answered", "at": answers[0]["at"], "by": answers[0]["by"]}] if answers else []
    closed = card.pop("closed", None)
    if closed is not None:
        at = times.convert(closed["at"], job, f"{where}.closed.at")
        card["reason"] = closed["reason"]
        if "superseded_by" in closed:
            card["superseded_by"] = closed["superseded_by"]
        history.append({"status": card["status"], "at": at})
        job.notes.change("closing-fields")
    if history:
        card["history"] = history


def _answer(answer: dict, job: Job, where: str) -> None:
    where = f"{where}.answer"
    times.convert_field(answer, "at", job, where)
    answer["by"] = names.address(answer.get("by", "operator"), job, f"{where}.by")
    recorder = answer["recorded_by"]
    if "agent" in recorder:
        agent = recorder.pop("agent")
        documents.with_first(recorder, dict(names.identity(agent, job, f"{where}.recorded_by")))
    evidence = answer["evidence"]
    times.convert_field(evidence, "when", job, f"{where}.evidence")
    evidence["where"] = place(evidence["where"])
    job.notes.change("evidence-place")


def place(text: str) -> dict[str, str]:
    """Return where evidence was seen as a kind and a reference (P-07)."""
    for kind, pattern in (("pane", _PANE), ("thread", _THREAD)):
        match = pattern.fullmatch(text)
        if match:
            return {"kind": kind, "ref": match[1]}
    if re.fullmatch(r"https?://\S+", text):
        return {"kind": "url", "ref": text}
    if re.fullmatch(r"\S*/\S+", text):
        return {"kind": "file", "ref": text}
    return {"kind": "other", "ref": text}
