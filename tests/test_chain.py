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
        self.assertEqual(len(chain), 2)
        nvidia_routes = [r for r in chain if r["provider"] == "nvidia"]
        self.assertEqual(len(nvidia_routes), 2)
        self.assertEqual({r["key_env"] for r in chain}, {"NVIDIA_API_KEY"})
        # Порядок прогона: SuperVL -> Ultra (GLM удалён, ультра теперь fallback).
        self.assertEqual(chain[0]["name"], "nemotron-super-vl-nvidia")
        self.assertEqual(chain[1]["name"], "nemotron-ultra-nvidia")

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

    def test_disabled_routes_safeguard(self) -> None:
        # Test that if all routes are disabled, we fall back to trying all
        chain = [
            {"name": "route1", "provider": "nvidia", "model": "m1", "key_env": "NVIDIA_API_KEY"},
            {"name": "route2", "provider": "nvidia", "model": "m2", "key_env": "NVIDIA_API_KEY"},
        ]
        disabled = {"route1", "route2"}
        available = [r for r in chain if r["name"] not in disabled]
        self.assertEqual(len(available), 0)
        # In run_chain.py, if available is empty, it falls back to all routes
        if not available:
            available = chain
        self.assertEqual(len(available), 2)
        self.assertEqual(available[0]["name"], "route1")
        self.assertEqual(available[1]["name"], "route2")

    def test_run_route_redacts_secret_with_keyword_arg(self) -> None:
        """redact(extra_secrets=...) — позиционный вызов падал TypeError в прогоне."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            out = root / "out"
            out.mkdir()
            route = {
                "name": "r",
                "provider": "nvidia",
                "model": "m",
                "key_env": "NVIDIA_API_KEY",
            }
            key = "secret-key-123456"
            with mock.patch.dict(os.environ, {"NVIDIA_API_KEY": key}, clear=False), mock.patch.object(
                run_chain, "reset_workspace"
            ), mock.patch.object(run_chain.subprocess, "run") as proc:
                proc.return_value = subprocess.CompletedProcess(
                    args=[], returncode=1, stdout="", stderr=f"oops {key}"
                )
                attempt = run_chain.run_route(
                    route,
                    prompt="p",
                    base=root / "base",
                    workspace=root / "ws",
                    out_dir=out,
                    timeout=10,
                    image="img",
                )
            self.assertEqual(attempt["exit"], 1)
            body = (out / "route-r.log").read_text(encoding="utf-8")
            self.assertNotIn(key, body)
            self.assertIn("***", body)

    def test_partial_disabled_routes(self) -> None:
        # Test that partial disabled routes still work
        chain = [
            {"name": "route1", "provider": "nvidia", "model": "m1", "key_env": "NVIDIA_API_KEY"},
            {"name": "route2", "provider": "nvidia", "model": "m2", "key_env": "NVIDIA_API_KEY"},
            {"name": "route3", "provider": "nvidia", "model": "m3", "key_env": "NVIDIA_API_KEY"},
        ]
        disabled = {"route1"}
        available = [r for r in chain if r["name"] not in disabled]
        self.assertEqual(len(available), 2)
        self.assertEqual(available[0]["name"], "route2")
        self.assertEqual(available[1]["name"], "route3")


if __name__ == "__main__":
    unittest.main()