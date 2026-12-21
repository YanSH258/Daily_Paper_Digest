"""RSS-based backlog date repair: preview, backup/apply, restore."""
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import feedparser

from utils import backlog

NS = ('xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
      'xmlns="http://purl.org/rss/1.0/" '
      'xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/"')


def feed(item_xml: str):
    return feedparser.parse(f'''<?xml version="1.0" encoding="utf-8"?>
    <rdf:RDF {NS}>
      <channel rdf:about="https://example.org/"><title>T</title><link>https://example.org/</link></channel>
      <item rdf:about="https://example.org/a"><title>Paper</title><link>https://example.org/a</link>{item_xml}</item>
    </rdf:RDF>'''.encode())


class FeedDateBacklogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.path = Path(self.tmp.name) / "t.db"
        with sqlite3.connect(self.path) as conn:
            conn.executescript("""
                CREATE TABLE journals(id INTEGER PRIMARY KEY, name TEXT, rss TEXT,
                    enabled INTEGER DEFAULT 1, source_type TEXT DEFAULT 'rss');
                CREATE TABLE articles(id INTEGER PRIMARY KEY, title TEXT, url TEXT, doi TEXT,
                    pub_date TEXT, processing_status TEXT DEFAULT 'needs_date',
                    processing_reason TEXT, admitted_at TEXT, queued_at TEXT, date_source TEXT,
                    score_status TEXT DEFAULT '', processed INTEGER DEFAULT 0);
            """)
            conn.executemany("INSERT INTO journals(id,name,rss) VALUES(?,?,?)", [
                (1, "APS", "https://example.org/aps.xml"),
                (2, "Elsevier", "https://example.org/els.xml"),
                (3, "Missing", "https://example.org/missing.xml"),
                (4, "Future", "https://example.org/future.xml"),
            ])
            conn.executemany("INSERT INTO articles(id,title,url,doi) VALUES(?,?,?,?)", [
                (1, "APS old", "https://example.org/a", None),
                (2, "Partial", "https://example.org/p", None),
                (3, "Future", "https://example.org/f", None),
                (4, "Unmatched", "https://example.org/u", None),
                (5, "Already scored", "https://example.org/a", None),
            ])
            conn.execute("UPDATE articles SET score_status='ok', processed=1 WHERE id=5")

    def fake_feed(self, url, timeout=20):
        mapping = {
            "https://example.org/aps.xml": feed(
                "<prism:publicationDate>2026-11-06T10:00:00+00:00</prism:publicationDate>"),
            "https://example.org/els.xml": feed(
                "<description>&lt;p&gt;Publication date: May 2027&lt;/p&gt;</description>"),
            "https://example.org/future.xml": feedparser.parse(
                f'''<?xml version="1.0" encoding="utf-8"?><rdf:RDF {NS}>
                <channel rdf:about="https://example.org/"><title>T</title><link>https://example.org/</link></channel>
                <item rdf:about="https://example.org/f"><title>Future</title><link>https://example.org/f</link>
                <description>&lt;p&gt;Publication date: 15 January 2027&lt;/p&gt;</description></item>
                </rdf:RDF>'''.encode()),
        }
        if url == "https://example.org/els.xml":
            # Reuse the same parser fixture, but point its item at the partial article.
            mapping[url] = feedparser.parse(
                f'''<?xml version="1.0" encoding="utf-8"?><rdf:RDF {NS}>
                <channel rdf:about="https://example.org/"><title>T</title><link>https://example.org/</link></channel>
                <item rdf:about="https://example.org/p"><title>Partial</title><link>https://example.org/p</link>
                <description>&lt;p&gt;Publication date: May 2027&lt;/p&gt;</description></item>
                </rdf:RDF>'''.encode())
        if url == "https://example.org/missing.xml":
            raise OSError("offline")
        return mapping[url]

    def test_preview_apply_and_restore(self):
        with patch("utils.backlog._fetch_feed", side_effect=self.fake_feed):
            preview = backlog.preview_feed_dates(str(self.path), "2026-11-09", days=3)
            self.assertEqual(preview["counts"].get("score_backlog"), 1)
            self.assertEqual(preview["counts"].get("needs_date"), 1)
            self.assertEqual(preview["counts"].get("invalid_date"), 1)
            self.assertEqual(preview["counts"].get("unmatched"), 1)
            self.assertEqual(len(preview["feed_errors"]), 1)

            result = backlog.apply_feed_dates(str(self.path), "2026-11-09", days=3)
        self.assertEqual(result["changed"], 2)
        self.assertTrue(Path(result["backup_path"]).exists())
        with sqlite3.connect(self.path) as conn:
            rows = {r[0]: r for r in conn.execute(
                "SELECT id, processing_status, pub_date, queued_at, score_status FROM articles")}
            self.assertEqual(rows[1][1], "eligible")
            self.assertEqual(rows[1][2], "2026-11-06")
            self.assertIsNotNone(rows[1][3])
            self.assertEqual(rows[2][1], "needs_date")
            self.assertEqual(rows[3][1], "invalid_date")
            self.assertEqual(rows[3][2], "2027-01-15")
            self.assertEqual(rows[4][1], "needs_date")
            self.assertEqual(rows[5][4], "ok")
            batch = conn.execute("SELECT batch_id, records_json FROM backlog_batches").fetchone()
        self.assertTrue(json.loads(batch[1]))
        restored = backlog.restore(str(self.path), batch[0])
        self.assertEqual(restored, 2)
        with sqlite3.connect(self.path) as conn:
            row = conn.execute("SELECT processing_status, pub_date FROM articles WHERE id=1").fetchone()
        self.assertEqual(row, ("needs_date", None))


if __name__ == "__main__":
    unittest.main()
