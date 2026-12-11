"""Регрессия: зависимости work объявлены явно, а CI их ставит.

Живая дыра (P0-пакет CI-оптимизаций): в `work` НЕ БЫЛО `requirements.txt`,
а шесть тестовых файлов импортируют `yaml`. Тесты держались на PyYAML,
предустановленном в образе GitHub-runner'а — скрытая зависимость: смена
образа runner'а (или локальный venv без PyYAML) тихо ломает сборку.

Инварианты:
  * `requirements.txt` существует и объявляет `yaml` (PyYAML) с верхней
    границей `<7` — как в `core`/`verify`/`fah-manage-settings`;
  * `ci.yml` ставит зависимости ДО прогона тестов;
  * все сторонние импорты тестов (`tests/*.py`) покрыты requirements.txt.
"""
from __future__ import annotations

import ast
import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
REQUIREMENTS = ROOT / "requirements.txt"
CI_YML = ROOT / ".github" / "workflows" / "ci.yml"
TESTS_DIR = ROOT / "tests"

# Сторонние модули, которые допустимы в тестах, и пакет, который их даёт.
# Ключ — имя модуля, значение — имя дистрибутива в requirements.txt.
THIRD_PARTY = {
    "yaml": "pyyaml",
    "jwt": "pyjwt",
    "dotenv": "python-dotenv",
    "bs4": "beautifulsoup4",
}


def _requirement_names() -> set[str]:
    names: set[str] = set()
    for line in REQUIREMENTS.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        if not line:
            continue
        match = re.match(r"^([A-Za-z0-9_.\-]+)", line)
        if match:
            names.add(match.group(1).lower().replace("_", "-"))
    return names


def _test_imports() -> set[str]:
    modules: set[str] = set()
    for path in sorted(TESTS_DIR.glob("test_*.py")):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    modules.add(alias.name.split(".")[0])
            elif isinstance(node, ast.ImportFrom):
                if node.level:  # относительный импорт — локальный
                    continue
                if node.module:
                    modules.add(node.module.split(".")[0])
    return modules


def _is_local(module: str) -> bool:
    """Модуль из самого репо (scripts/*.py или пакет scripts/), а не сторонний."""
    return (
        (ROOT / "scripts" / f"{module}.py").is_file()
        or (ROOT / "scripts" / module).is_dir()
        or (ROOT / f"{module}.py").is_file()
        or (ROOT / module).is_dir()
    )


class WorkRequirementsTest(unittest.TestCase):
    def test_requirements_file_exists(self) -> None:
        self.assertTrue(
            REQUIREMENTS.is_file(),
            "work/requirements.txt отсутствует — зависимости тестов не объявлены",
        )

    def test_pyyaml_pinned_with_upper_bound(self) -> None:
        text = REQUIREMENTS.read_text(encoding="utf-8").lower()
        self.assertIn("pyyaml", text, "requirements.txt: нет PyYAML")
        match = re.search(r"pyyaml\s*(>=|==)\s*([0-9][^,\s]*)\s*(?:,\s*<\s*([0-9]+))?", text)
        self.assertIsNotNone(match, "requirements.txt: нечитаемый пин PyYAML")
        assert match is not None
        upper = match.group(3)
        self.assertIsNotNone(
            upper,
            "requirements.txt: у PyYAML нет верхней границы (<7) — рассинхрон с core/verify",
        )

    def test_ci_installs_dependencies_before_tests(self) -> None:
        text = CI_YML.read_text(encoding="utf-8")
        install = text.find("pip install -r requirements.txt")
        # Прогон тестов в work идёт через tests/test_runner.sh (он зовёт
        # `python3 -m unittest discover -s tests -v`).
        tests = min(
            (pos for pos in (text.find("unittest"), text.find("test_runner.sh")) if pos != -1),
            default=-1,
        )
        self.assertNotEqual(
            install,
            -1,
            "ci.yml: нет `pip install -r requirements.txt` — yaml берётся из образа runner'а",
        )
        self.assertNotEqual(tests, -1, "ci.yml: нет прогона тестов")
        self.assertLess(install, tests, "ci.yml: зависимости ставятся ПОСЛЕ прогона тестов")

    def test_third_party_test_imports_are_declared(self) -> None:
        import sys

        declared = _requirement_names()
        stdlib = getattr(sys, "stdlib_module_names", set())
        missing: list[str] = []
        for module in sorted(_test_imports()):
            if module in stdlib or _is_local(module):
                continue
            package = THIRD_PARTY.get(module)
            if package is None:
                missing.append(
                    f"{module} (неизвестный сторонний модуль — добавь его в requirements.txt "
                    "и в THIRD_PARTY)"
                )
                continue
            if package not in declared:
                missing.append(f"{module} -> {package}")
        self.assertEqual(
            missing,
            [],
            "сторонние импорты тестов не объявлены в requirements.txt: " + "; ".join(missing),
        )


if __name__ == "__main__":
    unittest.main()
