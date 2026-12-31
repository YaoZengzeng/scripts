import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "skills/review-pr"))
sys.path.insert(0, str(ROOT / "evaluation"))

import review
from replay import score


class ReviewTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.out = Path(tmp.name)
        self.pr = {"number": 42, "state": "open", "changed_files": 1, "head": "abc"}
        review.save(self.out / "pr.json", dict(self.pr, merge_base="base"))
        self.file = {
            "filename": "a.go",
            "patch": "@@ -1 +1,2 @@\n one\n+two\n@@ -7,2 +8 @@\n-old\n-old2\n+new",
        }
        review.save(self.out / "file-1.json", self.file)
        review.save(self.out / "discussion.json", [])
        self.note = {"path": "a.go", "line": 8, "body": "Example regression"}

    def test_context_lines_and_duplicate_findings_rejected(self):
        for notes in ([dict(self.note, line=1)], [self.note, self.note]):
            with self.assertRaises(SystemExit):
                review.validate(notes, [self.file], [])
        with self.assertRaises(SystemExit):
            review.validate([self.note], [self.file], [{"body": "example  regression"}])

    @patch("review.api")
    def test_empty_and_preview_never_call_github(self, api):
        review.save(self.out / "findings.json", [])
        review.check(self.out, True)
        (self.out / "findings.json").unlink()
        review.save(self.out / "findings.json", [self.note])
        with patch("builtins.print"):
            review.check(self.out, False)
        api.assert_not_called()

    @patch("review.api")
    @patch("review.discussion", return_value=[])
    @patch("review.snapshot")
    def test_stale_reviews_blocked_and_current_post_is_inline_only(
        self, snapshot, discussion, api
    ):
        review.save(self.out / "findings.json", [self.note])
        snapshot.return_value = dict(self.pr, head="other")
        with self.assertRaises(SystemExit):
            review.check(self.out, True)
        snapshot.return_value = self.pr
        discussion.return_value = [{"body": "new comment"}]
        with self.assertRaises(SystemExit):
            review.check(self.out, True)
        api.assert_not_called()
        discussion.return_value = []
        with patch("builtins.print"):
            review.check(self.out, True)
        api.assert_called_once_with(
            "pulls/42/reviews",
            payload={
                "event": "COMMENT",
                "commit_id": "abc",
                "comments": [dict(self.note, side="RIGHT")],
            },
        )

    def test_replay_counts_misses_and_false_alarms(self):
        answers = {i: {"regression": i < 2} for i in range(3)}
        result = score(answers, {0: True, 1: False, 2: True})
        self.assertEqual((result["precision"], result["recall"]), (0.5, 0.5))
