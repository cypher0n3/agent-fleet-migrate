"""Decision logs: a mapping with meta and the open and answered card sections."""

from __future__ import annotations

import re
from pathlib import Path

from .. import documents, names, refs, times, yaml_lite
from ..model import Job, Output, header

KIND = "decision-log"
_BLOCKED = "blocked: need direction"
_OPTION = re.compile(r"(?:option\s+)?([A-Z])(?:$|[\s,.:;)-].*)", re.DOTALL)
_LABEL = re.compile(r"(Level|Link|Captain): (.*)")
_PLACES = (("pane", re.compile(r"(?:pane\s+)?(w\w+:p\w+)")), ("session", re.compile(r"(\S+)\s+thread")),
           ("url", re.compile(r"(https?://\S+)")), ("file", re.compile(r"(\S*/\S+)")),
           ("channel", re.compile(r"(.*)", re.DOTALL)))


def claims(path: Path) -> bool:
    """Return whether path has the decision log's usual name."""
    return path.name in ("decisions.yaml", "decision-log.yaml")


def matches(_path: Path, data: object) -> bool:
    """Return whether data is a decision log."""
    return isinstance(data, dict) and isinstance(data.get("meta"), dict) \
        and all(isinstance(data.get(section), list) for section in ("open", "answered"))


def convert(job: Job) -> Output:
    """Return the new decision log, with every card in one list, oldest first (R-FMT-008)."""
    data = job.source.data
    meta = data["meta"]
    times.convert_field(meta, "created", job, "meta")
    ruling = {"last_ruling": meta.pop("last_ruling")}
    documents.refill(meta, {**meta, "updated": times.now(job), **ruling})
    cards = [_card(card, job, archived=False) for card in data["open"]]
    cards += [_card(card, job, archived=True) for card in data["answered"]]
    cards.sort(key=lambda card: (len(card["letter"]), card["letter"]))
    _link_replacements(cards, job)
    job.notes.change("one-card-list")
    text = yaml_lite.dumps(documents.refill(data, {**header(KIND), "meta": meta, "cards": cards}))
    return Output(text, job.source.path)


def _card(card: dict, job: Job, *, archived: bool) -> dict:
    where = f"card {card['letter']}"
    for key in ("created", "recorded_at"):
        times.convert_field(card, key, job, where)
    for entry in card.get("option_history", []):
        times.convert_field(entry, "at", job, f"{where} option_history")
    for key in ("requester", "owner"):
        names.convert_field(card, key, job, where)
    refs.convert_field(card, "blocks", job)
    _role(card, job, where)
    requester = {"by": names.identity(card["requester"], job, where)} if "requester" in card else {}
    card["history"] = [{"status": "open", "at": card["created"], **requester}]
    _default(card, job, where)
    _resolution(card, job, where)
    card["archived_at"] = times.now(job) if archived else None
    card["followed_up_at"] = None
    if archived:
        job.notes.warn("archive-time-unknown")
    return card


def _link_replacements(cards: list[dict], job: Job) -> None:
    """Give each replacement card the letters of the cards that it supersedes."""
    known = {card["letter"]: card for card in cards}
    for card in cards:
        letter = card.get("superseded_by")
        if letter in known:
            known[letter].setdefault("supersedes", []).append(card["letter"])
        elif letter:
            job.notes.warn("replacement-missing", f"card {card['letter']}: {letter}")


def _role(card: dict, job: Job, where: str) -> None:
    """Store what a question prefix and label lines said: whether the card blocks, and that it is a note (P-08)."""
    question = card["question"]
    card["blocking"] = question.startswith(_BLOCKED)
    if card["blocking"]:
        card["question"] = question.removeprefix(_BLOCKED).lstrip(" :;,.-") or question
    lines = card.get("context", "").splitlines()
    labels = {match[1].lower(): match[2] for match in map(_LABEL.fullmatch, lines) if match}
    if "level" not in labels:
        return
    card["type"] = "note"
    if "captain" in labels:
        labels["captain"] = names.address(labels["captain"], job, f"{where}.note.captain")
    card["note"] = labels
    context = "\n".join(line for line in lines if not _LABEL.fullmatch(line)).strip()
    if context:
        card["context"] = context
    else:
        del card["context"]


def _default(card: dict, job: Job, where: str) -> None:
    """Replace a silent default: an open card past its deadline becomes interim, others say so in context."""
    default = card.pop("silent_default", None)
    if default is None:
        return
    deadline = times.parse(default.get("deadline"))
    if card["status"] != "open" or deadline is None or deadline > job.settings.now:
        card["context"] = "\n".join([*filter(None, [card.get("context")]), f"Old silent default: {default['text']}"])
        job.notes.change("silent-default-to-context")
        return
    at = times.written(deadline, job)
    match = _OPTION.fullmatch(default["text"].strip())
    known = {option["id"] for option in card.get("options", [])}
    option = {"option": match[1]} if match and match[1] in known else {}
    card["status"] = "interim"
    card["interim"] = {**option, "reason": f"Old silent default, past its deadline: {default['text']}", "at": at,
                       "migrated": True}
    card["history"].append({"status": "interim", "at": at})
    job.notes.warn("silent-default-to-interim", where)


def _resolution(card: dict, job: Job, where: str) -> None:
    """Convert the answers and closing fields, and record each status in the history (R-STATE-023)."""
    answers = [*card.get("revisions", []), *([card["answer"]] if "answer" in card else [])]
    for answer in answers:
        _answer(answer, job, where)
    if answers:
        card["history"].append({"status": "answered", "at": answers[0]["at"],
                                "by": names.identity(answers[0]["by"], job, where)})
    closed = card.get("closed")
    if closed is not None:
        times.convert_field(closed, "at", job, f"{where}.closed")
        documents.renamed(closed, "reason", "note")
        if "superseded_by" in closed:
            card["superseded_by"] = closed.pop("superseded_by")
        card["history"].append({"status": card["status"], "at": closed["at"]})
        job.notes.change("closing-fields")


def _answer(answer: dict, job: Job, where: str) -> None:
    where = f"{where}.answer"
    times.convert_field(answer, "at", job, where)
    answer["by"] = names.address(answer.get("by", "operator"), job, f"{where}.by")
    names.convert_field(answer["recorded_by"], "agent", job, f"{where}.recorded_by")
    evidence = answer["evidence"]
    times.convert_field(evidence, "when", job, f"{where}.evidence")
    evidence["where"] = place(evidence["where"])
    job.notes.change("evidence-place")


def place(text: str) -> dict[str, str]:
    """Return where evidence was seen as a kind and a reference (P-07); text in no other form names a channel."""
    kind, match = next((kind, match) for kind, pattern in _PLACES if (match := pattern.fullmatch(text)))
    return {"kind": kind, "ref": match[1]}
