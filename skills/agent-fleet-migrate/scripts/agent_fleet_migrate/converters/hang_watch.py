"""The hang watch list, hang_watch.yaml in a fleet's configuration folder: each captain's watched seats."""

from __future__ import annotations

from pathlib import Path

from .. import names, yaml_lite
from ..model import Job, Output, header

KIND = "hang-watch"


def claims(path: Path) -> bool:
    """Return whether path is a hang watch list."""
    return path.name == "hang_watch.yaml"


def matches(path: Path, data: object) -> bool:
    """Return whether data at path is a hang watch list; an empty one parses to None."""
    return claims(path) and (data is None or isinstance(data, dict))


def convert(job: Job) -> Output:
    """Return the new list, with a record for each watched name or pane."""
    captains = {captain: [_seat(seat) for seat in seats or []] for captain, seats in (job.source.data or {}).items()}
    job.notes.change("watch-records")
    return Output(yaml_lite.dumps({**header(KIND), "captains": captains}), job.source.path)


def _seat(seat: object) -> dict[str, object]:
    if isinstance(seat, dict):
        return seat
    pane = names.watched_pane(str(seat))
    return {"pane": pane} if pane else {"name": seat}
