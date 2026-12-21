"""Publisher-specific RSS date fields (APS/Science/IOP/Nature/Elsevier)."""
import unittest

import feedparser

from fetchers.feed_dates import publication_date

NS = (
    'xmlns:rdf="http://www.w3.org/1999/02/22-rdf-syntax-ns#" '
    'xmlns="http://purl.org/rss/1.0/" '
    'xmlns:prism="http://prismstandard.org/namespaces/basic/2.0/" '
    'xmlns:dc="http://purl.org/dc/elements/1.1/"'
)


def rss10(item_xml: str):
    return f'''<?xml version="1.0" encoding="utf-8"?>
    <rdf:RDF {NS}>
      <channel rdf:about="https://example.org/feed"><title>T</title><link>https://example.org/</link></channel>
      <item rdf:about="https://example.org/a">
        <title>Paper</title><link>https://example.org/a</link>{item_xml}
      </item>
    </rdf:RDF>'''.encode()


def entry(item_xml: str):
    feed = feedparser.parse(rss10(item_xml))
    assert len(feed.entries) == 1, feed
    return feed.entries[0]


class PublisherDateTests(unittest.TestCase):
    def test_aps_prism_publication_date(self):
        raw, source = publication_date(entry("<prism:publicationDate>2026-11-06T10:00:00+00:00</prism:publicationDate>"))
        self.assertEqual(source, "rss_prism_publicationdate")
        self.assertTrue(raw.startswith("2026-11-06"))

    def test_science_prism_cover_date(self):
        raw, source = publication_date(entry("<prism:coverDate>2026-11-05T08:00:00Z</prism:coverDate>"))
        self.assertEqual(source, "rss_prism_coverdate")
        self.assertTrue(raw.startswith("2026-11-05"))

    def test_iop_cover_display_date(self):
        raw, source = publication_date(entry("<prism:coverDisplayDate>06/November/2026</prism:coverDisplayDate>"))
        self.assertEqual((raw, source), ("2026-11-06", "rss_prism_coverdisplaydate"))

    def test_nature_summary_online_date(self):
        raw, source = publication_date(entry(
            "<description>&lt;p&gt;Nature, Published online: 06 November 2026; doi:10.1/x&lt;/p&gt;</description>"))
        self.assertEqual((raw, source), ("2026-11-06", "rss_summary_online"))

    def test_elsevier_summary_available_online(self):
        raw, source = publication_date(entry(
            "<description>&lt;p&gt;Available online 7 November 2026&lt;/p&gt;</description>"))
        self.assertEqual((raw, source), ("2026-11-07", "rss_summary_online"))

    def test_elsevier_summary_issue_date(self):
        raw, source = publication_date(entry(
            "<description>&lt;p&gt;Publication date: 15 January 2027&lt;/p&gt;</description>"))
        self.assertEqual((raw, source), ("2027-01-15", "rss_summary_issue"))

    def test_elsevier_month_only_stays_partial(self):
        raw, source = publication_date(entry(
            "<description>&lt;p&gt;Publication date: May 2027&lt;/p&gt;</description>"))
        self.assertEqual((raw, source), ("2027-05", "rss_summary_issue_partial"))

    def test_updated_or_dc_date_alone_is_still_ignored(self):
        raw, source = publication_date(entry("<dc:date>2026-11-09</dc:date>"))
        self.assertEqual((raw, source), ("", "missing"))


if __name__ == "__main__":
    unittest.main()
