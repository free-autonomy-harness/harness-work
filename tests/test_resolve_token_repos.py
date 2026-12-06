"""Runtime-проверка scope для actions/create-github-app-token.

``work/scripts/resolve_token_repos.py`` считает список ``owner/name``
репозиториев для токена агента. Статический YAML-тест
(``test_agent_token_scope.py``) фиксирует проводку workflow; этот модуль
исполняет сам скрипт и проверяет runtime-инвариант: immune-репозитории
(``harness-verify``, ``manage-settings``) в токен попасть не могут.
"""
from __future__ import annotations

import subprocess
import sys
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "resolve_token_repos.py"
IMMUNE = "free-autonomy-harness/harness-verify,free-autonomy-harness/manage-settings"
TARGET = "free-autonomy-harness/harness-sandbox"
ISSUE = "free-autonomy-harness/harness-core"
VERIFY = "free-autonomy-harness/harness-verify"
MANAGE = "free-autonomy-harness/manage-settings"


def run_resolver(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def resolve(target: str, issue: str, immune: str = IMMUNE) -> subprocess.CompletedProcess[str]:
    return run_resolver(
        "--target-repo", target,
        "--issue-repo", issue,
        "--immune-list", immune,
    )


class ResolveTokenReposTest(unittest.TestCase):
    # --- валидные случаи -------------------------------------------------

    def test_target_only_when_issue_repo_equals_target(self) -> None:
        result = resolve(TARGET, TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), TARGET)

    def test_target_and_issue_repos(self) -> None:
        result = resolve(TARGET, ISSUE)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), f"{TARGET},{ISSUE}")

    def test_target_and_issue_are_deduplicated(self) -> None:
        result = resolve(TARGET, TARGET)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip().count(",") + 1, 1)

    def test_dedup_is_case_insensitive(self) -> None:
        result = resolve(TARGET, TARGET.upper())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), TARGET)

    # --- immune-репозитории ----------------------------------------------

    def test_immune_verify_as_target_rejected(self) -> None:
        result = resolve(VERIFY, ISSUE)
        self.assertEqual(result.returncode, 2)
        self.assertIn("immune", result.stderr.lower())
        self.assertIn(VERIFY, result.stderr)

    def test_immune_verify_as_issue_rejected(self) -> None:
        result = resolve(TARGET, VERIFY)
        self.assertEqual(result.returncode, 2)
        self.assertIn("immune", result.stderr.lower())
        self.assertIn(VERIFY, result.stderr)

    def test_immune_manage_settings_as_target_rejected(self) -> None:
        result = resolve(MANAGE, ISSUE)
        self.assertEqual(result.returncode, 2)
        self.assertIn("immune", result.stderr.lower())
        self.assertIn(MANAGE, result.stderr)

    def test_immune_manage_settings_as_issue_rejected(self) -> None:
        result = resolve(TARGET, MANAGE)
        self.assertEqual(result.returncode, 2)
        self.assertIn("immune", result.stderr.lower())
        self.assertIn(MANAGE, result.stderr)

    def test_immune_match_is_case_insensitive(self) -> None:
        result = resolve("free-autonomy-harness/Harness-Verify", ISSUE)
        self.assertEqual(result.returncode, 2)
        self.assertIn("immune", result.stderr.lower())

    def test_custom_immune_list_is_enforced(self) -> None:
        result = resolve("acme/secret", ISSUE, immune="acme/secret")
        self.assertEqual(result.returncode, 2)
        self.assertIn("acme/secret", result.stderr)

    def test_empty_immune_entry_fails_closed(self) -> None:
        result = resolve(TARGET, ISSUE, immune="free-autonomy-harness/harness-verify,," + MANAGE)
        self.assertEqual(result.returncode, 2)
        self.assertIn("immune-list", result.stderr)

    # --- невалидные форматы ----------------------------------------------

    def test_empty_target_repo_rejected(self) -> None:
        result = resolve("", ISSUE)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.strip())

    def test_empty_issue_repo_rejected(self) -> None:
        result = resolve(TARGET, "")
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.strip())

    def test_whitespace_only_repo_rejected(self) -> None:
        result = resolve("   ", ISSUE)
        self.assertEqual(result.returncode, 2)
        self.assertTrue(result.stderr.strip())

    def test_repo_without_slash_rejected(self) -> None:
        result = resolve("harness-sandbox", ISSUE)
        self.assertEqual(result.returncode, 2)

    def test_missing_owner_rejected(self) -> None:
        result = resolve("/harness-sandbox", ISSUE)
        self.assertEqual(result.returncode, 2)

    def test_missing_name_rejected(self) -> None:
        result = resolve("free-autonomy-harness/", ISSUE)
        self.assertEqual(result.returncode, 2)

    def test_too_many_parts_rejected(self) -> None:
        result = resolve("free-autonomy-harness/nested/harness-sandbox", ISSUE)
        self.assertEqual(result.returncode, 2)

    def test_special_characters_rejected(self) -> None:
        for bad in (
            "free autonomia/harness-sandbox",
            "owner/name;rm -rf /",
            "owner/na$(reboot)me",
            "owner/na*me",
            "owner/name?tab=readme",
            "owner/na\\me",
        ):
            with self.subTest(bad=bad):
                result = resolve(bad, ISSUE)
                self.assertEqual(result.returncode, 2)
                self.assertTrue(result.stderr.strip())

    def test_dotted_names_accepted(self) -> None:
        result = resolve("free-autonomy-harness/harness.sandbox_1.2", ISSUE)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_missing_required_arguments_fail(self) -> None:
        result = run_resolver("--target-repo", TARGET)
        self.assertNotEqual(result.returncode, 0)

    def test_stderr_message_is_descriptive_for_immune(self) -> None:
        result = resolve(VERIFY, ISSUE)
        self.assertIn("--target-repo", result.stderr)
        self.assertIn("immune", result.stderr.lower())


if __name__ == "__main__":
    unittest.main()
