"""Decision logs: a mapping with meta and the open and answered card sections."""

from __future__ import annotations

import re
from pathlib import Path

from .. import documents, evidence, names, refs, times, yaml_lite
from ..model import Job, Output, header

KIND = "decision-log"
NOT_DONE = "not_done"  # what a fill file says for a follow-up that nobody has done
_RESOLVED = frozenset({"answered", "withdrawn", "superseded", "duplicate"})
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
    if "created" not in meta:
        meta["created"] = times.missing(job, "meta", "created", times.file_time(job))
    ruling = {"last_ruling": meta.pop("last_ruling")}
    documents.refill(meta, {**meta, "updated": times.now(job), **ruling})
    cards = [_card(card, job) for card in (*data["open"], *data["answered"])]
    cards.sort(key=lambda card: (len(card["letter"]), card["letter"]))
    _link_replacements(cards, job)
    job.notes.change("one-card-list")
    text = yaml_lite.dumps(documents.refill(data, {**header(KIND), "meta": meta, "cards": cards}))
    return Output(text, job.source.path)


def _card(card: dict, job: Job) -> dict:
    where = f"card {card['letter']}"
    for key in ("created", "recorded_at"):
        times.convert_field(card, key, job, where)
    for key in ("archived_at", "followed_up_at"):
        if card.get(key) is not None:
            times.convert_field(card, key, job, where)
    for entry in card.get("option_history", []):
        times.convert_field(entry, "at", job, f"{where} option_history")
    for key in ("requester", "owner"):
        names.convert_field(card, key, job, where)
    refs.convert_blocks(card, job, where)
    _role(card, job, where)
    changes = [{"status": "open", "at": card["created"], "by": card.get("requester")},
               *_default(card, job, where), *_resolution(card, job, where)]
    _history(card, changes, job, where)
    _revisit(card, job, where)
    _follow_up(card, job, where)
    return card


def _history(card: dict, changes: list[dict], job: Job, where: str) -> None:
    """Merge the changes that the card's fields show into its own history, each with who made it (R-STATE-023)."""
    history = [dict(entry) for entry in card.get("history", [])]
    for entry in history:
        times.convert_field(entry, "at", job, f"{where}.history")
    known = {(entry["status"], entry["at"]) for entry in history}
    history += [change for change in changes if (change["status"], change["at"]) not in known]
    history.sort(key=lambda entry: times.parse(entry["at"]) or job.settings.now)
    if history[-1]["status"] != card["status"]:
        job.notes.problem("history-ends-at-another-status", where)
    card["history"] = [
        {"status": entry["status"], "at": entry["at"], "actor": _actor(card, entry, job, f"history.{number}.actor"),
         **({"note": entry["note"]} if "note" in entry else {})} for number, entry in enumerate(history)]


def _actor(card: dict, entry: dict, job: Job, name: str) -> dict[str, str]:
    """Return who made a status change."""
    where, given = f"card {card['letter']}", entry.get("actor") or entry.get("by")
    if given:
        return names.identity(given, job, f"{where}.{name}")
    if given is not None:  # an answer's missing author, which is already a gap
        return {}
    return names.actor(job, where, name, [*entry.get("who", []), *evidence.who(_about(card, job, entry["at"]))])


def _revisit(card: dict, job: Job, where: str) -> None:
    """Convert when a deferred card comes back; a date alone needs its time of day."""
    if "revisit_at" not in card:
        return
    if times.parse(card["revisit_at"]):
        times.convert_field(card, "revisit_at", job, where)
    else:
        card["revisit_at"] = times.missing(job, where, "revisit_at", evidence.given(card["revisit_at"], "revisit_at"))


def _follow_up(card: dict, job: Job, where: str) -> None:
    """Give a card its archive and follow-up times, asking about a resolved card, whose old form recorded neither."""
    card.setdefault("archived_at", None)
    if "followed_up_at" in card:
        return
    card["followed_up_at"] = None
    if card["status"] in _RESOLVED:
        given = job.value(where, "followed_up_at", [
            {"value": NOT_DONE, "source": "for a card whose follow-up is still to do"},
            *evidence.when(_about(card, job, card["history"][-1]["at"]))])
        if given and given != NOT_DONE:
            card["followed_up_at"] = times.convert(given, job, f"{where}.followed_up_at")


def _link_replacements(cards: list[dict], job: Job) -> None:
    """Give each replacement card the letters of the cards that it supersedes."""
    known = {card["letter"]: card for card in cards}
    for card in cards:
        letter = (card.get("closed") or {}).get("superseded_by")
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


def _about(card: dict, job: Job, near: str = "") -> list[evidence.Statement]:
    """Return what other files say about a card."""
    return job.settings.evidence.about(f"card {card['letter']}", near)


