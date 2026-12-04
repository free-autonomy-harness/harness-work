"""--verify-json: обе формы payload'а от core/dispatch.

Живой баг lab issue-16 (run 47405511207): verify_payload в dispatch сменил
формат на {"checks", "profiles"}, а run_chain продолжал требовать голый
список — агент падал до старта модели (ChainError).
"""
from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

from run_chain import ChainError, parse_verify_json  # noqa: E402


class ParseVerifyJsonTest(unittest.TestCase):
    def test_legacy_list_payload(self) -> None:
        checks = parse_verify_json(
            json.dumps([{"name": "unit", "run": "npm test"}])
        )
        self.assertEqual(checks, [{"name": "unit", "run": "npm test"}])

    def test_dispatch_dict_payload_uses_checks(self) -> None:
        raw = json.dumps(
            {
                "checks": [{"name": "readme", "run": "test -s README.md"}],
                "profiles": ["node-vite"],
            }
        )
        self.assertEqual(
            parse_verify_json(raw), [{"name": "readme", "run": "test -s README.md"}]
        )

    def test_entries_without_run_are_dropped(self) -> None:
        raw = json.dumps(
            [{"name": "hint-only"}, {"name": "unit", "run": "npm test"}]
        )
        self.assertEqual(parse_verify_json(raw), [{"name": "unit", "run": "npm test"}])

    def test_empty_string_means_no_checks(self) -> None:
        self.assertEqual(parse_verify_json(""), [])

    def test_invalid_shape_raises(self) -> None:
        with self.assertRaises(ChainError):
            parse_verify_json(json.dumps({"checks": "oops"}))
        with self.assertRaises(ChainError):
            parse_verify_json("not-json")


if __name__ == "__main__":
    unittest.main()
