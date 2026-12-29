"""The agent types, which are the names of the installed agent definition files (R-FMT-034)."""

from __future__ import annotations

from pathlib import Path

_SKILLS_ROOT = Path(__file__).resolve().parents[3]


def folders(home: Path) -> list[Path]:
    """Return where definitions are looked for: beside the skills root, then the user's own agents folder."""
    return [_SKILLS_ROOT.parent / "agent_sources", home / ".agents" / "agent_sources", home / ".claude" / "agents"]


def types(places: list[Path]) -> frozenset[str]:
    """Return the types that the first folder with definitions holds; none when no folder has any."""
    for folder in places:
        found = frozenset(path.stem for path in sorted(folder.glob("*.md")) if _is_definition(path))
        if found:
            return found
    return frozenset()


def _is_definition(path: Path) -> bool:
    """Return whether a file begins with front matter, which a README beside the definitions does not."""
    return path.read_text(encoding="utf-8").startswith("---\n")
