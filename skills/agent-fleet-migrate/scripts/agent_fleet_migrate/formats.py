"""The current formats, read from assets/formats.yaml, and the check of a file against its own."""

from __future__ import annotations

import re
from functools import cache
from pathlib import Path

from . import yaml_lite

SCHEMA = 1
KIND_PREFIX = "agent-fleet-"
_ASSET = Path(__file__).resolve().parents[2] / "assets" / "formats.yaml"
_TYPES = {"string": str, "integer": int, "number": (int, float), "boolean": bool, "list": list, "mapping": dict}


@cache
def _asset() -> dict:
    return yaml_lite.load(_ASSET)


def standing(data: object) -> str | None:
    """Return why data is not in a current format, or None when it is one (R-COMPAT-004).

    A file without both header fields, or with an older schema, is old; its shape is never consulted.
    """
    kind, schema = (data.get("kind"), data.get("schema")) if isinstance(data, dict) else (None, None)
    if not isinstance(kind, str) or not kind.startswith(KIND_PREFIX) or schema is None:
        return "old"
    if not isinstance(schema, int) or isinstance(schema, bool):
        return "damaged"
    if schema < SCHEMA:
        return "old"
    if schema > SCHEMA:
        return "newer-schema"
    return None if kind.removeprefix(KIND_PREFIX) in _asset()["kinds"] else "unknown-kind"


def errors(data: dict) -> list[str]:
    """Return each way data breaks the format that its kind names."""
    return _errors(data, _asset()["kinds"][data["kind"].removeprefix(KIND_PREFIX)], "$")


def _errors(value: object, rule: str | dict, where: str) -> list[str]:
    """Check one value against a rule: a mapping, or the name of one; a name ending in ? also allows null."""
    if isinstance(rule, str):
        if value is None and rule.endswith("?"):
            return []
        rule = _asset()["rules"][rule.removesuffix("?")]
    kind = rule.get("type", "mapping")
    if not isinstance(value, _TYPES[kind]) or (isinstance(value, bool) and kind != "boolean"):
        return [f"{where}: not a {kind}"]
    if kind == "list":
        return [error for number, item in enumerate(value)
                for error in _errors(item, rule["items"], f"{where}[{number}]")]
    if kind == "mapping":
        return _mapping_errors(value, rule, where)
    if "one_of" in rule and value not in rule["one_of"]:
        return [f"{where}: {value!r} is not in the closed list"]
    if "pattern" in rule and re.fullmatch(rule["pattern"], str(value), re.DOTALL) is None:
        return [f"{where}: {value!r} has the wrong form"]
    if "minimum" in rule and value < rule["minimum"]:
        return [f"{where}: {value} is below {rule['minimum']}"]
    return []


def _mapping_errors(value: dict, rule: dict, where: str) -> list[str]:
    """Check a mapping's required, optional, and removed fields, and those that a field's value requires."""
    required = dict(rule.get("required") or {})
    found = [f"{where}.{key}: missing" for key in required if key not in value]
    for name, cases in (rule.get("when") or {}).items():
        needed = cases.get(str(value.get(name)), [])
        found += [f"{where}.{key}: missing for {name} {value.get(name)}" for key in needed if value.get(key) is None]
    found += [f"{where}.{key}: a removed field" for key in rule.get("removed") or [] if key in value]
    for key, item in {**required, **(rule.get("optional") or {})}.items():
        if key in value:
            found += _errors(value[key], item, f"{where}.{key}")
    if "values" in rule:
        found += [error for key, item in value.items() for error in _errors(item, rule["values"], f"{where}.{key}")]
    return found
