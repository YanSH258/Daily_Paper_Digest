"""Use a local OpenAI-compatible endpoint. No external model calls."""
import json
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from core import explore_ai as ai


def item(rank, score=8):
    return {"rank": rank, "ai_score": score, "ai_reason": "理由", "difference": "差异",
            "title_zh": f"标题{rank}", "summary_zh": "中文摘要"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_POST(self):
        request = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        self.server.calls.append((self.path, self.headers.get("Authorization"), request))
        status, reply = self.server.queue.pop(0)
        payload = {"choices": [{"index": 0, "finish_reason": "stop",
                                "message": {"role": "assistant", "content": reply}}]}
        if status != 200:
            payload = {"error": {"message": "fake-key must not appear"}}
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class ExploreAITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        server = cls.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        cls.addClassCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        cls.addClassCleanup(server.shutdown)
        cls.config = {"llm": {"provider": "my-api", "my-api": {
            "model": "custom-model", "api_key": "fake-key",
            "base_url": f"http://127.0.0.1:{server.server_port}/v1"}}}

    def setUp(self):
        self.server.calls = []
        self.server.queue = []
        self.papers = [{"rank": 8, "doi": "10.1234/demo", "title": "one", "notes": "private"},
                       {"rank": 15, "title": "two", "abstract": "text"}]

    def test_sentence_budget(self):
        from core.explore_intent import plan
        reply = json.dumps(dict(queries=["AI agent MOF"], concepts=[dict(label="智能体",terms=["AI agent"])]))
        self.server.queue = [(200,reply), (200,reply)]
        for limit in (8192, 1024):
            plan({"llm":dict(self.config["llm"],max_tokens=limit)}, "找 MOF 智能体")
            body = self.server.calls[-1][2]
            self.assertEqual(body["max_tokens"],limit)
            self.assertNotIn("thinking",body)
            self.assertNotIn("response_format",body)

    def test_flash_plan_options(self):
        from unittest.mock import patch
        from types import SimpleNamespace
        from core.explore_intent import plan
        config = {"llm":{"provider":"deepseek","max_tokens":8192,"deepseek":{
            "model":"deepseek-flash","base_url":"https://api.deepseek.com","api_key":"fake"}}}
        with patch("core.explore_ai.openai.OpenAI") as client:
            create = client.return_value.__enter__.return_value.chat.completions.create
            create.return_value.choices = [SimpleNamespace(message=SimpleNamespace(content=""),finish_reason="length")]
            with self.assertRaisesRegex(RuntimeError,"8192"):
                plan(config, "找 MOF 智能体")
            self.assertEqual(create.call_args.kwargs["extra_body"]["thinking"]["type"],"disabled")
            self.assertEqual(create.call_args.kwargs["response_format"]["type"],"json_object")
            self.assertEqual(create.call_args.kwargs["max_tokens"],8192)
            create.assert_called_once()

    def test_titles_only(self):
        self.server.queue = [(200, json.dumps([{"rank":15, "title_zh":"第二篇"},
            {"rank":8, "title_zh":"one"}, {"rank":100, "title_zh":"越界"}]))]
        self.assertEqual(ai.translate_titles(self.config, self.papers), {15:"第二篇"})
        request = self.server.calls[0][2]["messages"][-1]["content"]
        self.assertNotIn("private", request)
        self.assertNotIn("abstract", request)
        self.assertNotIn("10.1234", request)

    def test_custom_api(self):
        self.server.queue = [(200, "metal organic frameworks")]
        self.assertEqual(ai.keywords(self.config, "金属有机框架"), "metal organic frameworks")
        path, auth, data = self.server.calls[0]
        self.assertEqual((path, auth, data["model"]),
                         ("/v1/chat/completions", "Bearer fake-key", "custom-model"))

    def test_reordered_and_missing_abstract(self):
        self.server.queue = [(200, json.dumps([item(2), item(1)]))]
        first, second = ai.score(self.config, "topic", self.papers)
        self.assertEqual(first["title_zh"], "标题1")
        self.assertNotEqual(first["summary_zh"], "中文摘要")
        self.assertEqual(second["summary_zh"], "中文摘要")
        self.assertNotIn("private", str(self.server.calls))

    def test_bad_scores_never_imply_zero(self):
        self.server.queue = [(200, json.dumps([item(1), item(1), item(2, 12)]))]
        results = ai.score(self.config, "topic", self.papers)
        self.assertTrue(all("error" in r and "ai_score" not in r for r in results))

    def test_second_batch_failed(self):
        self.server.queue = [(200, json.dumps([item(i) for i in range(1, 6)])), (401, "")]
        results = ai.score(self.config, "topic", self.papers * 4)
        self.assertEqual(len(results), 8)
        self.assertEqual(results[4]["ai_score"], 8)
        self.assertIn("认证", results[5]["error"])
        self.assertNotIn("fake-key", str(results))

    def test_answer_uses_original_rank(self):
        self.server.queue = [(200, "证据 [8]"), (200, "编造 [1]")]
        answer = ai.ask(self.config, "topic", self.papers, "问题")
        self.assertIn("10.1234/demo", answer)
        with self.assertRaisesRegex(RuntimeError, "越界"):
            ai.ask(self.config, "topic", self.papers, "问题")

    def test_missing_config_and_oversized_input(self):
        with self.assertRaisesRegex(ValueError, "设置"):
            ai.keywords({}, "topic")
        with self.assertRaises(ValueError):
            ai.score(self.config, "topic", self.papers * 11)
        self.assertFalse(self.server.calls)
