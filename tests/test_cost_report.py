from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import cost_report  # noqa: E402


def write_json(path: Path, payload: object) -> None:
    """Хелпер: записать JSON в файл."""
    path.write_text(json.dumps(payload), encoding="utf-8")


class SummarizeTest(unittest.TestCase):
    """summarize(): суммирование по usage-файлам, алиасы, битые файлы, meta."""

    def test_two_usage_files_aliases_and_broken_json(self) -> None:
        """Сумма по двум здоровым файлам; битый json не роняет и даёт нули."""
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "usage-alpha.json", {
                "route": "alpha",
                "model": "moonshotai/kimi-k3.1-pro",
                "api_calls": 3,
                "input_tokens": 100,
                "output_tokens": 50,
                "estimated_cost": 0.01,
            })
            write_json(artifact / "usage-beta.json", {
                "api_calls": "2",
                "prompt_tokens": 200,
                "completion_tokens": 80,
                "estimated_cost_usd": 0.02,
            })
            (artifact / "usage-gamma.json").write_text("{ битый json", encoding="utf-8")
            (artifact / "notes.txt").write_text("не usage", encoding="utf-8")

            summary = cost_report.summarize(artifact)

            self.assertEqual(
                [row["file"] for row in summary["rows"]],
                ["usage-alpha.json", "usage-beta.json", "usage-gamma.json"],
            )
            alpha, beta, gamma = summary["rows"]
            self.assertEqual(alpha["route"], "alpha")
            self.assertEqual(alpha["model"], "moonshotai/kimi-k3.1-pro")
            # маршрут из имени файла, когда его нет в данных
            self.assertEqual(beta["route"], "beta")
            # алиасы prompt_tokens / completion_tokens
            self.assertEqual(beta["input_tokens"], 200)
            self.assertEqual(beta["output_tokens"], 80)
            # алиас estimated_cost_usd и строковый api_calls
            self.assertEqual(beta["api_calls"], 2)
            self.assertEqual(beta["estimated_cost_usd"], 0.02)
            # битый файл — строка с нулями
            self.assertEqual(gamma["api_calls"], 0)
            self.assertEqual(gamma["input_tokens"], 0)
            self.assertEqual(gamma["estimated_cost_usd"], 0.0)

            totals = summary["totals"]
            self.assertEqual(totals["api_calls"], 5)
            self.assertEqual(totals["input_tokens"], 300)
            self.assertEqual(totals["output_tokens"], 130)
            self.assertAlmostEqual(totals["estimated_cost_usd"], 0.03, places=9)
            # meta.json в этом каталоге нет
            self.assertEqual(summary["meta"], {})

    def test_usage_json_copy_not_counted_twice(self) -> None:
        """usage.json — байтовая копия последнего usage-<route>.json: суммы не удваиваются."""
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            payload = {
                "route": "kimi",
                "api_calls": 4,
                "input_tokens": 10,
                "output_tokens": 5,
                "estimated_cost": 0.02,
            }
            write_json(artifact / "usage-kimi.json", payload)
            write_json(artifact / "usage.json", payload)  # копия, которую делает run_chain

            summary = cost_report.summarize(artifact)
            self.assertEqual([row["file"] for row in summary["rows"]], ["usage-kimi.json"])
            self.assertEqual(summary["totals"]["api_calls"], 4)

    def test_usage_json_unique_content_is_kept(self) -> None:
        """Уникальный usage.json (старый harness без usage-<route>.json) не теряется."""
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "usage.json", {
                "route": "main",
                "api_calls": 1,
                "prompt_tokens": 7,
                "completion_tokens": 3,
                "estimated_cost_usd": 0.001,
            })

            summary = cost_report.summarize(artifact)
            self.assertEqual([row["file"] for row in summary["rows"]], ["usage.json"])
            self.assertEqual(summary["totals"]["api_calls"], 1)

    def test_meta_from_meta_json(self) -> None:
        """status/route/model/attempts_count подтягиваются из meta.json."""
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "meta.json", {
                "status": "success",
                "route": "alpha",
                "model": "z-ai/glm-5.3-flash",
                "attempts": [{"route": "alpha"}, {"route": "beta"}, {"route": "alpha"}],
                "issue": 10,
            })

            meta = cost_report.summarize(artifact)["meta"]
            self.assertEqual(meta, {
                "status": "success",
                "route": "alpha",
                "model": "z-ai/glm-5.3-flash",
                "attempts_count": 3,
            })

    def test_meta_broken_or_without_attempts(self) -> None:
        """Битый meta.json → {}; attempts не-список → attempts_count = 0."""
        with tempfile.TemporaryDirectory() as tmp:
            broken = Path(tmp) / "broken"
            broken.mkdir()
            (broken / "meta.json").write_text("{ не json", encoding="utf-8")
            self.assertEqual(cost_report.summarize(broken)["meta"], {})

            weird = Path(tmp) / "weird"
            weird.mkdir()
            write_json(weird / "meta.json", {"status": "failed", "attempts": "oops"})
            self.assertEqual(cost_report.summarize(weird)["meta"], {
                "status": "failed",
                "route": "",
                "model": "",
                "attempts_count": 0,
            })

    def test_empty_directory_zeros_and_valid_markdown(self) -> None:
        """Пустой каталог → totals нули и валидный markdown; то же для отсутствующего."""
        with tempfile.TemporaryDirectory() as tmp:
            empty = Path(tmp) / "empty"
            empty.mkdir()
            summary = cost_report.summarize(empty)
            self.assertEqual(summary["rows"], [])
            self.assertEqual(summary["totals"], {
                "api_calls": 0,
                "input_tokens": 0,
                "output_tokens": 0,
                "estimated_cost_usd": 0.0,
                "tokens_missing": False,
                "cost_missing": False,
            })
            self.assertEqual(summary["meta"], {})

            md = cost_report.render_markdown(summary)
            self.assertTrue(md.startswith("## Стоимость прогона\n"))
            self.assertIn("| **Итого** | **0** | **0** | **0** | **0** |", md)
            for line in md.splitlines():
                self.assertTrue(line == "" or line.startswith("## ") or line.startswith("|"))

            # несуществующий каталог ведёт себя так же
            missing = cost_report.summarize(Path(tmp) / "missing")
            self.assertEqual(missing["rows"], [])
            self.assertEqual(missing["totals"]["api_calls"], 0)

    def test_load_usage_garbage_and_coercion(self) -> None:
        """Мусор/отсутствующий файл → {}; числа приводятся с дефолтом 0."""
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            self.assertEqual(cost_report.load_usage(base / "missing.json"), {})

            for name, content in (
                ("usage-x.json", "вообще не json"),
                ("usage-null.json", "null"),
                ("usage-list.json", "[1, 2]"),
            ):
                (base / name).write_text(content, encoding="utf-8")
                self.assertEqual(cost_report.load_usage(base / name), {})

            weird = base / "usage-coerce.json"
            write_json(weird, {
                "route": "explicit",
                "api_calls": None,
                "input_tokens": "12",
                "output_tokens": [],
                "estimated_cost": "0.5",
                "failure": 42,
            })
            row = cost_report.load_usage(weird)
            # поле в данных важнее имени файла
            self.assertEqual(row["route"], "explicit")
            self.assertEqual(row["api_calls"], 0)
            self.assertEqual(row["input_tokens"], 12)
            self.assertEqual(row["output_tokens"], 0)
            self.assertEqual(row["estimated_cost_usd"], 0.5)
            self.assertEqual(row["failure"], "42")


