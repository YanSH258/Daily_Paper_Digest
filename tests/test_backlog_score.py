"""Backlog score-only runner: selection, persistence, failure retry."""
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from core.db import Database
from utils import backlog


class FakeAnalyzer:
    def __init__(self, config):
        self.usage = {"calls": 0}

    def set_feedback_examples(self, liked, disliked):
        pass

    def filter_relevance(self, article):
        if "FAIL" in article["title"]:
            raise RuntimeError("boom")
        self.usage["calls"] += 1
        return {"score": 7, "reason": "与方向匹配", "model": "fake",
                "basis": "abstract", "prompt_version": "test"}


class DummyLock:
    def __init__(self, config):
        pass

    def acquire(self):
        pass

    def release(self):
        pass


class BacklogScoreTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        self.cfg = {
            "database": {"path": str(self.path)},
            "processing": {"max_score_articles_per_run": 10},
            "llm": {"provider": "fake", "fake": {"api_key": "k", "base_url": "http://x", "model": "m"}},
            "research_topics": ["MLIP"],
            "relevance_threshold": 6,
            "performance": {"llm_concurrency": 2},
        }
        db = Database(str(self.path), self.cfg)
        with db.get_connection() as conn:
            conn.executemany(
                "INSERT INTO articles(title, journal, abstract, processing_status, score_status, processed, created_at) "
                "VALUES(?,?,?,?,?,?,?)",
                [
                    ("Good one", "J", "abstract one", "eligible", "", 0, "2026-11-08 10:00:00"),
                    ("Good two", "J", "abstract two", "eligible", "", 0, "2026-11-08 10:00:01"),
                    ("FAIL one", "J", "abstract fail", "eligible", "", 0, "2026-11-08 10:00:02"),
                ],
            )
            conn.commit()
        db.close()

    def test_preview_and_score_batch(self):
        preview = backlog.preview_score_backlog(str(self.path), limit=10)
        self.assertEqual(preview["eligible_unscored"], 3)

        with patch("main.RunLock", DummyLock), patch("core.analyzer.LLMAnalyzer", FakeAnalyzer):
            stats = backlog.score_backlog(str(self.path), self.cfg, limit=10, run_date="2026-11-09")
        self.assertEqual(stats["selected"], 3)
        self.assertEqual(stats["ok"], 2)
        self.assertEqual(stats["failed"], 1)
        with sqlite3.connect(self.path) as conn:
            rows = {r[0]: r for r in conn.execute(
                "SELECT title, score_status, processed, score_basis FROM articles")}
        self.assertEqual(rows["Good one"][1], "ok")
        self.assertEqual(rows["Good one"][2], 1)
        self.assertEqual(rows["Good one"][3], "abstract")
        self.assertEqual(rows["FAIL one"][1], "failed")
        self.assertEqual(rows["FAIL one"][2], 0)
        self.assertEqual(backlog.preview_score_backlog(str(self.path), limit=10)["eligible_unscored"], 1)


if __name__ == "__main__":
    unittest.main()
