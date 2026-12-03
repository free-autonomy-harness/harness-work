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
        def _call(api_key, *, prompt, issue_text, screenshots, model, timeout=180):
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

        def _call(api_key, *, prompt, issue_text, screenshots, model, timeout=180):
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


if __name__ == "__main__":
    unittest.main()
