from __future__ import annotations

import json
import sys
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import test_user as tu  # noqa: E402


class VerdictParseTest(unittest.TestCase):
    def test_plain_json(self) -> None:
        raw = json.dumps({
            "verdict": "new_tasks",
            "aligned_with_issue": True,
            "good": ["страница грузится"],
            "broken": [],
            "missing": ["rate limit"],
            "tasks": [{"title": "Добавить rate limit", "details": "429 на флуд",
                       "priority": "high", "from_issue": True}],
        })
        verdict = tu.parse_verdict(raw)
        self.assertEqual(verdict["verdict"], "new_tasks")
        self.assertEqual(len(verdict["tasks"]), 1)

    def test_markdown_wrapped_json(self) -> None:
        raw = "Вот моя оценка:\n```json\n{\"verdict\": \"done\", \"tasks\": []}\n```"
        self.assertEqual(tu.parse_verdict(raw)["verdict"], "done")

    def test_non_json_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            tu.parse_verdict("мне всё понравилось")

    def test_unknown_verdict_is_an_error(self) -> None:
        with self.assertRaises(ValueError):
            tu.parse_verdict('{"verdict": "вроде норм"}')

    def test_junk_tasks_dropped(self) -> None:
        raw = json.dumps({
            "verdict": "continue",
            "tasks": ["строка вместо объекта", {"details": "без title"}, None,
                      {"title": "нормальная", "details": "делать"}],
        })
        verdict = tu.parse_verdict(raw)
        self.assertEqual([t["title"] for t in verdict["tasks"]], ["нормальная"])


class CapTest(unittest.TestCase):
    def test_cap_limits_queued_tasks(self) -> None:
        verdict = {"tasks": [
            {"title": "низкий", "priority": "low"},
            {"title": "высокий", "priority": "high"},
            {"title": "средний", "priority": "medium"},
        ]}
        old = tu.MAX_TASKS_PER_RUN
        try:
            tu.MAX_TASKS_PER_RUN = 1
            queued = tu.pick_queued_tasks(verdict)
        finally:
            tu.MAX_TASKS_PER_RUN = old
        self.assertEqual([t["title"] for t in queued], ["высокий"])

    def test_cap_zero_queues_nothing(self) -> None:
        old = tu.MAX_TASKS_PER_RUN
        try:
            tu.MAX_TASKS_PER_RUN = 0
            self.assertEqual(tu.pick_queued_tasks({"tasks": [{"title": "x"}]}), [])
        finally:
            tu.MAX_TASKS_PER_RUN = old


class RenderTest(unittest.TestCase):
    def test_comment_sections_and_marker(self) -> None:
        verdict = tu.parse_verdict(json.dumps({
            "verdict": "continue",
            "aligned_with_issue": False,
            "good": ["страница открывается"],
            "broken": ["кнопка Retry ничего не делает"],
            "missing": ["обработка 429"],
            "tasks": [{"title": "починить Retry", "details": "клик -> retry",
                       "priority": "high"}],
        }))
        text = tu.render_comment(verdict, live_url="https://x.test/", shots=[])
        self.assertIn("остались пробелы", text)
        self.assertIn("нет — есть расхождения", text)
        self.assertIn("### Сломано/раздражает", text)
        self.assertIn("кнопка Retry ничего не делает", text)
        self.assertIn("<!-- harness-test-user v1 -->", text)

    def test_done_verdict_header(self) -> None:
        verdict = tu.parse_verdict('{"verdict": "done"}')
        text = tu.render_comment(verdict, live_url="https://x.test/", shots=[])
        self.assertIn("соответствует изначальному ишью", text)


class TaskBodyTest(unittest.TestCase):
    def test_body_links_parent(self) -> None:
        body = tu.task_body(
            {"title": "t", "details": "d", "priority": "high"},
            parent_issue=13, parent_repo="o/core",
        )
        self.assertIn("o/core#13", body)
        self.assertIn("Done when", body)
        self.assertIn("high", body)


