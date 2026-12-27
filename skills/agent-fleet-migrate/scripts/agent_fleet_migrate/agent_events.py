"""The lines of an old event log about agents, seats, wakes, and notifications as events."""

from __future__ import annotations

import json
import re
from pathlib import Path

from . import names, note_state, times
from .converters.wake_log import wake_reasons
from .model import Job

_LADDER = re.compile(r"(?:(?P<miss>MISS) (?P<count>\d+)|CHECKED|(?P<wake>REVIEW-WAKE)) (?P<captain>\S+) "
                     r"(?P<reason>[\w-]+(?::[\w.@:-]*[\w.@-])?)(?(wake) (?P<file>\S+)|: (?P<result>.+))")
_RESULTS = {"rung": frozenset({"reprompt", "admiral", "operator"}),
            "outcome": frozenset({"board", "notional", "blocked_card", "motion", "quartermaster_line",
                                 "min_working_reached"})}
_RENAMED = {"minimum working agents reached": "min_working_reached"}
_DEGRADED = re.compile(r"(?P<word>DEGRADED|RECOVERED) (?P<component>[^:;]+): (?P<condition>[^;]+)(?:; (?P<detail>.+))?")
_CAUSES = {"quiet-hours": "quiet_hours", "quiet hours": "quiet_hours", "quiet hours, dropped": "quiet_hours_dropped",
           "rate limit": "rate_limit", "off": "desktop_off"}
_AGENT = r"(?P<agent>\S+)"
# Each form's event, its line, and the fields that name an agent; the agent itself is the subject.
_FORMS = tuple((event, re.compile(pattern), frozenset(agents)) for event, pattern, agents in (
    ("agent_lane_move", rf"agents lane {_AGENT} moved (?P<old>.+?) to (?P<new>.+)", ()),
    ("agent_lane_map", rf"agents lane {_AGENT} map peer=(?P<peer>\S+) lane=(?P<lane>\S+) added=(?P<added>\S+)",
     ("peer", "added")),
    ("agent_lane_board", rf"agents lane {_AGENT} board (?P<old>\S+) to (?P<new>\S+)", ("old", "new")),
    ("agent_lane_watch", rf"agents lane {_AGENT} watch (?P<captain>\S+) (?P<old>\S+) to (?P<new>\S+)",
     ("captain", "old", "new")),
    ("agent_rename_move", rf"agents rename {_AGENT} moved (?P<old>.+?) to (?P<new>.+)", ()),
    ("agent_rename_map", rf"agents rename {_AGENT} map to (?P<new>\S+)", ("new",)),
    ("agent_rename_policy", rf"agents rename {_AGENT} policy (?P<keys>\S+)", ()),
    ("agent_rename_watch", rf"agents rename {_AGENT} watch list (?P<captain>\S+) to (?P<new>\S+)", ("captain", "new")),
    ("agent_trust", rf"agents trust {_AGENT} home=(?P<home>.+?) record=(?P<record>.+)", ()),
    ("agent_entry_change", rf"agents (?P<action>add|set|unset|remove) {_AGENT}(?: (?P<key>\S+))? "
                           r"old=(?P<old>.+?) new=(?P<new>.+)", ()),
    ("seat_new", rf"seat-new {_AGENT} in (?P<workspace>[^:\s]+): (?P<detail>.+)", ()),
    ("seat_gone", r"seat-gone (?P<agent>[^:\s]+): (?P<detail>.+)", ()),
))


def read(text: str, job: Job) -> dict[str, object] | None:
    """Return the event of a line about agents or notices, or None when the line has no known form."""
    return (_launch(text, job) or _ladder(text, job) or _degraded(text) or _notify(text) or _exception(text)
            or _formed(text, job))


def _launch(text: str, job: Job) -> dict[str, object] | None:
    """Read a launch, relaunch, or stop line."""
    match = names.LAUNCH.fullmatch(text)
    agent = names.lookup(match["agent"], job) if match else None
    if match is None or agent is None:
        return None
    data = {key: match[key] for key in ("pane", "session", "outcome") if match[key]}
    return {"event": f"agent_{match['action']}", "subject": agent, "data": data}


