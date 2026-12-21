import unittest
from unittest.mock import patch, MagicMock

from core import abstract_web as web


PAPER = {"doi": "10.1000/test", "title": "A comparative study of porous solids"}
ABSTRACT = "This study compares several porous solids under the same conditions to test material performance."


class WebTests(unittest.TestCase):
    def test_html_only_matching(self):
        page = (
            '<meta name="citation_doi" content="10.1000/test">'
            '<section class="abstract"><p>' + ABSTRACT + "</p></section>"
        ).encode()
        with patch.object(web, "_download", return_value=page):
            self.assertEqual(web.lookup(PAPER)["abstract"], ABSTRACT)
            self.assertFalse(web.lookup(dict(PAPER, doi="10.1000/other"))["abstract"])

    def test_no_teaser(self):
        page = f'<meta name="citation_doi" content="10.1000/test"><meta name="description" content="{ABSTRACT}">'
        self.assertFalse(web._html(page.encode(), PAPER["doi"], PAPER["title"]))

    def test_pdf(self):
        import fitz

        with fitz.open() as doc:
            page = doc.new_page()
            page.insert_textbox(
                fitz.Rect(20, 20, 550, 720),
                PAPER["title"]
                + "\nAbstract\n"
                + ABSTRACT
                + "\n1 Introduction\nNot abstract.",
            )
            data = doc.tobytes()
        with patch.object(
            web, "_download", side_effect=[web.Unavailable("HTTP 403"), data]
        ):
            result = web.lookup(PAPER, "https://journal.example/test.pdf")
            self.assertEqual(result["abstract"], ABSTRACT)
            self.assertIn("403", result["errors"][0])
        self.assertFalse(
            web._pdf(data, "10.1000/other", "unrelated title from journal")
        )

    def test_redirect(self):
        pool = MagicMock()
        response = (
            pool.__enter__.return_value.urlopen.return_value.__enter__.return_value
        )
        response.status = 302
        response.headers = {"Location": "https://internal.example/"}
        with (
            patch.object(
                web.socket,
                "getaddrinfo",
                side_effect=[
                    [(None, None, None, None, ("8.8.8.8", 443))],
                    [(None, None, None, None, ("127.0.0.1", 443))],
                ],
            ),
            patch.object(
                web.urllib3, "HTTPSConnectionPool", return_value=pool
            ) as client,
            patch.object(web, "get_domain_limiter"),
        ):
            result = web.lookup(PAPER)
            self.assertFalse(result["abstract"])
            self.assertIn("非公网", result["errors"][0])
            client.assert_called_once()
