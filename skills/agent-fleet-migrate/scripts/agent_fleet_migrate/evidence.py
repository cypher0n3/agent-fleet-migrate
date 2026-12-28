"""What the fleet's own files say about a missing value: who wrote about an item, and when."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import times

LIMIT = 3
ROLE_TYPES = frozenset({"captain", "admiral", "watcher"})  # roles that are agent types without a definition
STARTED = {"in_progress": True, "in_review": True, "blocked": False}  # task statuses, and whether the work runs
_OLD_ROLES = {"lead": "captain"}
SOURCES = ("work log", "event log", "inbox")
_BY = re.compile(r" by (\S+)")
_FRONT_FROM = re.compile(r"^from: *['\"]?([^'\"\n]+)", re.MULTILINE)
_FRONT_SENT = re.compile(r"^sent: *['\"]?([^'\"\n]+)", re.MULTILINE)
_LEVEL = re.compile(r"^Level: (urgent|fyi)$", re.MULTILINE)
_LATEST = datetime.max.replace(tzinfo=timezone.utc)


@dataclass(frozen=True)
class Statement:
    """One dated text by one agent, and where it is."""

    text: str
    agent: str
    at: str
    source: str


@dataclass
class Evidence:
    """Every statement of the scanned files, and what the agents map says about each agent."""

    statements: list[Statement] = field(default_factory=list)
    agents: dict[str, dict[str, object]] = field(default_factory=dict)
    watched: list[dict[str, str]] = field(default_factory=list)  # the hang watch's names, as candidates
    policies: dict[str, tuple[Path, dict]] = field(default_factory=dict)  # by fleet, the name of the policy's folder
    note_levels: dict[str, str] = field(default_factory=dict)  # of each agent note, by its card's key
    notional_seats: dict[str, bool] = field(default_factory=dict)  # as notional_seats() returns them
    wake_lifetime: int = 3600  # seconds; the old default, unless a policy sets another

    def read(self, kind: str, path: Path, text: str, data: object) -> None:
        """Take in one old or current file."""
        if kind == "message":
            sender, sent = _FRONT_FROM.search(text), _FRONT_SENT.search(text)
            if sender and sent:
                self.statements.append(Statement(text, sender[1].strip(), sent[1].strip(), str(path)))
        elif kind == "work-log-day":
            self._work_log(path, data)
        elif kind == "event-log" and isinstance(data, list):
            self._events(path, data)
        else:
            if kind == "policy":
                self._policy(path, data)
            readers = {"config": self._agents, "hang-watch": self._watch,
                       "decision-log": self._notes, "todo": self._tasks}
            if kind in readers:
                readers[kind](data)

    def _policy(self, path: Path, data: dict) -> None:
        self.policies[path.parent.name] = (path, data)
        self.wake_lifetime = (data.get("prompting") or {}).get("wake_file_ttl_seconds", self.wake_lifetime)

    def _watch(self, data: dict) -> None:
        self.watched += [{"value": seat, "source": "hang watch"} for seats in data.values() for seat in seats or []
                         if isinstance(seat, str) and ":" not in seat]

    def _notes(self, data: dict) -> None:
        for card in [*(data.get("open") or []), *(data.get("answered") or [])]:
            level = _LEVEL.search(card.get("context") or "")
            if level and str(card.get("key")).startswith("note:"):
                self.note_levels[card["key"]] = level[1]

    def _tasks(self, data: dict) -> None:
        merge_seats(self.notional_seats, notional_seats(data))

    def _work_log(self, path: Path, data: dict) -> None:
        for entry in data["entries"]:
            if "agent" in entry:
                words = (entry.get("task"), entry["title"], entry.get("body"), entry.get("refs"))
                self.statements.append(Statement(" ".join(str(word) for word in words if word), str(entry["agent"]),
                                                 str(entry["created"]), f"{path}:{entry['id']}"))

    def _events(self, path: Path, lines: list[str]) -> None:
        for number, line in enumerate(lines, 1):
            actor = _BY.search(line)
            if actor:
                self.statements.append(Statement(line, actor[1], line.partition(" ")[0], f"{path}:{number}"))

    def _agents(self, data: dict) -> None:
        for name, fleet in ((None, data), *(data.get("fleets") or {}).items()):
            for agent, entry in (fleet.get("agents") or {}).items():
                address = f"{agent}@{name or data.get('fleet', '')}".rstrip("@")
                self.agents[address] = {key: entry[key] for key in ("role", "agent_type", "purpose")
                                        if key in (entry or {})}

    def about(self, words: str, near: str = "") -> list[Statement]:
        """Return the statements that name an item, the nearest in time to a moment first."""
        pattern = re.compile(rf"(?<![\w-]){re.escape(words)}(?![\w-])")
        moment = times.parse(near)
        return sorted((item for item in self.statements if pattern.search(item.text)),
                      key=lambda item: _distance(item.at, moment))[:LIMIT]

    def role_type(self, address: str) -> str | None:
        """Return the agent type that an agent's role in the agents map is, or None for any other role."""
        role = str(self.known(address).get("role", "")).casefold()
        role = _OLD_ROLES.get(role, role)
        return role if role in ROLE_TYPES else None

    def known(self, address: str) -> dict[str, object]:
        """Return what the agents map says about an agent."""
        return self.agents.get(address) or self.agents.get(address.partition("@")[0]) or {}


def notional_seats(data: dict) -> dict[str, bool]:
    """Return the seats of a task file, old or converted, that have started notional work, and whether it runs.

    A blocked task pauses its seat's work, which keeps its record.
    """
    found: dict[str, bool] = {}
    for task in data.get("todos") or data.get("subtasks") or []:
        if task.get("status") in STARTED and "notional" in (task.get("tags") or []):
            holder = task.get("claimed_by") or task.get("assignee")
            seat = str(holder.get("name") if isinstance(holder, dict) else holder).partition("@")[0]
            merge_seats(found, {seat: STARTED[task["status"]]})
        merge_seats(found, notional_seats(task))
    return found


def merge_seats(seats: dict[str, bool], more: dict[str, bool]) -> None:
    """Add seats to seats; one with any running work is running."""
    for seat, runs in more.items():
        seats[seat] = runs or seats.get(seat, False)


def _distance(text: str, moment: datetime | None) -> timedelta:
    at = times.parse(text)
    return abs((at or _LATEST) - (moment or _LATEST))


def who(statements: list[Statement]) -> list[dict[str, str]]:
    """Return each statement's agent as a candidate."""
    return [{"value": item.agent, "source": item.source} for item in statements]


def when(statements: list[Statement]) -> list[dict[str, str]]:
    """Return each statement's time as a candidate."""
    return [{"value": item.at, "source": item.source} for item in statements]


def given(value: object, source: str) -> list[dict[str, object]]:
    """Return a value from the record itself as a candidate, or nothing when it is absent."""
    return [{"value": value, "source": source}] if value else []
