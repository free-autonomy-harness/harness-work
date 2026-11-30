from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import progress  # noqa: E402


class ProgressTest(unittest.TestCase):
    def test_render_contains_marker_and_stages(self) -> None:
        text = progress.render(
            {"agent": {"state": "done", "detail": "route=x"}, "pr": {"state": "running"}}
        )
        self.assertIn(progress.MARKER, text)
        self.assertIn("Агент и модель", text)
        self.assertIn("route=x", text)
        self.assertIn("Внешняя проверка", text)

    def test_redact_hides_key(self) -> None:
        import os
        from unittest import mock

        with mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "secret-key-12345"}, clear=False):
            text = progress.redact("key=secret-key-12345")
        self.assertNotIn("secret-key-12345", text)
        self.assertIn("***", text)


if __name__ == "__main__":
    unittest.main()
