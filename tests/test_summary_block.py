"""Run-сводка харнеса в теле issue не должна попадать в постановку задачи.

Живой факт 2026-12 (issues 18-23 harness-core): у retrieved-прогонов core
дописывает в тело issue блок между `<!-- harness-summary v1 -->` и
`<!-- /harness-summary -->`, а `fetch_issue.py` собирал prompt из сырого
тела — сводка прошлого прогона попадала в `## Task` как часть постановки.
"""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import issue_summary  # noqa: E402
import test_user  # noqa: E402
from issue_summary import SUMMARY_END, SUMMARY_START, strip_run_summary  # noqa: E402


def block(inner: str = "## Harness: текущее состояние\n- Продолжение: **3**") -> str:
    return f"{SUMMARY_START}\n{inner}\n{SUMMARY_END}"


class StripRunSummaryTest(unittest.TestCase):
    def test_body_without_summary_untouched(self) -> None:
        body = "Сделай калькулятор.\n\n## Done when\n\n- [ ] 2+2=4"
        self.assertEqual(strip_run_summary(body), body)

    def test_closed_block_removed(self) -> None:
        body = f"Сделай калькулятор.\n\n{block()}\n"
        self.assertEqual(strip_run_summary(body), "Сделай калькулятор.")

    def test_unclosed_block_tail_removed(self) -> None:
        """Обрыв прогона между маркерами: хвост после START — тоже сводка."""
        body = (
            "Сделай калькулятор.\n\n"
            f"{SUMMARY_START}\n## Harness: текущее состояние\n- Продолжение: **4**\n"
        )
        self.assertEqual(strip_run_summary(body), "Сделай калькулятор.")

    def test_only_summary_is_empty(self) -> None:
        """Тело, состоящее из одной сводки, превращается в пустую постановку
        (fetch_issue обязан на этом падать — см. test_fetch_issue.py)."""
        self.assertEqual(strip_run_summary(block()), "")

    def test_summary_in_middle_keeps_task_parts(self) -> None:
        body = f"Часть A.\n\n{block()}\n\nЧасть B."
        self.assertEqual(strip_run_summary(body), "Часть A.\n\nЧасть B.")

    def test_multiple_blocks_removed(self) -> None:
        body = f"A.\n{block()}\nB.\n{block('- Следующий шаг: x')}\nC."
        self.assertEqual(strip_run_summary(body), "A.\n\nB.\n\nC.")

    def test_idempotent_closed(self) -> None:
        body = f"Сделай X.\n\n{block()}\n"
        once = strip_run_summary(body)
        self.assertEqual(strip_run_summary(once), once)

    def test_idempotent_unclosed(self) -> None:
        body = f"Сделай X.\n\n{SUMMARY_START}\n- Продолжение: **4**\n"
        once = strip_run_summary(body)
        self.assertEqual(strip_run_summary(once), once)

    def test_idempotent_clean_body(self) -> None:
        body = "Сделай X.\n\nПодробности."
        self.assertEqual(strip_run_summary(strip_run_summary(body)), body)

    def test_orphan_end_marker_left_alone(self) -> None:
        """END без START — не наш блок: текст не трогаем."""
        body = f"Сделай X.\n\n{SUMMARY_END}\n"
        self.assertEqual(strip_run_summary(body), body.strip())

    def test_exact_core_render_shape(self) -> None:
        """Форма блока, которую пишет core/scripts/common.render_issue_summary."""
        body = (
            "Задача: собрать vitest-проект.\n\n"
            f"{SUMMARY_START}\n"
            "## Harness: текущее состояние\n"
            "- Продолжение: **2**\n"
            "- Завершено: **нет — работа продолжается**\n"
            "- Сабагентов за итерацию: **1**\n"
            "- Следующий шаг: добавить coverage-провайдер\n"
            "- План: lockfile | coverage | build\n"
            f"{SUMMARY_END}\n"
        )
        self.assertEqual(strip_run_summary(body), "Задача: собрать vitest-проект.")

    def test_markers_match_core_constants(self) -> None:
        """Маркеры сверены с core/scripts/common.py (трогать core нельзя)."""
        self.assertEqual(issue_summary.SUMMARY_START, "<!-- harness-summary v1 -->")
        self.assertEqual(issue_summary.SUMMARY_END, "<!-- /harness-summary -->")


class TestUserRequirementsCleanTest(unittest.TestCase):
    """test_user: SPEC и требования ревьюера строятся из «чистого» тела."""

    def test_render_spec_strips_run_summary(self) -> None:
        issue = {
            "title": "Калькулятор",
            "body": "Сделай калькулятор.\n\n" + block("- Следующий шаг: продолжить"),
        }
        spec = test_user.render_spec(issue)
        self.assertIn("Сделай калькулятор.", spec)
        self.assertNotIn("harness-summary", spec)
        self.assertNotIn("Следующий шаг", spec)

    def test_render_spec_keeps_task_without_summary(self) -> None:
        issue = {"title": "Калькулятор", "body": "Сделай калькулятор."}
        self.assertIn("Сделай калькулятор.", test_user.render_spec(issue))

    def test_requirements_source_strips_run_summary(self) -> None:
        class FakeGh:
            def get_file(self, repo: str, path: str, ref: str = "main"):
                return None

            def get_issue(self, repo: str, number: int):
                return {"title": "Калькулятор", "body": "Задача.\n" + block()}

        text, source = test_user.requirements_source(
            FakeGh(), issue_repo="org/harness-core", issue=5
        )
        self.assertEqual(source, "issue org/harness-core#5")
        self.assertIn("Задача.", text)
        self.assertNotIn("harness-summary", text)
        self.assertNotIn("Продолжение", text)


if __name__ == "__main__":
    unittest.main()
