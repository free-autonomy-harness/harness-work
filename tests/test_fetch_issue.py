from __future__ import annotations

import json
import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import fetch_issue  # noqa: E402


class FetchIssueTest(unittest.TestCase):
    def test_known_models_uses_exact_chain_ids(self) -> None:
        text = fetch_issue.known_models()
        self.assertIn("moonshotai/kimi-k3.1-pro", text)
        self.assertIn("mistralai/mistral-large-4-1t-a52b", text)
        self.assertIn("z-ai/glm-5.3-flash", text)
        self.assertIn("minimaxai/minimax-m3.1-flash", text)
        self.assertIn("nvidia/nemotron-3.5-super-vl-120b-a12b", text)
        self.assertNotIn("nvidia/nemotron-3-ultra-550b-a55b", text)

    def test_verify_checks_renders_commands(self) -> None:
        text = fetch_issue.verify_checks(
            json.dumps([{"name": "readme-exists", "run": "test -s README.md"}])
        )
        self.assertIn("readme-exists", text)
        self.assertIn("test -s README.md", text)
        self.assertIn("проверок в манифесте нет", fetch_issue.verify_checks(""))

    def test_verify_checks_dict_payload_adds_node_vite_hints(self) -> None:
        """Живой баг lab issue-16: агент не знал про node-vite требования."""
        payload = json.dumps(
            {
                "checks": [{"name": "readme-exists", "run": "test -s README.md"}],
                "profiles": ["node-vite"],
            }
        )
        text = fetch_issue.verify_checks(payload)
        self.assertIn("readme-exists", text)
        self.assertIn("Профиль `node-vite`", text)
        self.assertIn("@vitest/coverage-v8", text)
        self.assertIn("@playwright/test", text)
        self.assertIn("package-lock.json", text)

    def test_verify_checks_profile_only_payload_still_renders_hints(self) -> None:
        """Профиль без явных команд не должен прятать свои требования."""
        payload = json.dumps({"checks": [], "profiles": ["node-vite"]})
        text = fetch_issue.verify_checks(payload)
        self.assertNotIn("проверок в манифесте нет", text)
        self.assertIn("Профиль `node-vite`", text)
        self.assertIn("@vitest/coverage-v8", text)

    def test_verify_checks_unknown_profile_ignored(self) -> None:
        payload = json.dumps({"checks": [], "profiles": ["unknown-x"]})
        self.assertIn("проверок в манифесте нет", fetch_issue.verify_checks(payload))

    def test_verify_checks_list_payload_still_supported(self) -> None:
        text = fetch_issue.verify_checks(
            json.dumps([{"name": "unit", "run": "pytest"}])
        )
        self.assertIn("pytest", text)
        self.assertNotIn("Профиль", text)

    def test_memory_disabled_does_not_read_snapshot(self) -> None:
        env = {
            "HARNESS_MEMORY_ENABLED": "false",
            "HARNESS_MEMORY_SHADOW": "false",
            "HARNESS_MEMORY_PLAYBOOK": "false",
        }
        with mock.patch.dict(os.environ, env, clear=False):
            with mock.patch.object(fetch_issue.structured_memory, "load_snapshot") as loader:
                section, report = fetch_issue.memory_context(
                    target="sandbox", issue=10, title="Task", body="Body"
                )
        loader.assert_not_called()
        self.assertEqual(section, "")
        self.assertFalse(report["enabled"])
        self.assertFalse(report["playbook"])

    def test_memory_enabled_and_shadow_use_same_retrieval(self) -> None:
        lesson = {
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
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / "memory.json"
            snapshot.write_text(json.dumps({"version": "v1", "lessons": [lesson]}))
            env = {
                "HARNESS_MEMORY_ENABLED": "true",
                "HARNESS_MEMORY_PLAYBOOK": "false",
                "HARNESS_MEMORY_SNAPSHOT": str(snapshot),
            }
            with mock.patch.dict(os.environ, env, clear=False):
                section, report = fetch_issue.memory_context(
                    target="sandbox", issue=11, title="Vite production Loading", body="dist"
                )
            self.assertIn("pages-source-only", section)
            self.assertEqual(report["lesson_ids"], ["pages-source-only"])
            with mock.patch.dict(
                os.environ,
                {
                    "HARNESS_MEMORY_ENABLED": "false",
                    "HARNESS_MEMORY_SHADOW": "true",
                    "HARNESS_MEMORY_PLAYBOOK": "false",
                    "HARNESS_MEMORY_SNAPSHOT": str(snapshot),
                },
                clear=False,
            ):
                shadow, shadow_report = fetch_issue.memory_context(
                    target="sandbox", issue=11, title="Vite production Loading", body="dist"
                )
            self.assertEqual(shadow, "")
            self.assertEqual(shadow_report["lesson_ids"], ["pages-source-only"])

    def test_render_replaces_all_placeholders(self) -> None:
        text = fetch_issue.render(
            "A={{A}} B={{B}}", {"A": "x", "B": "y"}
        )
        self.assertEqual(text, "A=x B=y")

    def test_prompt_template_has_no_hardcoded_iteration_limit(self) -> None:
        """Живой баг аудита CAPABILITIES: шаблон показывал агенту «/ 7» при
        реальном лимите 30 (MAX_ITERATIONS) — агент мог завершиться раньше."""
        template = (SCRIPTS / "prompt.md").read_text(encoding="utf-8")
        self.assertNotIn("/ 7", template)
        self.assertIn("{{MAX_ITERATIONS}}", template)
        with mock.patch.dict(os.environ, {"HARNESS_MAX_CONTINUES_PER_ISSUE": "30"}):
            rendered = fetch_issue.render(
                template, {"ITERATION": 2, "MAX_ITERATIONS": os.environ["HARNESS_MAX_CONTINUES_PER_ISSUE"]}
            )
        self.assertIn("Iteration: 2 / 30", rendered)

    def test_load_state_reads_latest_marker(self) -> None:
        calls: list[str] = []

        def fake_get(path: str, token: str) -> dict:
            calls.append(path)
            if path.endswith("/comments?per_page=100&page=1"):
                return [
                    {
                        "user": {"login": "free-autonomy-harness-bot[bot]"},
                        "body": fetch_issue.STATE_MARKER
                        + "\n```json\n"
                        + json.dumps({"iteration": 1, "finished": False})
                        + "\n```\n",
                    },
                    {
                        "user": {"login": "attacker"},
                        "body": fetch_issue.STATE_MARKER
                        + "\n```json\n"
                        + json.dumps({"iteration": 99, "finished": True})
                        + "\n```\n",
                    },
                ]
            return {}

        with mock.patch.object(fetch_issue, "api_get", fake_get):
            state = fetch_issue.load_state(
                "token",
                "org/harness-core",
                3,
                bot_login="free-autonomy-harness-bot[bot]",
            )
        self.assertEqual(state, {"iteration": 1, "finished": False})
        self.assertEqual(
            calls, ["/repos/org/harness-core/issues/3/comments?per_page=100&page=1"]
        )


if __name__ == "__main__":
    unittest.main()
