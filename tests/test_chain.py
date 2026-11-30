from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPTS = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPTS))

import run_chain  # noqa: E402


def git(repo: Path, *args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["git", "-C", str(repo), *args],
        text=True,
        capture_output=True,
        check=True,
    )


class ChainTest(unittest.TestCase):
    def test_repository_chain_is_valid(self) -> None:
        chain = json.loads((SCRIPTS / "model_chain.json").read_text(encoding="utf-8"))
        run_chain.validate_chain(chain)
        self.assertEqual(len(chain), 3)
        nvidia_routes = [r for r in chain if r["provider"] == "nvidia"]
        self.assertEqual(len(nvidia_routes), 3)
        self.assertEqual({r["key_env"] for r in chain}, {"NVIDIA_API_KEY"})
        # Check order: GLM -> Ultra -> SuperVL
        self.assertEqual(chain[0]["name"], "glm-5.3-flash-nvidia")
        self.assertEqual(chain[1]["name"], "nemotron-ultra-nvidia")
        self.assertEqual(chain[2]["name"], "nemotron-super-vl-nvidia")

    def test_nvidia_allowed_models(self) -> None:
        allowed = run_chain.ALLOWED_NVIDIA_MODELS
        self.assertIn(run_chain.NVIDIA_GLM53_FLASH, allowed)
        self.assertIn(run_chain.NVIDIA_ULTRA, allowed)
        self.assertIn(run_chain.NVIDIA_SUPER_VL, allowed)
        self.assertEqual(len(allowed), 3)

    def test_nvidia_disallowed_model_rejected(self) -> None:
        chain = [
            {
                "name": "bad",
                "provider": "nvidia",
                "model": "nvidia/nemotron-3-ultra-550b-a55b:free",  # Kilo free model - not allowed
                "key_env": "NVIDIA_API_KEY",
            }
        ]
        with self.assertRaises(run_chain.ChainError):
            run_chain.validate_chain(chain)

    def test_route_environment_nvidia(self) -> None:
        route = {
            "name": "nvidia",
            "provider": "nvidia",
            "model": run_chain.NVIDIA_GLM53_FLASH,
            "key_env": "NVIDIA_API_KEY",
        }
        with mock.patch.dict(os.environ, {"NVIDIA_API_KEY": "secret"}, clear=True):
            values = run_chain.route_environment(route)
        self.assertEqual(values["NVIDIA_API_KEY"], "secret")
        self.assertNotIn("CUSTOM_BASE_URL", values)

    def test_per_route_timeout_override(self) -> None:
        route = {"timeout_seconds": 3600}
        self.assertEqual(int(route.get("timeout_seconds") or 600), 3600)
        self.assertEqual(int({}.get("timeout_seconds") or 600), 600)

    def test_make_patch(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        base = Path(tmp.name) / "base"
        workspace = Path(tmp.name) / "workspace"
        base.mkdir()
        git(base, "init", "-q")
        git(base, "config", "user.name", "test")
        git(base, "config", "user.email", "test@local")
        (base / "README.md").write_text("base\n", encoding="utf-8")
        git(base, "add", "-A")
        git(base, "commit", "-qm", "base")

        run_chain.reset_workspace(base, workspace)
        self.assertFalse((workspace / ".git").exists())
        (workspace / "README.md").write_text("changed\n", encoding="utf-8")
        (workspace / "NEW.md").write_text("new\n", encoding="utf-8")
        # Сгенерированные каталоги не должны попадать в патч.
        (workspace / "node_modules" / "left-pad").mkdir(parents=True)
        (workspace / "node_modules" / "left-pad" / "index.js").write_text("x\n", encoding="utf-8")
        (workspace / "dist").mkdir()
        (workspace / "dist" / "bundle.js").write_text("y\n", encoding="utf-8")
        patch = Path(tmp.name) / "patch.diff"
        path, files = run_chain.make_patch(base, workspace, patch)
        self.assertTrue(path.stat().st_size > 0)
        self.assertIn("README.md", files)
        self.assertIn("NEW.md", files)
        self.assertNotIn("node_modules", " ".join(files))
        self.assertNotIn("dist", " ".join(files))
        self.assertIn("README.md", patch.read_text(encoding="utf-8"))
        tmp.cleanup()

    def test_docker_command_uses_hermes_uid(self) -> None:
        route = {
            "name": "nvidia",
            "provider": "nvidia",
            "model": run_chain.NVIDIA_GLM53_FLASH,
            "key_env": "NVIDIA_API_KEY",
        }
        cmd = run_chain.docker_command(
            route,
            prompt="hi",
            workspace=Path("/tmp/ws"),
            out_dir=Path("/tmp/out"),
            env_file=Path("/tmp/env"),
            image="image@sha256:abc",
            container_name="harness-test",
        )
        joined = " ".join(cmd)
        self.assertNotIn("--user", joined)
        self.assertIn("HERMES_UID", joined)
        self.assertIn("--safe-mode", joined)
        self.assertIn("--toolsets file,terminal", joined)
        self.assertIn("image@sha256:abc", joined)
        # egress allowlist: entrypoint + NET_ADMIN
        self.assertIn("--entrypoint", joined)
        self.assertIn("--cap-add=NET_ADMIN", joined)

    def test_docker_command_allows_writes_to_workspace(self) -> None:
        route = {
            "name": "nvidia",
            "provider": "nvidia",
            "model": run_chain.NVIDIA_GLM53_FLASH,
            "key_env": "NVIDIA_API_KEY",
        }
        cmd = run_chain.docker_command(
            route,
            prompt="hi",
            workspace=Path("/tmp/ws"),
            out_dir=Path("/tmp/out"),
            env_file=Path("/tmp/env"),
            image="image@sha256:abc",
            container_name="harness-test",
        )
        joined = " ".join(cmd)
        self.assertIn("HERMES_WRITE_SAFE_ROOT=/workspace", joined)
        self.assertIn("/opt/data", joined)

    def test_verify_uses_patch_not_ignored_workspace_files(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        base = Path(tmp.name) / "base"
        workspace = Path(tmp.name) / "workspace"
        base.mkdir()
        git(base, "init", "-q")
        git(base, "config", "user.name", "test")
        git(base, "config", "user.email", "test@local")
        (base / "README.md").write_text("base\n", encoding="utf-8")
        (base / ".gitignore").write_text("ignored.json\n", encoding="utf-8")
        git(base, "add", "-A")
        git(base, "commit", "-qm", "base")

        run_chain.reset_workspace(base, workspace)
        (workspace / "README.md").write_text("# Sandbox\n", encoding="utf-8")
        (workspace / "ignored.json").write_text("{}\n", encoding="utf-8")
        patch = Path(tmp.name) / "patch.diff"
        _, files = run_chain.make_patch(base, workspace, patch)
        self.assertNotIn("ignored.json", files)

        checks = [{"name": "ignored-not-in-patch", "run": "test ! -f ignored.json"}]
        results = run_chain.verify_patch(base, workspace, checks, patch=patch)
        self.assertTrue(results[0]["ok"])
        tmp.cleanup()

    def test_verify_patch_checks_workspace_files(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        base = Path(tmp.name) / "base"
        workspace = Path(tmp.name) / "workspace"
        base.mkdir()
        git(base, "init", "-q")
        git(base, "config", "user.name", "test")
        git(base, "config", "user.email", "test@local")
        (base / "no.md").write_text("ddd\n", encoding="utf-8")
        git(base, "add", "-A")
        git(base, "commit", "-qm", "base")

        run_chain.reset_workspace(base, workspace)
        checks = [{"name": "readme-exists", "run": "test -s README.md", "timeout_seconds": 60}]

        results = run_chain.verify_patch(base, workspace, checks)
        self.assertFalse(results[0]["ok"])

        (workspace / "README.md").write_text("# Sandbox\n", encoding="utf-8")
        results = run_chain.verify_patch(base, workspace, checks)
        self.assertTrue(results[0]["ok"])
        self.assertFalse((base / "README.md").exists())
        tmp.cleanup()


if __name__ == "__main__":
    unittest.main()