class RenderTest(unittest.TestCase):
    """render_markdown(): totals, отсутствие секретов, ссылка на прогон."""

    def test_totals_and_no_secrets(self) -> None:
        """В markdown есть totals и нет слова «secret»/ключей/текста failure."""
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "usage-alpha.json", {
                "route": "alpha",
                "model": "moonshotai/kimi-k3.1-pro",
                "api_calls": 3,
                "input_tokens": 100,
                "output_tokens": 50,
                "estimated_cost": 0.01,
                "failure": "HTTP 401, key=secret-key-12345, password=hunter2",
            })
            write_json(artifact / "usage-beta.json", {
                "api_calls": 2,
                "prompt_tokens": 200,
                "completion_tokens": 80,
                "estimated_cost_usd": 0.02,
            })

            md = cost_report.render_markdown(cost_report.summarize(artifact))

            self.assertIn("## Стоимость прогона", md)
            self.assertIn("| маршрут | calls | in tokens | out tokens | cost $ |", md)
            self.assertIn("| alpha | 3 | 100 | 50 | 0.01 |", md)
            self.assertIn("| beta | 2 | 200 | 80 | 0.02 |", md)
            self.assertIn("| **Итого** | **5** | **300** | **130** | **0.03** |", md)
            lower = md.lower()
            self.assertNotIn("secret", lower)
            self.assertNotIn("hunter2", lower)
            self.assertNotIn("key=", lower)
            self.assertNotIn("http 401", lower)
            # текст failure вообще не публикуется
            self.assertNotIn("failure", lower)

    def test_unknown_cost_status_is_not_reported_as_zero(self) -> None:
        """Живой факт: у провайдера нет прайса -> cost_status=unknown.

        Правдоподобный ноль стоимости хуже честного «неизвестно»: иначе
        отчёт выглядит как «прогон стоил 0 $».
        """
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "usage-alpha.json", {
                "route": "alpha",
                "model": "moonshotai/kimi-k3.1-pro",
                "api_calls": 21,
                "input_tokens": 488430,
                "output_tokens": 8706,
                "estimated_cost_usd": 0.0,
                "cost_status": "unknown",
            })

            md = cost_report.render_markdown(cost_report.summarize(artifact))

            self.assertIn("| alpha | 21 | 488430 | 8706 | неизвестно |", md)
            self.assertIn("**неизвестно**", md)
            self.assertNotIn("| 0 |", md)

    def test_known_cost_is_rendered_normally(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "usage-alpha.json", {
                "route": "alpha",
                "api_calls": 3,
                "input_tokens": 100,
                "output_tokens": 50,
                "estimated_cost_usd": 0.25,
                "cost_status": "known",
            })
            md = cost_report.render_markdown(cost_report.summarize(artifact))
            self.assertIn("| alpha | 3 | 100 | 50 | 0.25 |", md)
            self.assertNotIn("неизвестно", md)

    def test_work_run_url(self) -> None:
        """При work_run_url появляется ссылка «Прогон: {url}», без него — нет."""
        summary = {
            "rows": [],
            "totals": {"api_calls": 0, "input_tokens": 0, "output_tokens": 0, "estimated_cost_usd": 0.0},
            "meta": {},
        }
        url = "https://github.com/o/harness-work/actions/runs/42"
        md = cost_report.render_markdown(summary, work_run_url=url)
        self.assertIn(f"Прогон: {url}", md)
        self.assertNotIn("Прогон:", cost_report.render_markdown(summary))


