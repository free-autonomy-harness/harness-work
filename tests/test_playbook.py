from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import fetch_issue  # noqa: E402


@contextmanager
def memory_env(**overrides: str) -> Iterator[None]:
    """Изолировать memory-флаги от окружения, в котором запущены тесты."""
    env = {
        "HARNESS_MEMORY_ENABLED": "false",
        "HARNESS_MEMORY_SHADOW": "false",
        "HARNESS_MEMORY_PLAYBOOK": "false",
        "HARNESS_MEMORY_STRICT": "false",
    }
    env.update(overrides)
    with mock.patch.dict(os.environ, env, clear=True):
        yield


def published_lesson() -> dict[str, object]:
    return {
        "id": "pages-source-only",
        "target": "sandbox",
        "task_type": "general",
        "language": "",
        "symptom": "Production Loading after Vite deploy",
        "cause": "Source index published instead of dist",
        "action": "Verify production HTML and browser before merge",
        "verify_evidence": "Source fixture failed and built fixture passed",
        "source_run": "run-1",
        "source_issue": 10,
        "created_at": "2026-12-02T00:00:00Z",
        "status": "published",
    }


class PlaybookTest(unittest.TestCase):
    def context(self) -> tuple[str, dict[str, object]]:
        return fetch_issue.memory_context(
            target="sandbox", issue=11, title="Vite production Loading", body="dist"
        )

    def test_baseline_does_not_read_files_or_change_prompt(self) -> None:
        with memory_env():
            with mock.patch.object(fetch_issue, "load_playbook") as playbook_loader:
                with mock.patch.object(
                    fetch_issue.structured_memory, "load_snapshot"
                ) as snapshot_loader:
                    section, report = self.context()
        playbook_loader.assert_not_called()
        snapshot_loader.assert_not_called()
        self.assertEqual(section, "")
        self.assertFalse(report["playbook"])
        self.assertEqual(report["playbook_sha256"], "")

    def test_playbook_only_adds_section_and_file_digest(self) -> None:
        with memory_env(HARNESS_MEMORY_PLAYBOOK="1"):
            with mock.patch.object(
                fetch_issue.structured_memory, "load_snapshot"
            ) as snapshot_loader:
                section, report = self.context()
        snapshot_loader.assert_not_called()
        self.assertTrue(section.startswith("\n\n## Playbook (общие правила работы)\n\n"))
        self.assertIn(
            fetch_issue.PLAYBOOK_PATH.read_text(encoding="utf-8").strip(), section
        )
        self.assertNotIn("## Structured memory", section)
        self.assertTrue(report["playbook"])
        self.assertEqual(
            report["playbook_sha256"],
            hashlib.sha256(fetch_issue.PLAYBOOK_PATH.read_bytes()).hexdigest(),
        )
        self.assertIsNone(report["error"])

    def test_playbook_precedes_structured_memory_when_both_enabled(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "memory.json"
            snapshot.write_text(
                json.dumps({"version": "v1", "lessons": [published_lesson()]}),
                encoding="utf-8",
            )
            with memory_env(
                HARNESS_MEMORY_PLAYBOOK="yes",
                HARNESS_MEMORY_ENABLED="true",
                HARNESS_MEMORY_SNAPSHOT=str(snapshot),
            ):
                section, report = self.context()
        playbook_at = section.index("## Playbook (общие правила работы)")
        memory_at = section.index("## Structured memory (reference only)")
        self.assertLess(playbook_at, memory_at)
        self.assertIn("pages-source-only", section)
        self.assertEqual(report["lesson_ids"], ["pages-source-only"])
        self.assertTrue(report["playbook_sha256"])

    def test_shadow_reads_playbook_but_does_not_change_prompt(self) -> None:
        with memory_env(HARNESS_MEMORY_PLAYBOOK="on", HARNESS_MEMORY_SHADOW="true"):
            with mock.patch.object(
                fetch_issue.structured_memory, "load_snapshot", return_value=("digest", [])
            ) as snapshot_loader:
                section, report = self.context()
        snapshot_loader.assert_called_once()
        self.assertEqual(section, "")
        self.assertTrue(report["playbook"])
        self.assertTrue(report["shadow"])
        self.assertEqual(
            report["playbook_sha256"],
            hashlib.sha256(fetch_issue.PLAYBOOK_PATH.read_bytes()).hexdigest(),
        )

    def test_strict_missing_or_broken_playbook_raises(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cases: list[tuple[str, Path, type[BaseException]]] = []
            missing = root / "missing.md"
            cases.append(("missing", missing, FileNotFoundError))
            empty = root / "empty.md"
            empty.write_text("", encoding="utf-8")
            cases.append(("empty", empty, ValueError))
            invalid = root / "invalid.md"
            invalid.write_bytes(b"\xff")
            cases.append(("invalid UTF-8", invalid, UnicodeDecodeError))
            for name, path, error in cases:
                with self.subTest(name=name):
                    with memory_env(
                        HARNESS_MEMORY_PLAYBOOK="true",
                        HARNESS_MEMORY_STRICT="true",
                        HARNESS_MEMORY_PLAYBOOK_PATH=str(path),
                    ):
                        with self.assertRaises(error):
                            self.context()

    def test_missing_playbook_without_strict_fails_soft(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            missing = Path(tmp) / "missing.md"
            with memory_env(
                HARNESS_MEMORY_PLAYBOOK="true",
                HARNESS_MEMORY_PLAYBOOK_PATH=str(missing),
            ):
                section, report = self.context()
        self.assertEqual(section, "")
        self.assertTrue(report["playbook"])
        self.assertEqual(report["playbook_sha256"], "")
        self.assertIn("FileNotFoundError", str(report["error"]))

    def test_repository_playbook_is_compact_and_contains_no_secrets_or_urls(self) -> None:
        text = fetch_issue.PLAYBOOK_PATH.read_text(encoding="utf-8")
        self.assertTrue(text.strip())
        self.assertGreaterEqual(len(text.splitlines()), 15)
        self.assertLessEqual(len(text.splitlines()), 25)
        self.assertNotIn("http", text.lower())
        self.assertIsNone(re.search(r"\bwww\.", text, re.IGNORECASE))
        for marker in ("ghp_", "github_pat_", "sk-", "api_key", "secret", "token", "-----begin"):
            self.assertNotIn(marker, text.lower())


if __name__ == "__main__":
    unittest.main()
