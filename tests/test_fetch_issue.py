from __future__ import annotations

import json
import sys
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

    def test_render_replaces_all_placeholders(self) -> None:
        text = fetch_issue.render(
            "A={{A}} B={{B}}", {"A": "x", "B": "y"}
        )
        self.assertEqual(text, "A=x B=y")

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