class SpecTest(unittest.TestCase):
    def test_render_spec_captures_requirements(self) -> None:
        issue = {"title": "[sandbox] Fix whitescreen", "body": "Требования:\n- base path\n- /api/chat"}
        spec = tu.render_spec(issue, verdict={"good": ["страница грузится"]})
        self.assertIn("# SPEC: требования проекта", spec)
        self.assertIn("[sandbox] Fix whitescreen", spec)
        self.assertIn("- base path", spec)
        self.assertIn("Подтверждённо работает", spec)
        self.assertIn("страница грузится", spec)
        self.assertNotIn("```json", spec)

    def test_create_spec_pr_puts_file_on_branch(self) -> None:
        calls: list[tuple[str, str, dict | None]] = []

        class FakeGH:
            def _request(self, method, path, data=None):
                calls.append((method, path, data))
                if method == "GET" and "/git/ref/heads/" in path:
                    return {"object": {"sha": "a" * 40}}
                if method == "POST" and path.endswith("/git/refs"):
                    return {"ref": data["ref"]}
                if method == "PUT" and "/contents/SPEC.md" in path:
                    return {"commit": {"sha": "c" * 40}}
                if method == "POST" and path.endswith("/pulls"):
                    return {"number": 7}
                raise AssertionError(f"unexpected {method} {path}")

        result = tu.create_spec_pr(
            FakeGH(),  # type: ignore[arg-type]
            target_repo="o/sandbox",
            base_branch="main",
            spec_content="# SPEC",
            source_issue=13,
            token="t",
        )
        self.assertTrue(result["branch"].startswith("harness/spec-13-"))
        self.assertEqual(result["commit"], "c" * 40)
        self.assertEqual(result["pr"], 7)
        methods = [(m, p) for m, p, _ in calls]
        self.assertIn(("POST", "/repos/o/sandbox/git/refs"), methods)
        self.assertIn(("PUT", "/repos/o/sandbox/contents/SPEC.md"), methods)
        self.assertIn(("POST", "/repos/o/sandbox/pulls"), methods)
        # ветка создана от base main
        self.assertEqual(calls[0][2], None)
        self.assertEqual(calls[1][2]["sha"], "a" * 40)