def _default(card: dict, job: Job, where: str) -> list[dict]:
    """Move a silent default to the context, or make the card interim when the fill file says it was applied (Q-P15).

    The old form records only the default and its deadline, not whether anyone applied it.
    """
    default = card.pop("silent_default", None)
    if default is None:
        return []
    deadline = times.parse(default.get("deadline"))
    applied = _applied(card, job, where) if deadline is None or deadline <= job.settings.now else None
    if card["status"] == "open" and deadline and deadline <= job.settings.now and applied is None:
        job.notes.warn("silent-default-passed", where)
    if applied is None:
        card["context"] = "\n".join([*filter(None, [card.get("context")]), f"Old silent default: {default['text']}"])
        job.notes.change("silent-default-to-context")
        return []
    by = names.identity(applied, job, f"{where}.interim")
    at = times.missing(job, where, "interim.at", evidence.given(
        deadline and times.written(deadline, job), "silent default deadline"))
    match = _OPTION.fullmatch(default["text"].strip())
    known = {option["id"] for option in card.get("options", [])}
    option = match[1] if match and match[1] in known else job.value(where, "interim.option", [
        {"value": item, "source": "options"} for item in sorted(known)])
    card["status"] = "interim"
    card["interim"] = {"option": option, "reason": f"Old silent default: {default['text']}", "applied_by": by,
                       "at": at}
    return [{"status": "interim", "at": at, "by": applied}]


def _applied(card: dict, job: Job, where: str) -> str | None:
    """Return who applied an open card's default; a fill file that gives its other values only leaves that a gap."""
    given = [job.settings.fill.value(job.source.path, where, f"interim.{name}")
             for name in ("applied_by", "at", "option")] if card["status"] == "open" else []
    if not any(given):
        return None
    return job.value(where, "interim.applied_by", evidence.who(_about(card, job)))


def _resolution(card: dict, job: Job, where: str) -> list[dict]:
    """Convert the answer and closing fields and return the changes they show."""
    changes: list[dict] = []
    earlier = _earlier(card, job, where)
    answer, closed = card.get("answer"), card.get("closed")
    if answer is not None:
        _answer(card, answer, job, where)
        changes.append({"status": "answered", "at": earlier.pop("at", answer["at"]), "by": answer["by"], **earlier})
    elif earlier:
        job.notes.problem("answer-was-cleared", where)
    if closed is not None:
        times.convert_field(closed, "at", job, f"{where}.closed")
        documents.renamed(closed, "reason", "note", job)
        changes.append({"status": card["status"], "at": closed["at"],
                        "who": evidence.given(card.get("requester"), "requester")})
        job.notes.change("closing-fields")
    return changes


def _earlier(card: dict, job: Job, where: str) -> dict[str, str]:
    """Return the first answer's time and a note with every earlier answer, which a card no longer holds (OQ-13)."""
    revisions = card.pop("revisions", [])
    if not revisions:
        return {}
    job.notes.warn("earlier-answers-to-history", where)
    return {"at": times.convert(revisions[0]["at"], job, f"{where}.revisions"),
            "note": yaml_lite.dumps({"earlier_answers": revisions})}


def _answer(card: dict, answer: dict, job: Job, where: str) -> None:
    times.convert_field(answer, "at", job, f"{where}.answer")
    near = evidence.who(_about(card, job, answer["at"]))
    requester = evidence.given(card.get("requester"), "requester")
    operator = [{"value": "operator", "source": "the answer has a ruling number"}] if "ruling" in answer else []
    answer["by"] = names.address(answer["by"], job, f"{where}.answer") if "by" in answer \
        else names.missing(job, where, "answer.by", [*operator, *requester, *near])
    recorder = answer["recorded_by"]
    names.convert_field(recorder, "agent", job, f"{where}.answer.recorded_by")
    if "agent" not in recorder:
        pane = evidence.given(recorder.get("pane"), "pane that recorded it")
        recorder["agent"] = names.missing(job, where, "answer.recorded_by.agent", [*near, *requester, *pane])
    recorder["pane"] = names.pane(recorder.get("pane"))
    proof = answer["evidence"]
    times.convert_field(proof, "when", job, f"{where}.answer.evidence")
    proof["where"] = place(proof["where"])
    job.notes.change("evidence-place")


def place(text: str) -> dict[str, str]:
    """Return where evidence was seen as a type and a reference (P-07); text in no other form names a channel."""
    kind, match = next((kind, match) for kind, pattern in _PLACES if (match := pattern.fullmatch(text)))
    return {"type": kind, "ref": match[1]}
