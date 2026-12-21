import tempfile
import unittest
from pathlib import Path

from utils.explore_ranks import annotate, ranks


class JournalRanks(unittest.TestCase):
    def test_alias_ambiguity_and_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "papers.db"
            self.assertEqual(ranks(path), {})
            path.with_name("cas2025.csv").write_text(
                "name,issn,if,quartile,cas,top\n"
                "A & B-C,1234-5678,8.6,Q1,2,1\n"
                "Same,0022-4321,,Q2,2,\nSame,0033-4433,3,Q3,3,\n",
                encoding="utf8",
            )
            index = ranks(path)
            p = {"journal": "A &amp; B: C"}
            annotate(p, index, {})
            self.assertEqual(p["journal"], "A & B: C")
            self.assertEqual(
                (p["cas_zone"], p["cas_top"], p["impact_factor"], p["jcr"]),
                (2, True, 8.6, "Q1"),
            )
            for journal in ("Same", "arXiv", "A and B"):
                p = {"journal": journal}
                annotate(p, index, {})
                self.assertNotIn("cas_zone", p)

    def test_scu_independent_and_ambiguous(self):
        import json
        from utils.explore_ranks import scu_ranks

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "papers.db"
            self.assertFalse(scu_ranks(path))
            rows = [
                dict(
                    name=name,
                    abbrs=["Same"],
                    issns=[issn],
                    scu=dict(grade=g, field="化学", page=9),
                )
                for name, issn, g in [
                    ("A & B", "1234-5678", "A-"),
                    ("Other", "1234-5679", "E"),
                ]
            ]
            path.with_name("scu-ranks.json").write_text(
                json.dumps(dict(records=rows, version="1.2.0")), encoding="utf8"
            )
            scu = scu_ranks(path)
            for name in ["A and B", "Alias", "Same"]:
                paper = {"journal": name}
                annotate(
                    paper,
                    {"alias": {"_serials": ["1234-5678"], "cas_zone": 2}},
                    {},
                    scu,
                )
                self.assertEqual(
                    paper.get("scu_grade"), None if name == "Same" else "A-"
                )
                self.assertNotIn("_serials", paper)
