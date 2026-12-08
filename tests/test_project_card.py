"""P4.7: карточка проекта — одно актуальное сообщение (update-in-place)."""
from __future__ import annotations

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from scripts import test_user  # noqa: E402


class FakeCore:
    def __init__(self, comments: list[dict]) -> None:
        self.comments = comments
        self.posts: list[tuple[str, int, str]] = []
        self.patches: list[tuple[str, str]] = []

    def get_comments(self, repo: str, number: int) -> list[dict]:
        return list(self.comments)

    def comment(self, repo: str, number: int, body: str) -> dict:
        self.posts.append((repo, number, body))
        return {"id": 1}

    def _request(self, method: str, path: str, data=None):
        self.patches.append((method, path))
        return {}


class ProjectCardTest(unittest.TestCase):
    def test_creates_single_card_with_chronicle_link(self) -> None:
        core = FakeCore(comments=[])
        test_user.upsert_project_card(
            core, "o/core", 25,
            {"verdict": "continue"},
            tasks=[{"number": 27, "title": "npm ci"}],
        )
        self.assertEqual(len(core.posts), 1)
        body = core.posts[0][2]
        self.assertIn(test_user.CARD_MARKER, body)
        self.assertIn("Хроника проекта", body)
        self.assertIn("#27 npm ci", body)
        self.assertEqual(core.patches, [])

    def test_updates_existing_card_no_new_comment(self) -> None:
        core = FakeCore(comments=[
            {"id": 42, "body": "<!-- test-user-card v1 -->\nстарая карточка"},
        ])
        test_user.upsert_project_card(
            core, "o/core", 25, {"verdict": "done"}, tasks=[],
        )
        self.assertEqual(core.posts, [])
        self.assertEqual(core.patches, [
            ("PATCH", "/repos/o/core/issues/comments/42")
        ])

    def test_done_shows_spec_oversight(self) -> None:
        core = FakeCore(comments=[])
        test_user.upsert_project_card(core, "o/core", 25, {"verdict": "done"}, tasks=[])
        self.assertIn("от SPEC.md", core.posts[0][2])


if __name__ == "__main__":
    unittest.main()
