"""Строгий YAML-контроль workflow work — как в core (core@b0a349b).

Живой класс бага: PyYAML молча оставляет последний дубликат ключа, а GitHub
отвергает файл (startup_failure на каждом push). Живой факт 2026-12-07:
дублирующийся `env:` в шаге cost-report.yml — поймано независимым ревью
(Kimi, HIGH-gap к core@b0a349b).
"""
from __future__ import annotations

import unittest
from pathlib import Path

import yaml

WF_DIR = Path(__file__).resolve().parents[1] / ".github" / "workflows"


class _StrictLoader(yaml.SafeLoader):
    pass


def _construct_mapping(loader: yaml.SafeLoader, node: yaml.Node, deep: bool = False):
    seen: set[str] = set()
    for key_node, _ in node.value:
        key = getattr(key_node, "value", key_node)
        if key in seen:
            raise yaml.YAMLError(f"duplicate mapping key {key!r}")
        seen.add(key)
    return yaml.SafeLoader.construct_mapping(loader, node, deep)


_StrictLoader.add_constructor(
    yaml.resolver.BaseResolver.DEFAULT_MAPPING_TAG, _construct_mapping
)


class StrictWorkflowYamlTest(unittest.TestCase):
    def test_no_duplicate_keys_in_any_workflow(self) -> None:
        problems = []
        for wf in sorted(WF_DIR.glob("*.yml")):
            try:
                yaml.load(wf.read_text(encoding="utf-8"), Loader=_StrictLoader)
            except yaml.YAMLError as exc:
                problems.append(f"{wf.name}: {exc}")
        self.assertEqual(
            problems, [], "дубликаты ключей GitHub отвергает целиком: " + "; ".join(problems)
        )

    def test_duplicate_key_is_detected_by_this_loader(self) -> None:
        with self.assertRaises(yaml.YAMLError):
            yaml.load("a:\n  env:\n    X: 1\n  env:\n    Y: 2\n", Loader=_StrictLoader)


if __name__ == "__main__":
    unittest.main()