class FallbackChainTest(unittest.TestCase):
    def setUp(self) -> None:
        self.calls: list[str] = []

    def fake_call(self, content_by_model: dict[str, str | Exception]):
        def _call(api_key, *, prompt, issue_text, screenshots, model, evidence="", timeout=180):
            self.calls.append(model)
            value = content_by_model[model]
            if isinstance(value, Exception):
                raise value
            return value
        return _call

    def test_empty_content_falls_to_next_model(self) -> None:
        content = {"vl": "", "text": '{"verdict": "done", "tasks": []}'}
        with mock.patch.object(tu, "nvidia_vision_call", side_effect=self.fake_call(content)):
            raw, used, errors = tu.review_with_fallback(
                "key", prompt="p", issue_text="i", screenshots=[], html=b"<html></html>",
                models=["vl", "text"], is_valid=tu.verdict_is_parseable,
            )
        self.assertEqual(used, "text")
        self.assertEqual(errors, ["vl: empty content"])
        self.assertEqual(self.calls, ["vl", "text"])

    def test_unparseable_verdict_falls_to_next_model(self) -> None:
        content = {"a": "Мне всё понравилось", "b": '{"verdict": "continue"}'}
        with mock.patch.object(tu, "nvidia_vision_call", side_effect=self.fake_call(content)):
            raw, used, errors = tu.review_with_fallback(
                "key", prompt="p", issue_text="i", screenshots=[], html=b"",
                models=["a", "b"], is_valid=tu.verdict_is_parseable,
            )
        self.assertEqual(used, "b")
        self.assertTrue(any("unparseable" in e for e in errors))

    def test_all_models_failed_raises_with_errors(self) -> None:
        content = {"a": "", "b": mock.sentinel.call}  # b кидает сетевую ошибку
        def fake(cmd, **kwargs):
            pass
        with mock.patch.object(
            tu, "nvidia_vision_call",
            side_effect=[
                "",  # a: пустой content
                __import__("urllib").error.URLError("boom"),  # b: сетевая ошибка
            ],
        ):
            with self.assertRaisesRegex(RuntimeError, "all review models failed"):
                tu.review_with_fallback(
                    "key", prompt="p", issue_text="i", screenshots=[], html=b"",
                    models=["a", "b"],
                )

    def test_vision_model_gets_images_text_model_gets_digest(self) -> None:
        seen: dict[str, list] = {}

        def _call(api_key, *, prompt, issue_text, screenshots, model, evidence="", timeout=180):
            seen[model] = list(screenshots)
            # VL возвращает прозу (невалидный вердикт) -> цепочка идёт дальше.
            return "мне всё понравилось" if "vl" in model else '{"verdict": "done"}'

        with mock.patch.object(tu, "nvidia_vision_call", side_effect=_call):
            raw, used, errors = tu.review_with_fallback(
                "key", prompt="p", issue_text="i",
                screenshots=[Path("x.png")], html=b"",
                models=["nvidia/nemotron-3.5-super-vl-120b-a12b", "nvidia/moonshotai/kimi-k3.1-pro"],
                is_valid=tu.verdict_is_parseable,
            )
        self.assertEqual(used, "nvidia/moonshotai/kimi-k3.1-pro")
        self.assertEqual(list(seen), [
            "nvidia/nemotron-3.5-super-vl-120b-a12b",
            "nvidia/moonshotai/kimi-k3.1-pro",
        ])
        self.assertEqual(seen, {
            "nvidia/nemotron-3.5-super-vl-120b-a12b": [Path("x.png")],
            "nvidia/moonshotai/kimi-k3.1-pro": [Path("x.png")],
        })
        self.assertTrue(any("unparseable" in e for e in errors))


class HtmlDigestTest(unittest.TestCase):
    def test_digest_extracts_title_headings_and_text(self) -> None:
        html = (b"<html><head><title>AI Chat</title></head><body>"
                b"<h1>Welcome</h1><button>Retry</button>"
                b"<script>var secret='nope';</script><p>Hello world</p></body></html>")
        digest = tu.html_digest(html)
        self.assertIn("page title: AI Chat", digest)
        self.assertIn("h1: Welcome", digest)
        self.assertIn("button: Retry", digest)
        self.assertIn("Hello world", digest)
        self.assertNotIn("nope", digest)

    def test_digest_is_bounded(self) -> None:
        digest = tu.html_digest(b"<p>" + b"x" * 200000 + b"</p>")
        self.assertLessEqual(len(digest), 5000)


class ModelChainTest(unittest.TestCase):
    def test_default_chain_models_exist_in_harness_chain(self) -> None:
        """ID моделей должны совпадать с model_chain.json (без лишних префиксов).

        Регрессия: префикс 'nvidia/' от OpenCode попадал в ID для API NVIDIA
        (moonshotai/kimi-k3.1-pro превратился в nvidia/moonshotai/... -> 404).
        """
        chain = json.loads((SCRIPTS / "model_chain.json").read_text(encoding="utf-8"))
        known = {route["model"] for route in chain}
        for model in filter(None, tu.DEFAULT_MODEL_CHAIN.split(",")):
            self.assertIn(model.strip(), known, model)

    def test_review_budget_is_enough_for_reasoning_model(self) -> None:
        self.assertGreaterEqual(tu.REVIEW_MAX_TOKENS, 4096)