class CliTest(unittest.TestCase):
    """CLI: markdown в stdout и в файл по --out."""

    def test_stdout_and_out_file(self) -> None:
        """Скрипт печатает markdown в stdout, пишет файл и поддерживает --work-run-url."""
        with tempfile.TemporaryDirectory() as tmp:
            artifact = Path(tmp) / "artifact"
            artifact.mkdir()
            write_json(artifact / "usage-alpha.json", {
                "route": "alpha",
                "api_calls": 3,
                "input_tokens": 100,
                "output_tokens": 50,
                "estimated_cost": 0.01,
            })
            out_file = Path(tmp) / "report" / "cost.md"  # родителя нет — CLI создаст
            proc = subprocess.run(
                [
                    sys.executable, str(SCRIPTS / "cost_report.py"),
                    "--artifact-dir", str(artifact),
                    "--work-run-url", "https://example.test/runs/1",
                    "--out", str(out_file),
                ],
                capture_output=True,
                text=True,
                check=True,
            )

            self.assertIn("## Стоимость прогона", proc.stdout)
            self.assertIn("| alpha | 3 | 100 | 50 | 0.01 |", proc.stdout)
            self.assertIn("| **Итого** | **3** | **100** | **50** | **0.01** |", proc.stdout)
            self.assertIn("Прогон: https://example.test/runs/1", proc.stdout)
            # файл — тот же markdown, что и в stdout
            self.assertEqual(out_file.read_text(encoding="utf-8"), proc.stdout)


    def test_missing_usage_is_not_rendered_as_zero(self) -> None:
        """Провайдер не вернул usage → «н/д» и сноска, а не 0 (живой случай #25).

        В прогоне fain#25 Kimi сделал 9 calls, GLM — 1, но оба usage-файла
        пришли с null-токенами (transcript failed / обрыв). Отчёт печатал 0,
        и выглядело, будто токены посчитались только у Nemotron.
        """
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_json(d / "usage-kimi.json", {"api_calls": 9, "model": "kimi"})
            write_json(d / "usage-nemotron.json", {
                "api_calls": 29, "input_tokens": 100, "output_tokens": 5,
                "estimated_cost_usd": 0.0, "cost_status": "unknown",
            })
            md = cost_report.render_markdown(cost_report.summarize(d))
            self.assertIn("| kimi | 9 | н/д | н/д |", md)
            self.assertIn("| nemotron | 29 | 100 | 5 |", md)
            self.assertIn("| **Итого** | **38** | **100*** | **5*** |", md)
            self.assertIn("не вернула usage", md)
            # стоимость без поля — «н/д», а не 0
            self.assertIn("| kimi | 9 | н/д | н/д | н/д |", md)

    def test_complete_usage_has_no_missing_footnote(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            write_json(d / "usage-a.json", {
                "api_calls": 2, "input_tokens": 10, "output_tokens": 3,
                "estimated_cost_usd": 0.5,
            })
            md = cost_report.render_markdown(cost_report.summarize(d))
            self.assertNotIn("н/д", md)
            self.assertNotIn("не вернула usage", md)
            self.assertIn("| **Итого** | **2** | **10** | **3** |", md)

if __name__ == "__main__":
    unittest.main()
