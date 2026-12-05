"""P-H2.7a: App-токен агента ограничен target-репозиторием.

``core/dispatch`` берёт ``repo`` из target-манифеста и передаёт его в
``work/agent`` как ``target_repo``. Этот тест фиксирует контракт между YAML
манифеста и scope токена: wildcard/``all`` запрещён, а пустой target не может
превратить запрос в токен на всю установку.
"""
from __future__ import annotations

import unittest
from pathlib import Path

import yaml


ROOT = Path(__file__).resolve().parents[1]
WORKFLOW = ROOT / ".github" / "workflows" / "agent.yml"
CORE_TARGETS = ROOT.parent / "core" / "targets"
INLINE_TARGET_MANIFEST = """
alias: sandbox
repo: free-autonomy-harness/harness-sandbox
branch: main
"""
IMMUNE_REPOS = {
    "free-autonomy-harness/harness-verify",
    "free-autonomy-harness/manage-settings",
}


def target_manifests() -> list[dict[str, object]]:
    """Реальные core-манифесты, а в изолированном checkout work — fixture."""
    paths = sorted(CORE_TARGETS.glob("*.yml")) if CORE_TARGETS.is_dir() else []
    if paths:
        manifests: list[dict[str, object]] = []
        for path in paths:
            manifest = yaml.safe_load(path.read_text(encoding="utf-8"))
            if isinstance(manifest, dict):
                manifests.append(manifest)
        if manifests:
            return manifests

    fixture = yaml.safe_load(INLINE_TARGET_MANIFEST)
    if not isinstance(fixture, dict):
        raise AssertionError("inline target manifest must be a mapping")
    return [fixture]


class AgentTokenScopeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.doc = yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))
        # YAML 1.1 превращает ключ `on` в True; поддерживаем обе формы.
        cls.on = cls.doc.get("on", cls.doc.get(True, {}))
        cls.steps = cls.doc["jobs"]["agent"]["steps"]
        cls.target_token = next(
            step for step in cls.steps if step.get("id") == "target-token"
        )
        cls.resolve_step = next(
            step for step in cls.steps if step.get("id") == "repos"
        )

    def test_agent_token_scoped_to_target_repo(self) -> None:
        with_ = self.target_token["with"]
        repositories = str(with_.get("repositories") or "").strip()

        # Наличие явного scope обязательно: без `repositories` action выдаёт
        # токен на всю установку App.
        self.assertTrue(repositories, "target token must have a repository scope")
        self.assertNotEqual(repositories, "*")
        self.assertNotEqual(repositories.lower(), "all")
        self.assertEqual(
            repositories,
            "${{ steps.repos.outputs.target_name }}",
            "target token must use the repository resolved from target_repo",
        )

        # target_repo приходит из repo в target YAML-манифесте.
        self.assertEqual(
            self.resolve_step["env"]["TARGET_REPO"],
            "${{ inputs.target_repo }}",
        )
        self.assertIn(
            "target_name=${TARGET_REPO#*/}",
            self.resolve_step["run"],
            "scope must be the bare repository name from the manifest",
        )
        for manifest in target_manifests():
            repo = str(manifest.get("repo") or "").strip()
            with self.subTest(target=manifest.get("alias"), repo=repo):
                self.assertTrue(repo, "target manifest must define repo")
                self.assertIn("/", repo)
                self.assertNotIn(repo.lower(), IMMUNE_REPOS)
                self.assertTrue(repo.rsplit("/", 1)[-1])

    def test_all_agent_tokens_have_explicit_repository_scope(self) -> None:
        token_steps = [
            step
            for step in self.steps
            if str(step.get("uses", "")).startswith("actions/create-github-app-token")
        ]
        self.assertGreaterEqual(len(token_steps), 2)
        for step in token_steps:
            name = step.get("name") or step.get("id")
            repositories = str(step.get("with", {}).get("repositories") or "").strip()
            with self.subTest(step=name):
                self.assertTrue(
                    repositories,
                    "every App token must have an explicit repository scope",
                )
                self.assertNotEqual(repositories, "*")
                self.assertNotEqual(repositories.lower(), "all")

    def test_missing_manifest_repo_fails_closed(self) -> None:
        missing = yaml.safe_load("alias: sandbox\nbranch: main\n")
        self.assertIsInstance(missing, dict)
        self.assertFalse(str(missing.get("repo") or "").strip())

        # Manifest без repo не может быть dispatch'нут: input обязателен и не
        # имеет default, а scope не пустой и не превращается в all/*.
        target_input = self.on["workflow_dispatch"]["inputs"]["target_repo"]
        self.assertTrue(target_input["required"])
        self.assertNotIn("default", target_input)

        repositories = str(
            self.target_token["with"].get("repositories") or ""
        ).strip()
        self.assertTrue(repositories)
        self.assertNotEqual(repositories, "*")
        self.assertNotEqual(repositories.lower(), "all")


if __name__ == "__main__":
    unittest.main()
