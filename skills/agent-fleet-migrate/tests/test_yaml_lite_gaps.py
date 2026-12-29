#!/usr/bin/env python3
"""Tests for the rest of the bundled YAML library, and for refilling a plain mapping."""

from __future__ import annotations

import unittest

from agent_fleet_migrate import documents, yaml_lite
from agent_fleet_migrate.yaml_lite.parser import Parser


class YamlLiteGapsTest(unittest.TestCase):
    def test_text_without_a_last_newline(self) -> None:
        self.assertEqual(yaml_lite.loads("a: 1"), {"a": 1})

    def test_reading_past_the_end(self) -> None:
        with self.assertRaisesRegex(yaml_lite.YamlLiteError, "unexpected end"):
            Parser("").take()

    def test_keys_outside_the_subset(self) -> None:
        for text, message in (("{a}: 1\n", "flow collection"), ("12: x\n", "not a string"), ('"a":b\n', "")):
            with self.subTest(text=text), self.assertRaisesRegex(yaml_lite.YamlLiteError, message):
                yaml_lite.loads(text)

    def test_refill_takes_a_plain_mapping(self) -> None:
        self.assertEqual(list(documents.with_first({"a": 1, "b": 2}, {"b": 3})), ["b", "a"])


if __name__ == "__main__":
    unittest.main()
