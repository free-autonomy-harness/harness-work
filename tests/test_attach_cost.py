"""Тесты ops-инструмента пересчёта cost (work/scripts/attach_cost.py, P2.3)."""
from __future__ import annotations

import io
import json
import os
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import attach_cost  # noqa: E402

USAGE = {
    "calls": 3,
    "input_tokens": 100,
    "output_tokens": 20,
    "model": "moonshotai/kimi-k3.1-pro",
    "cost_status": "unknown",
}


class AttachCostTest(unittest.TestCase):
    def _artifact(self, tmp: str, *, name: str = "usage-kimi.json") -> Path:
        path = Path(tmp) / name
        path.write_text(json.dumps(USAGE), encoding="utf-8")
        return Path(tmp)

    def test_no_usage_files_reports_reason(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = attach_cost.main([
                    "--issue-repo", "o/core", "--issue", "14",
                    "--artifact-dir", tmp,
                ])
            self.assertEqual(rc, 1)
            data = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertFalse(data["attached"])
            self.assertIn("usage", data["reason"])

    def test_dry_run_prints_markdown_and_does_not_write(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._artifact(tmp)
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = attach_cost.main([
                    "--issue-repo", "o/core", "--issue", "14",
                    "--artifact-dir", tmp, "--run-id", "42",
                    "--work-repo", "o/work", "--dry-run",
                ])
            self.assertEqual(rc, 0)
            out = buf.getvalue()
            self.assertIn("Стоимость прогона", out)
            with mock.patch.object(attach_cost, "update_state") as upd:
                upd.assert_not_called()

    def test_attaches_to_state_comment(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._artifact(tmp)
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"GH_TOKEN": "t"}), \
                    mock.patch.object(attach_cost, "update_state") as upd, \
                    redirect_stdout(buf):
                rc = attach_cost.main([
                    "--issue-repo", "o/core", "--issue", "14",
                    "--artifact-dir", tmp, "--run-id", "42",
                    "--work-repo", "o/work",
                ])
            self.assertEqual(rc, 0)
            self.assertTrue(upd.called)
            args, kwargs = upd.call_args
            self.assertEqual(args[:3], ("t", "o/core", 14))
            self.assertIn("Стоимость прогона", kwargs["extra_body"])
            data = json.loads(buf.getvalue().strip().splitlines()[-1])
            self.assertTrue(data["attached"])

    def test_missing_token_fails_without_writing(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            self._artifact(tmp)
            env = {k: v for k, v in os.environ.items() if k != "GH_TOKEN"}
            buf = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True), \
                    mock.patch.object(attach_cost, "update_state") as upd, \
                    redirect_stdout(buf):
                rc = attach_cost.main([
                    "--issue-repo", "o/core", "--issue", "14",
                    "--artifact-dir", tmp,
                ])
            self.assertEqual(rc, 1)
            upd.assert_not_called()


if __name__ == "__main__":
    unittest.main()
