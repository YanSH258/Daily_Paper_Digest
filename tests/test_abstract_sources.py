import unittest
from unittest.mock import patch
import requests
from core.abstract_sources import lookup


class MetadataTests(unittest.TestCase):
    def setUp(self):
        getter = patch("core.abstract_sources._get", autospec=True)
        s2 = patch("core.abstract_sources._s2")
        self.get = getter.start()
        self.s2 = s2.start()
        self.addCleanup(getter.stop)
        self.addCleanup(s2.stop)

    def test_order_and_matching(self):
        self.get.side_effect = [
            {
                "results": [
                    {
                        "doi": "https://doi.org/10.1234/B",
                        "locations": [
                            {
                                "is_oa": False,
                                "pdf_url": "https://example.org/private.pdf",
                            },
                            {"is_oa": True, "pdf_url": "https://example.org/open.pdf"},
                        ],
                    },
                    {
                        "doi": "10.1234/a",
                        "abstract_inverted_index": {"two": [1], "one": [0]},
                    },
                ]
            },
            {
                "message": {
                    "items": [
                        {"DOI": "10.1234/x", "abstract": "Wrong"},
                        {
                            "DOI": "10.1234/b",
                            "abstract": "<jats:p>Abstract: Text</jats:p>",
                        },
                    ]
                }
            },
        ]
        self.s2.return_value = [
            None,
            {"externalIds": {"DOI": "10.1234/C"}, "abstract": "Three"},
        ]
        papers = [{"doi": "10.1234/" + i} for i in "abcc"] + [
            {"doi": "10.1234/d", "abstract": "Existing"}
        ]
        result = lookup(papers, {"openalex": {"api_key": "secret"}})
        self.assertEqual(
            [r["abstract"] for r in result.values()], ["one two", "Text", "Three"]
        )
        self.assertEqual(result["10.1234/b"]["oa_pdf"], "https://example.org/open.pdf")
        self.assertNotIn("secret", str(result))
        self.assertEqual(
            self.get.call_args.args[2]["filter"], "doi:10.1234/b,doi:10.1234/c"
        )
        self.s2.assert_called_once_with(["10.1234/c"])

    def test_unavailable(self):
        self.get.side_effect = [ValueError("HTTP 429"), requests.Timeout("secret")]
        self.s2.side_effect = requests.Timeout("secret")
        result = lookup([{"doi": "10.1234/a"}, {"doi": ""}], {})
        self.assertNotIn("secret", str(result))
        self.assertEqual(len(result["10.1234/a"]["errors"]), 3)
        self.assertEqual(result["10.1234/a"]["abstract"], "")

    def test_retracted(self):
        self.get.return_value = {
            "results": [{"doi": "10.1234/a", "is_retracted": True}]
        }
        result = lookup([{"doi": "10.1234/a"}], {})
        self.assertEqual(result["10.1234/a"]["errors"], ["OpenAlex 已撤稿"])
        self.assertEqual(self.get.call_count, 1)
        self.s2.assert_not_called()


class PublicMetadataTests(unittest.TestCase):
    @patch("core.explore_abstracts.requests.get")
    def test_exact_matches(self, get):
        from core.explore_abstracts import openaire, europe_pmc
        doi = "10.1234/one"
        record = {"pid": {"@classid": "doi", "$": doi}, "description": {"$": "Text " * 50}}
        get.return_value.json.return_value = {"response": {"results": {"result": [
            {"metadata": {"oaf:entity": {"oaf:result": record}}}
        ]}}}
        self.assertIn(doi, openaire([doi]))
        self.assertFalse(openaire(["10.1234/other"]))
        record["pid"] = [record["pid"], {"@classid":"doi", "$":"10.1234/other"}]
        self.assertFalse(openaire([doi]))
        get.return_value.json.return_value = {"resultList": {"result": [
            {"doi":doi,"abstractText":"<p>Original</p>","source":"MED","id":"123"},
            {"doi":"10.1234/other","abstractText":"Wrong"}
        ]}}
        self.assertEqual(europe_pmc([doi])[doi]["abstract"], "Original")

