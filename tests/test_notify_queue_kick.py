"""Очередь самоподдерживающаяся: notify пинает `core / dispatch` после прогона.

Живой факт 2026-12-07: fain#25 ждал очередь >1 часа — cron GitHub
откладывается на часы, а триггер у dispatch был только labeled. Теперь
notify после обработки agent-run (успех и fatal) dispatch'ит core/dispatch.
"""
from __future__ import annotations

import os
import unittest
from pathlib import Path
from unittest import mock

import notify


class NotifyQueueKickTest(unittest.TestCase):
    def test_kick_dispatches_on_default_branch(self) -> None:
        calls = []

        def fake_api(method, path, token, data=None):
            calls.append((method, path, data))
            if method == "GET":
                return {"default_branch": "develop"}
            return {}

        with mock.patch.dict(os.environ, {"GH_TOKEN": "t", "CORE_REPO": "o/core"}):
            with mock.patch.object(notify, "api", side_effect=fake_api):
                notify.kick_core_dispatch()
        self.assertIn(("POST", "/repos/o/core/actions/workflows/dispatch.yml/dispatches",
                       {"ref": "develop"}), calls)

    def test_kick_is_silent_without_token_or_repo(self) -> None:
        calls = []
        with mock.patch.dict(os.environ, {"GH_TOKEN": "", "CORE_REPO": ""}, clear=True):
            with mock.patch.object(notify, "api", side_effect=lambda *a, **k: calls.append(a)):
                notify.kick_core_dispatch()
        self.assertEqual(calls, [])

    def test_kick_failure_does_not_raise(self) -> None:
        with mock.patch.dict(os.environ, {"GH_TOKEN": "t", "CORE_REPO": "o/core"}):
            with mock.patch.object(notify, "api", side_effect=Exception("boom")):
                notify.kick_core_dispatch()  # не должно подниматься


if __name__ == "__main__":
    unittest.main()