class RequirementsSourceTest(unittest.TestCase):
    def test_spec_md_takes_priority_when_present(self) -> None:
        class GH:
            def get_file(self, repo, path, ref="main"):
                assert repo == "o/sandbox" and path == "SPEC.md"
                return "# SPEC: требования проекта\n- base path"
            def get_issue(self, repo, number):
                raise AssertionError("issue must not be read when SPEC exists")

        text, source = tu.requirements_source(
            GH(), issue_repo="o/core", issue=13, spec_repo="o/sandbox"
        )
        self.assertIn("SPEC: требования проекта", text)
        self.assertIn("надзор после done", source)

    def test_falls_back_to_issue_when_spec_missing(self) -> None:
        class GH:
            def get_file(self, repo, path, ref="main"):
                return None
            def get_issue(self, repo, number):
                return {"title": "[sandbox] fix", "body": "требования"}

        text, source = tu.requirements_source(
            GH(), issue_repo="o/core", issue=13, spec_repo="o/sandbox"
        )
        self.assertIn("[sandbox] fix", text)
        self.assertIn("o/core#13", source)

    def test_no_spec_repo_means_issue(self) -> None:
        class GH:
            def get_file(self, repo, path, ref="main"):
                raise AssertionError("must not be called")
            def get_issue(self, repo, number):
                return {"title": "t", "body": "b"}

        text, source = tu.requirements_source(GH(), issue_repo="o/core", issue=5)
        self.assertEqual(text, "# t\n\nb")
        self.assertIn("#5", source)


class ImageTest(unittest.TestCase):
    def test_image_data_url_roundtrip(self) -> None:
        import base64
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "shot.png"
            path.write_bytes(b"\x89PNG\r\n\x1a\nfake")
            url = tu.image_data_url(path)
        self.assertTrue(url.startswith("data:image/png;base64,"))
        self.assertEqual(base64.b64decode(url.split(",", 1)[1]), b"\x89PNG\r\n\x1a\nfake")

    def test_oversized_image_is_skipped(self) -> None:
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "big.png"
            path.write_bytes(b"x" * (tu.MAX_IMAGE_BYTES + 10))
            self.assertIsNone(tu.image_data_url(path))


