from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
SCRIPTS = ROOT / "scripts"
sys.path.insert(0, str(SCRIPTS))

import notify  # noqa: E402

BOT = "free-autonomy-harness-bot[bot]"


class NotifyTest(unittest.TestCase):
    def test_failure_edits_single_progress_comment(self) -> None:
        """Провал агента — изменение комментария, а не новый комментарий."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            artifact = tmp_path / "artifact"
            artifact.mkdir()
            event_path = tmp_path / "event.json"
            event_path.write_text(
                json.dumps(
                    {
                        "workflow_run": {
                            "id": 46509194121,
                            "name": "agent sandbox issue-10",
                            "conclusion": "failure",
                            "html_url": "https://github.com/o/harness-work/actions/runs/46509194121",
                            "repository": {"full_name": "o/harness-work"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            calls: list[tuple[str, str, dict | None]] = []
            existing = {
                "id": 123,
                "user": {"login": BOT},
                "body": "text\n\n" + notify.MARKER + "\n```json\n{\"agent\":{\"state\":\"running\"}}\n```\n",
            }

            def fake_api(method: str, path: str, token: str, data: dict | None = None):
                calls.append((method, path, data))
                if method == "GET" and "/comments?" in path:
                    return [existing]
                return None

            env = {
                "GH_TOKEN": "x" * 12,
                "CORE_REPO": "o/harness-core",
                "WORK_REPO": "o/harness-work",
                "ARTIFACT_DIR": str(artifact),
                "GITHUB_EVENT_PATH": str(event_path),
                "HARNESS_BOT_LOGIN": BOT,
            }
            with mock.patch.object(notify, "api", side_effect=fake_api), mock.patch.dict(
                os.environ, env, clear=False
            ):
                self.assertEqual(notify.main(), 0)

            paths = [(m, p) for m, p, _ in calls]
            self.assertIn(("PATCH", "/repos/o/harness-core/issues/comments/123"), paths)
            self.assertIn(("DELETE", "/repos/o/harness-core/issues/10/labels/harness%3Aactive"), paths)
            self.assertIn(("POST", "/repos/o/harness-core/issues/10/labels"), paths)
            # Никакого отдельного «агент не даст патч»: только состояние/план.
            posted = [d for m, p, d in calls if m == "POST" and p.endswith("/comments")]
            self.assertTrue(posted)
            self.assertTrue(all(notify.STATE_MARKER in str(d.get("body")) for d in posted))
            # Ledger не должен оставаться от предыдущего успешного run.
            self.assertIn('"run_id": "46509194121"', posted[0]["body"])
            self.assertIn('"work_run_url": "https://github.com/o/harness-work/actions/runs/46509194121"', posted[0]["body"])
            self.assertIn('"publish_run_url": ""', posted[0]["body"])

    def test_failure_updates_existing_state_comment(self) -> None:
        """Если state уже есть, его редактируем, а не создаём второй."""
        with tempfile.TemporaryDirectory() as tmp:
            tmp_path = Path(tmp)
            artifact = tmp_path / "artifact"
            artifact.mkdir()
            event_path = tmp_path / "event.json"
            event_path.write_text(
                json.dumps(
                    {
                        "workflow_run": {
                            "id": 1,
                            "name": "agent sandbox issue-10",
                            "conclusion": "failure",
                            "html_url": "https://example.test/run",
                            "repository": {"full_name": "o/harness-work"},
                        }
                    }
                ),
                encoding="utf-8",
            )
            calls: list[tuple[str, str, dict | None]] = []
            existing = [
                {
                    "id": 9,
                    "user": {"login": BOT},
                    "body": "text\n\n" + notify.MARKER + "\n```json\n{\"agent\":{}}\n```\n",
                },
                {
                    "id": 10,
                    "user": {"login": BOT},
                    "body": (
                        "text\n\n"
                        + notify.STATE_MARKER
                        + "\n```json\n{\"iteration\":1,\"finished\":false,\"plan\":[\"шаг\"]}\n```\n"
                    ),
                },
            ]

            def fake_api(method: str, path: str, token: str, data: dict | None = None):
                calls.append((method, path, data))
                if method == "GET" and "/comments?" in path:
                    return existing
                return None

            env = {
                "GH_TOKEN": "x" * 12,
                "CORE_REPO": "o/harness-core",
                "WORK_REPO": "o/harness-work",
                "ARTIFACT_DIR": str(artifact),
                "GITHUB_EVENT_PATH": str(event_path),
                "HARNESS_BOT_LOGIN": BOT,
            }
            with mock.patch.object(notify, "api", side_effect=fake_api), mock.patch.dict(
                os.environ, env, clear=False
            ):
                notify.main()
            patched = [p for m, p, _ in calls if m == "PATCH"]
            self.assertIn("/repos/o/harness-core/issues/comments/10", patched)
            self.assertNotIn(
                "/repos/o/harness-core/issues/comments",
                [p for m, p, _ in calls if m == "POST"],
            )
            state_patch = next(
                d for m, p, d in calls
                if m == "PATCH" and p.endswith("/issues/comments/10")
            )
            self.assertIn('"run_id": "1"', state_patch["body"])
            self.assertIn('"work_run_url": "https://example.test/run"', state_patch["body"])
            self.assertIn('"publish_run_url": ""', state_patch["body"])

    def test_scripts_import_in_script_mode(self) -> None:
        """CI запускает `python scripts/x.py`: корень репозитория не в sys.path."""
        env = dict(os.environ)
        env.pop("PYTHONPATH", None)
        with tempfile.TemporaryDirectory() as tmp:
            for name in ("notify.py", "progress.py", "run_chain.py", "smoke_model.py"):
                proc = subprocess.run(
                    [sys.executable, str(SCRIPTS / name), "--help"],
                    cwd=tmp,
                    env=env,
                    text=True,
                    capture_output=True,
                )
                self.assertNotIn("ModuleNotFoundError", proc.stderr, name)
                self.assertNotIn("Traceback", proc.stderr, name)
                # notify не имеет --help: без GITHUB_EVENT_PATH он честно
                # возвращает 1, но больше не падает на импорте.
                expected = (0, 1) if name == "notify.py" else (0,)
                self.assertIn(proc.returncode, expected, f"{name}: {proc.stderr[-500:]}")


if __name__ == "__main__":
    unittest.main()