def _ladder(text: str, job: Job) -> dict[str, object] | None:
    """Read a review wake or the outcome of its check; a result outside its closed list stays as text.

    So does the name of the agent that the reason is about when it is not an address, as for an unnamed pane.
    """
    match = _LADDER.fullmatch(text)
    captain = names.lookup(match["captain"], job) if match else None
    if match is None or captain is None:
        return None
    reason = wake_reasons([match["reason"]])[0]
    data: dict[str, object] = {"captain": captain, "reason": reason["code"]}
    about = []
    if "subject" in reason:
        agent = names.lookup(str(reason["subject"]), job)
        if agent:
            data["agent"] = agent
        else:
            job.notes.warn("event-agent-unresolved", str(reason["subject"]))
            about = [f"about {reason['subject']}"]
    if match["wake"]:
        return _event("review_wake", captain, {**data, "wake_id": times.convert_id(Path(match["file"]).stem, job)},
                      about)
    name, field = ("miss", "rung") if match["miss"] else ("checked", "outcome")
    if match["miss"]:
        data["count"] = int(match["count"])
    result = _RENAMED.get(match["result"]) or names.snake(match["result"])
    if result in _RESULTS[field]:
        return _event(name, captain, {**data, field: result}, about)
    return _event(name, captain, data, [*about, match["result"]])


def _event(name: str, subject: str, data: dict[str, object], detail: list[str]) -> dict[str, object]:
    return {"event": name, "subject": subject, "data": data, **({"detail": "; ".join(detail)} if detail else {})}


def _degraded(text: str) -> dict[str, object] | None:
    """Read the start or end of a degraded state."""
    match = _DEGRADED.fullmatch(text)
    if match is None:
        return None
    return _event(match["word"].lower(), match["component"],
                  {"component": match["component"], "condition": names.snake(match["condition"])},
                  [match["detail"]] if match["detail"] else [])


def _notify(text: str) -> dict[str, object] | None:
    """Read a notification's result, with its cause as a code where the old text means one."""
    match = note_state.NOTIFY.fullmatch(text)
    if match is None:
        return None
    detail = match["detail"] or ""
    cause = _CAUSES.get(detail) or ("notifier_missing" if detail.endswith(" not found") else None)
    return _event("notify", match["key"], {"key": match["key"], "result": match["outcome"],
                                           **({"cause": cause} if cause else {})}, [detail] if detail else [])


def _exception(text: str) -> dict[str, object] | None:
    """Read an encoded send-exception line."""
    fields = note_state.send_exception(text)
    return {"event": "send_exception", "data": fields} if fields else None


def _formed(text: str, job: Job) -> dict[str, object] | None:
    """Read a line about a lane, a rename, an agent's entry, or a seat."""
    for name, pattern, agents in _FORMS:
        match = pattern.fullmatch(text)
        agent = names.lookup(match["agent"], job) if match else None
        if match and agent:
            fields = {key: value for key, value in match.groupdict().items() if value is not None and key != "agent"}
            detail = [fields.pop("detail")] if "detail" in fields else []
            data = {key: _named(key, value, job) if key in agents else value for key, value in fields.items()}
            if name == "agent_entry_change":
                data.update({key: _entry(fields[key]) for key in ("old", "new")})
            if name == "agent_rename_policy":
                data["keys"] = fields["keys"].split(",")
            return _event(name, agent, {"agent": agent, **data}, detail)
    return None


def _named(key: str, text: str, job: Job) -> object:
    """Return an agent's address, or the addresses of the added peers."""
    if key != "added":
        return names.address(text, job, "event")
    return [] if text == "none" else [names.address(name, job, "event") for name in text.split(",")]


def _entry(text: str) -> object:
    """Return a value of an agent's entry, which the line held as JSON; text that is cut short stays text."""
    if text == "absent":
        return None
    try:
        return json.loads(text)
    except ValueError:
        return text