class EvidenceTest(unittest.TestCase):
    """collect_evidence: доказательства из комментариев бота попадают в промпт."""

    BOT = "free-autonomy-harness-bot[bot]"

    def gh(self, comments: list[dict]) -> tuple[object, list[tuple[str, int]]]:
        calls: list[tuple[str, int]] = []

        class FakeGH:
            def get_comments(self, repo: str, number: int) -> list[dict]:
                calls.append((repo, number))
                return comments

        return FakeGH(), calls

    def test_progress_and_done_comments_become_evidence(self) -> None:
        comments = [
            {"user": {"login": self.BOT}, "id": 1, "created_at": "2026-12-01T10:00:00Z",
             "body": "<!-- harness-progress v1 -->\n### verify\n"
                     "- typecheck: ok\n- build: ok\n- verify-live: ok"},
            {"user": {"login": self.BOT}, "id": 2, "created_at": "2026-12-02T10:00:00Z",
             "body": "## Harness: готово\n\nМаршрут: planner → coder → reviewer\n"
                     "Файлы: app.py\nPR #42 смержен"},
        ]
        gh, calls = self.gh(comments)
        evidence = tu.collect_evidence(gh, "o/core", 13)
        self.assertEqual(calls, [("o/core", 13)])
        self.assertTrue(evidence.startswith("## Доказательства из пайплайна"))
        self.assertIn("typecheck: ok", evidence)
        self.assertIn("verify-live: ok", evidence)
        self.assertIn("PR #42 смержен", evidence)
        # свежие первыми: итог прогона раньше отчёта о стадиях
        self.assertLess(evidence.index("Harness: готово"), evidence.index("typecheck: ok"))
        # машинный маркер не дублируется в выводе (секция его заменяет)
        self.assertNotIn("<!-- harness-progress v1 -->", evidence)

    def test_other_users_and_unmarked_bot_comments_ignored(self) -> None:
        comments = [
            {"user": {"login": "alice"}, "id": 3, "created_at": "2026-12-03T10:00:00Z",
             "body": "<!-- harness-progress v1 -->\nподделка от чужого логина"},
            {"user": {"login": self.BOT}, "id": 1, "created_at": "2026-12-01T10:00:00Z",
             "body": "обычный комментарий бота без маркеров"},
            {"user": {"login": self.BOT}, "id": 2, "created_at": "2026-12-02T10:00:00Z",
             "body": "<!-- harness-progress v1 -->\n### external\n- deploy: ok"},
        ]
        evidence = tu.collect_evidence(self.gh(comments)[0], "o/core", 13)
        self.assertIn("deploy: ok", evidence)
        self.assertNotIn("подделка", evidence)
        self.assertNotIn("обычный комментарий", evidence)

    def test_no_matching_comments_returns_empty(self) -> None:
        comments = [
            {"user": {"login": self.BOT}, "id": 1, "body": "без маркеров"},
            {"user": {"login": "bob"}, "id": 2, "body": "## Harness: готово"},
        ]
        self.assertEqual(tu.collect_evidence(self.gh(comments)[0], "o/core", 13), "")

    def test_gh_failure_returns_empty(self) -> None:
        class BrokenGH:
            def get_comments(self, repo: str, number: int) -> list[dict]:
                raise RuntimeError("api down")

        self.assertEqual(tu.collect_evidence(BrokenGH(), "o/core", 13), "")

    def test_evidence_capped_at_6000_chars(self) -> None:
        comments = [
            {"user": {"login": self.BOT}, "id": i, "created_at": f"2026-12-0{i}T00:00:00Z",
             "body": "<!-- harness-progress v1 -->\n" + "x" * 4000}
            for i in (1, 2, 3)
        ]
        evidence = tu.collect_evidence(self.gh(comments)[0], "o/core", 13)
        self.assertLessEqual(len(evidence), tu.EVIDENCE_MAX_CHARS)
        self.assertIn("Доказательства", evidence)

    def _captured_prompt_text(self, *, evidence: str) -> str:
        """Реальный nvidia_vision_call с перехватом HTTP: что ушло в text-части."""
        captured: list[dict] = []

        class FakeResp:
            def __enter__(self) -> "FakeResp":
                return self

            def __exit__(self, *exc: object) -> bool:
                return False

            def read(self) -> bytes:
                return json.dumps(
                    {"choices": [{"message": {"content": '{"verdict": "done"}'},
                                  "finish_reason": "stop"}]}
                ).encode("utf-8")

        def fake_urlopen(req, timeout=180):
            captured.append(json.loads(req.data.decode("utf-8")))
            return FakeResp()

        with mock.patch.object(tu.urllib.request, "urlopen", fake_urlopen):
            tu.nvidia_vision_call(
                "key", prompt="РУБРИКА", issue_text="Текст ишью",
                screenshots=[], evidence=evidence, model="plain-text-model",
            )
        return captured[0]["messages"][0]["content"][0]["text"]

    def test_empty_evidence_omits_section_in_prompt(self) -> None:
        text = self._captured_prompt_text(evidence="")
        self.assertIn("## Изначальное ишью", text)
        self.assertNotIn("Доказательства", text)

    def test_evidence_added_after_issue_section(self) -> None:
        text = self._captured_prompt_text(
            evidence="## Доказательства из пайплайна\n### Прогресс\n- verify-live: ok"
        )
        self.assertIn("verify-live: ok", text)
        self.assertLess(
            text.index("## Изначальное ишью"),
            text.index("Доказательства из пайплайна"),
        )

    def test_review_chain_passes_evidence_through(self) -> None:
        seen: dict[str, str] = {}

        def _call(api_key, *, prompt, issue_text, screenshots, evidence="", model=None,
                  timeout=180):
            seen[model] = evidence
            return '{"verdict": "done"}'

        with mock.patch.object(tu, "nvidia_vision_call", side_effect=_call):
            tu.review_with_fallback(
                "key", prompt="p", issue_text="i", screenshots=[], html=b"",
                models=["m"], evidence="доказательство",
            )
        self.assertEqual(seen["m"], "доказательство")


if __name__ == "__main__":
    unittest.main()
