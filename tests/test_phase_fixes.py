"""阶段1-4 回归测试：迁移、失败重试、证据分离、设置保存、引用导出、Web 鉴权。

全部使用临时数据库与模拟 LLM/抓取/推送，不依赖真实 API Key，不联网。
"""
import json
import os
import sqlite3
import sys
import tempfile
import unittest
import unittest.mock
from pathlib import Path
from types import SimpleNamespace

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "src"))

from core.db import Database  # noqa: E402
from utils.citation import format_article_citation  # noqa: E402
import web_server  # noqa: E402


LEGACY_SCHEMA = """
CREATE TABLE articles (id INTEGER PRIMARY KEY AUTOINCREMENT, doi TEXT UNIQUE, title TEXT,
 journal TEXT, authors TEXT, pub_date TEXT, url TEXT, abstract TEXT, relevance REAL,
 processed INTEGER DEFAULT 0, title_hash TEXT, analysis TEXT, created_at TEXT DEFAULT (datetime('now')));
CREATE TABLE daily_reports (id INTEGER PRIMARY KEY, report_date TEXT UNIQUE, file_path TEXT,
 total_found INTEGER, total_pushed INTEGER, created_at TEXT DEFAULT (datetime('now')));
INSERT INTO articles (doi, title, abstract, relevance) VALUES ('10.1000/legacy', 'Legacy paper', 'Old abstract', 7.5);
"""


class TestMigration(unittest.TestCase):
    def test_legacy_db_backup_and_columns(self):
        tmp = tempfile.mkdtemp()
        old_path = os.path.join(tmp, "legacy.db")
        c = sqlite3.connect(old_path)
        c.executescript(LEGACY_SCHEMA)
        c.commit()
        c.close()

        db = Database(old_path)
        cols = {r[1] for r in db.get_connection().execute("PRAGMA table_info(articles)").fetchall()}
        self.assertLessEqual({"score_status", "fulltext_text", "read_status", "analysis_status"}, cols)
        # 旧数据保留
        row = db.get_connection().execute(
            "SELECT title, score_status FROM articles WHERE doi='10.1000/legacy'").fetchone()
        self.assertEqual(row[0], "Legacy paper")
        self.assertEqual(row[1], "")
        # 自动备份恰好一份
        backups = [f for f in os.listdir(tmp) if "backup" in f]
        self.assertEqual(len(backups), 1)
        # 幂等：再次打开不再新增备份
        db.close()
        db2 = Database(old_path)
        db2.close()
        self.assertEqual(len([f for f in os.listdir(tmp) if "backup" in f]), 1)

    def test_fresh_db_no_backup(self):
        tmp = tempfile.mkdtemp()
        db = Database(os.path.join(tmp, "fresh.db"))
        db.close()
        self.assertEqual([f for f in os.listdir(tmp) if "backup" in f], [])

    def test_journal_id_stable_after_delete(self):
        db = Database(":memory:")
        i1 = db.add_journal(name="A", rss="https://a/rss")
        i2 = db.add_journal(name="B", rss="https://b/rss")
        i3 = db.add_journal(name="C", rss="https://c/rss")
        db.delete_journal(i2)
        ids = [j["id"] for j in db.list_journals()]
        self.assertEqual(ids, [i1, i3])  # 不重排
        j = db.get_journal_by_rss("https://c/rss")
        self.assertEqual(j["id"], i3)


class TestStageStatusAndRetry(unittest.TestCase):
    def test_retry_queue_split(self):
        db = Database(":memory:")
        ids = db.save_articles_batch([
            {"doi": "10.1/s", "title": "ScoreFailed", "journal": "J", "abstract": "x"},
            {"doi": "10.1/a", "title": "AnalysisFailed", "journal": "J", "abstract": "y"},
            {"doi": "10.1/o", "title": "OK", "journal": "J", "abstract": "z"},
        ])
        self.addCleanup(db.close)
        for aid in ids:
            db.update_article_fields(aid, processing_status="eligible")
        db.update_article_fields(ids[0], score_status="failed", score_error="timeout")
        db.update_article_fields(ids[1], score_status="ok", relevance=7.0, analysis_status="failed")
        db.update_article_fields(ids[2], score_status="ok", relevance=3.0, analysis_status="skipped")

        r = db.get_retry_articles(threshold=4, days=7)
        self.assertEqual([x["doi"] for x in r["score_failed"]], ["10.1/s"])
        self.assertEqual([x["doi"] for x in r["analysis_failed"]], ["10.1/a"])  # 低分不重试分析


class TestCitation(unittest.TestCase):
    def setUp(self):
        self.a = {
            "title": "Universal Machine Learning Potentials",
            "authors": "Han, Lee, Wang",
            "journal": "Nature",
            "pub_date": "2026-09-08",
            "doi": "10.1038/x",
            "url": "https://nature.com/x",
        }

    def test_bibtex(self):
        s = format_article_citation(self.a, "bibtex")
        self.assertIn("@article{", s)
        self.assertIn("title = {Universal Machine Learning Potentials}", s)
        self.assertIn("doi = {10.1038/x}", s)

    def test_ris(self):
        s = format_article_citation(self.a, "ris")
        self.assertTrue(s.startswith("TY  - JOUR"))
        self.assertIn("DO  - 10.1038/x", s)
        self.assertTrue(s.rstrip().endswith("ER  -"))

    def test_invalid_format(self):
        with self.assertRaises(ValueError):
            format_article_citation(self.a, "xml")


def _make_tmp_config(tmp: str, extra: str = "") -> str:
    cfg = os.path.join(tmp, "config.yaml")
    with open(cfg, "w", encoding="utf-8") as f:
        f.write(f"""
database:
  path: {os.path.join(tmp, 't.db')}
llm:
  provider: deepseek
  deepseek:
    api_key: sk-test
    base_url: https://api.deepseek.com
relevance_threshold: 4
{extra}
""")
    return cfg


class TestSettingsSave(unittest.TestCase):
    """设置保存：Token 留空不改 / 显式清除 / 非法配置不落盘 / 原子写入。"""

    def _ctx(self, cfg_path):
        ctx = web_server.WebContext(config_path=cfg_path)
        return ctx

    def test_token_preserved_when_empty(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, "web:\n  api_token: secret-123")
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"relevance_threshold": 6})
        self.assertEqual(code, 200)
        with open(cfg, encoding="utf-8") as f:
            content = f.read()
        self.assertIn("secret-123", content)  # 保存其他设置不清掉 Token
        self.assertEqual(ctx.api_token, "secret-123")

    def test_token_replace_and_clear(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"web.api_token": "new-token"})
        self.assertEqual(code, 200)
        self.assertEqual(ctx.api_token, "new-token")
        payload, code = web_server._save_settings(ctx, {"web.api_token_clear": True})
        self.assertEqual(code, 200)
        self.assertEqual(ctx.api_token, "")

    def test_openalex_api_key_save_and_blank_keeps(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, "openalex:\n  api_key: old-key")
        ctx = self._ctx(cfg)
        # 留空 = 保持不变
        payload, code = web_server._save_settings(ctx, {"relevance_threshold": 5})
        self.assertEqual(code, 200)
        text = open(cfg, encoding="utf-8").read()
        self.assertIn("old-key", text)
        # 新值写入且运行时配置同步
        payload, code = web_server._save_settings(ctx, {"openalex.api_key": " new-key-456 "})
        self.assertEqual(code, 200)
        self.assertIn("new-key-456", open(cfg, encoding="utf-8").read())
        self.assertEqual((ctx.config.get("openalex") or {}).get("api_key"), "new-key-456")
        view = web_server._settings_view(ctx)
        self.assertTrue(view["openalex"]["api_key_set"])

    def test_score_budget_save_and_view(self):
        """每轮评分预算：保存落盘、运行时热更新、GET 回显。"""
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, "processing:\n  max_score_articles_per_run: 100")
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"processing.max_score_articles_per_run": 400})
        self.assertEqual(code, 200)
        self.assertIn("processing.max_score_articles_per_run", payload["changed"])
        self.assertEqual((ctx.config.get("processing") or {}).get("max_score_articles_per_run"), 400)
        self.assertIn("max_score_articles_per_run: 400", open(cfg, encoding="utf-8").read())
        view = web_server._settings_view(ctx)
        self.assertEqual(view["processing"]["max_score_articles_per_run"], 400)

    def test_score_budget_boundary_and_invalid(self):
        """0/负数夹取到 1，超大值夹取到 5000，非数字 400。"""
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"processing.max_score_articles_per_run": 0})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config.get("processing") or {}).get("max_score_articles_per_run"), 1)
        payload, code = web_server._save_settings(ctx, {"processing.max_score_articles_per_run": 99999})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config.get("processing") or {}).get("max_score_articles_per_run"), 5000)
        payload, code = web_server._save_settings(ctx, {"processing.max_score_articles_per_run": "abc"})
        self.assertEqual(code, 400)

    def test_enable_scheduler_toggle_starts_and_stops_thread(self):
        """设置页开关驱动调度线程：开启即启动、关闭即停止，且落盘与运行时同步。"""
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, "web:\n  enable_scheduler: false")
        ctx = self._ctx(cfg)
        self.addCleanup(ctx.runner.stop_scheduler)
        self.assertFalse(ctx.enable_scheduler)
        self.assertIsNone(ctx.runner._scheduler_thread)

        payload, code = web_server._save_settings(ctx, {"web.enable_scheduler": True})
        self.assertEqual(code, 200)
        self.assertIn("web.enable_scheduler", payload["changed"])
        self.assertIn("enable_scheduler: true", open(cfg, encoding="utf-8").read())
        self.assertTrue(ctx.enable_scheduler)          # 运行时热更新
        self.assertTrue(web_server._settings_view(ctx)["web"]["enable_scheduler"])
        self.assertIsNotNone(ctx.runner._scheduler_thread)
        self.assertTrue(ctx.runner._scheduler_thread.is_alive())

        payload, code = web_server._save_settings(ctx, {"web.enable_scheduler": False})
        self.assertEqual(code, 200)
        self.assertFalse(ctx.enable_scheduler)
        self.assertIn("enable_scheduler: false", open(cfg, encoding="utf-8").read())
        self.assertTrue(ctx.runner._scheduler_stop.is_set())  # 旧线程已通知退出
        self.assertIsNone(ctx.runner._scheduler_thread)

    def test_run_time_change_without_enable_starts_nothing(self):
        """未开启定时调度时改运行时间：保存成功但不启动调度线程。"""
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"scheduler.run_time": "09:30"})
        self.assertEqual(code, 200)
        self.assertFalse(ctx.enable_scheduler)
        self.assertIsNone(ctx.runner._scheduler_thread)

    def test_enable_scheduler_requires_json_bool(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        before = open(cfg, encoding="utf-8").read()
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"web.enable_scheduler": "yes"})
        self.assertEqual(code, 400)
        self.assertEqual(open(cfg, encoding="utf-8").read(), before)

    def test_invalid_config_not_written(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        before = open(cfg, encoding="utf-8").read()
        # 把 provider 切到一个没有 api_key 的新提供方 → 校验失败 → 不落盘
        payload, code = web_server._save_settings(ctx, {"llm.provider": "broken"})
        self.assertEqual(code, 400)
        self.assertIn("未保存", payload["error"])
        self.assertEqual(before, open(cfg, encoding="utf-8").read())

    def test_no_tmp_leftover(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        web_server._save_settings(ctx, {"relevance_threshold": 5})
        self.assertEqual([f for f in os.listdir(tmp) if f.endswith(".tmp")], [])


class TestProviderAndTopicsSave(unittest.TestCase):
    """提供方名非法必须整单拒绝（不得把 model/base_url/api_key 写到别的提供方名下）；
    研究方向键随请求出现即生效，空列表=显式清空。"""

    def _ctx(self, cfg_path):
        return web_server.WebContext(config_path=cfg_path)

    def test_empty_provider_rejected_without_polluting(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {
            "llm.provider": "",
            "llm.base_url": "https://api.third-party.example/v1",
            "llm.model": "third-model",
            "llm.api_key": "sk-third",
        })
        self.assertEqual(code, 400)
        self.assertIn("提供方名不能为空", payload["error"])
        text = open(cfg, encoding="utf-8").read()
        self.assertNotIn("api.third-party.example", text)  # 不得写进 deepseek 分节
        self.assertNotIn("third-model", text)
        self.assertIn("https://api.deepseek.com", text)

    def test_invalid_provider_name_rejected_without_orphan_section(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        before = open(cfg, encoding="utf-8").read()
        for bad in ("api.gptsapi", "智谱", "open ai"):
            with self.subTest(provider=bad):
                payload, code = web_server._save_settings(ctx, {
                    "llm.provider": bad,
                    "llm.base_url": "https://api.third-party.example/v1",
                    "llm.model": "third-model",
                    "llm.api_key": "sk-third",
                })
                self.assertEqual(code, 400)
                self.assertIn("提供方名", payload["error"])
                self.assertEqual(before, open(cfg, encoding="utf-8").read())
        view = web_server._settings_view(ctx)
        self.assertEqual(view["llm"]["provider"], "deepseek")

    def test_valid_new_provider_still_saves(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {
            "llm.provider": "siliconflow",
            "llm.base_url": "https://api.siliconflow.example/v1",
            "llm.model": "Qwen2.5-72B",
            "llm.api_key": "sk-sf",
        })
        self.assertEqual(code, 200)
        self.assertIn("llm.provider", payload["changed"])
        self.assertEqual(ctx.config["llm"]["provider"], "siliconflow")
        sf = ctx.config["llm"]["siliconflow"]
        self.assertEqual(sf["base_url"], "https://api.siliconflow.example/v1")
        self.assertEqual(sf["api_key"], "sk-sf")

    def test_research_topics_replace_and_explicit_clear(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, "research_topics:\n- 机器学习势函数\n")
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"research_topics": ["cof", "除铀"]})
        self.assertEqual(code, 200)
        self.assertEqual(ctx.config["research_topics"], ["cof", "除铀"])
        # 空列表 = 显式清空（前端脏字段 diff 保证只有用户真的清空才会提交）
        payload, code = web_server._save_settings(ctx, {"research_topics": []})
        self.assertEqual(code, 200)
        self.assertEqual(ctx.config["research_topics"], [])

    def test_research_topics_absent_keeps_existing(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, "research_topics:\n- 机器学习势函数\n")
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"relevance_threshold": 5})
        self.assertEqual(code, 200)
        self.assertEqual(ctx.config["research_topics"], ["机器学习势函数"])


class TestDigestAndGroupsSave(unittest.TestCase):
    """设置页保存 digest.categories / topic_groups：类型校验、冲突拒绝、视图回显。"""

    def _ctx(self, cfg_path):
        return web_server.WebContext(config_path=cfg_path)

    def test_digest_categories_saved_and_validated(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"digest.categories": False})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config.get("digest") or {}).get("categories"), False)
        payload, code = web_server._save_settings(ctx, {"digest.categories": "yes"})
        self.assertEqual(code, 400)

    def test_digest_categories_false_conflicts_with_limits(self):
        tmp = tempfile.mkdtemp()
        extra = "digest:\n  daily:\n    category_limits:\n      mlip: {min: 1, max: 2}\n"
        cfg = _make_tmp_config(tmp, extra)
        ctx = self._ctx(cfg)
        before = open(cfg, encoding="utf-8").read()
        payload, code = web_server._save_settings(ctx, {"digest.categories": False})
        self.assertEqual(code, 400)
        self.assertIn("未保存", payload["error"])
        self.assertEqual(before, open(cfg, encoding="utf-8").read())

    def test_topic_groups_save_clear_and_invalid(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp)
        ctx = self._ctx(cfg)
        payload, code = web_server._save_settings(ctx, {"topic_groups": [
            {"name": "催化 / 反应机理", "keywords": ["catalysis", " photocatalysis "]},
        ]})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config.get("topic_groups") or [{}])[0]["keywords"],
                         ["catalysis", "photocatalysis"])
        # 空列表 = 恢复内置分组
        payload, code = web_server._save_settings(ctx, {"topic_groups": []})
        self.assertEqual(code, 200)
        self.assertEqual(ctx.config.get("topic_groups"), [])
        # 非法整单拒绝（运行时静默回退会掩盖错误，必须在保存时拦下）
        for bad in ("not-a-list", [{"name": "no keywords"}],
                    [{"keywords": ["x"]}], [{"name": "x", "keywords": []}]):
            with self.subTest(bad=bad):
                payload, code = web_server._save_settings(ctx, {"topic_groups": bad})
                self.assertEqual(code, 400)
                self.assertIn("topic_groups", payload["error"])

    def test_view_exposes_digest_and_groups(self):
        tmp = tempfile.mkdtemp()
        extra = ("digest:\n  categories: false\n"
                 "topic_groups:\n- name: 催化\n  keywords:\n  - catalysis\n")
        cfg = _make_tmp_config(tmp, extra)
        ctx = self._ctx(cfg)
        view = web_server._settings_view(ctx)
        self.assertFalse(view["digest"]["categories"])
        self.assertFalse(view["digest"]["category_limits_configured"])
        self.assertEqual(view["topic_groups"],
                         [{"name": "催化", "keywords": ["catalysis"]}])


class TestSmtpSettings(unittest.TestCase):
    """设置页 SMTP 字段：留空不改 / 显式清除 / 端口校验 / 明文不回传。"""

    _SEED = (
        "output:\n"
        "  email:\n"
        "    enabled: true\n"
        "    smtp_server: smtp.163.com\n"
        "    smtp_port: 465\n"
        "    username: old@163.com\n"
        "    password: OLDAUTHCODE1234\n"
        "    recipients:\n"
        "    - me@163.com\n"
    )

    def _ctx_with_seed(self):
        tmp = tempfile.mkdtemp()
        cfg = _make_tmp_config(tmp, self._SEED)
        return cfg, web_server.WebContext(config_path=cfg)

    def test_password_blank_keeps_existing(self):
        cfg, ctx = self._ctx_with_seed()
        payload, code = web_server._save_settings(ctx, {"output.email_smtp_port": 587})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config.get("output") or {})["email"]["password"], "OLDAUTHCODE1234")

    def test_password_replace_and_clear(self):
        cfg, ctx = self._ctx_with_seed()
        payload, code = web_server._save_settings(ctx, {"output.email_password": "NEWAUTHCODE5678"})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config["output"])["email"]["password"], "NEWAUTHCODE5678")
        # 显式清除
        payload, code = web_server._save_settings(ctx, {"output.email_password_clear": True})
        self.assertEqual(code, 200)
        self.assertEqual((ctx.config["output"])["email"]["password"], "")

    def test_password_clear_requires_bool(self):
        cfg, ctx = self._ctx_with_seed()
        payload, code = web_server._save_settings(ctx, {"output.email_password_clear": "yes"})
        self.assertEqual(code, 400)
        self.assertEqual((ctx.config["output"])["email"]["password"], "OLDAUTHCODE1234")

    def test_server_port_username_written(self):
        cfg, ctx = self._ctx_with_seed()
        payload, code = web_server._save_settings(ctx, {
            "output.email_smtp_server": "smtp.qq.com",
            "output.email_smtp_port": 587,
            "output.email_username": "new@qq.com",
        })
        self.assertEqual(code, 200)
        email = ctx.config["output"]["email"]
        self.assertEqual(email["smtp_server"], "smtp.qq.com")
        self.assertEqual(email["smtp_port"], 587)
        self.assertEqual(email["username"], "new@qq.com")

    def test_port_out_of_range_rejected(self):
        for bad in (0, 70000, -1, "abc"):
            with self.subTest(port=bad):
                cfg, ctx = self._ctx_with_seed()
                before = open(cfg, encoding="utf-8").read()
                payload, code = web_server._save_settings(ctx, {"output.email_smtp_port": bad})
                self.assertEqual(code, 400)
                self.assertEqual(before, open(cfg, encoding="utf-8").read())

    def test_view_never_returns_plaintext_password(self):
        cfg, ctx = self._ctx_with_seed()
        view = web_server._settings_view(ctx)
        out = view["output"]
        self.assertTrue(out["email_password_set"])
        self.assertNotIn("OLDAUTHCODE1234", json.dumps(view, ensure_ascii=False))
        self.assertIn("****", out["email_password_masked"])
        self.assertEqual(out["email_smtp_server"], "smtp.163.com")
        self.assertEqual(out["email_smtp_port"], 465)


class TestWebServerAuth(unittest.TestCase):
    """端到端鉴权：Token 开启后写操作必须携带 X-API-Token。"""

    @classmethod
    def setUpClass(cls):
        import threading
        import urllib.request
        import web_server
        cls.web_server = web_server
        cls.urllib = urllib.request
        tmp = tempfile.mkdtemp()
        cls.tmp = tmp
        cfg_path = _make_tmp_config(tmp, "web:\n  api_token: test-token")
        ctx = web_server.WebContext(config_path=cfg_path)
        # 预置一篇文章供写操作测试
        ctx.db.save_articles_batch([
            {"doi": "10.1/x", "title": "Test Article", "journal": "J",
             "abstract": "abs", "relevance": 7.0},
        ])
        server = web_server.ThreadingHTTPServer(("127.0.0.1", 0), web_server.Handler)
        server.context = ctx
        cls.port = server.server_address[1]
        cls.ctx = ctx
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        cls.server = server

    @classmethod
    def tearDownClass(cls):
        cls.server.shutdown()
        cls.server.server_close()

    def _req(self, path, method="GET", body=None, token=None):
        headers = {}
        data = None
        if body is not None:
            data = json.dumps(body).encode()
            headers["Content-Type"] = "application/json"
        if token is not None:
            headers["X-API-Token"] = token
        req = self.urllib.Request(f"http://127.0.0.1:{self.port}{path}",
                                  data=data, headers=headers, method=method)
        try:
            with self.urllib.urlopen(req, timeout=10) as resp:
                return resp.status, resp.read()
        except self.urllib.HTTPError as e:
            return e.code, e.read()

    def test_get_endpoints_open(self):
        code, _ = self._req("/api/articles")
        self.assertEqual(code, 200)
        code, _ = self._req("/api/today")
        self.assertEqual(code, 200)
        code, _ = self._req("/healthz")
        self.assertEqual(code, 200)

    def test_write_requires_token(self):
        code, _ = self._req("/api/run", method="POST", body={"mode": "default"})
        self.assertEqual(code, 401)
        # journals/test 是写语义接口，也必须受保护
        code, _ = self._req("/api/journals/test", method="POST", body={"rss": "https://x/rss"})
        self.assertEqual(code, 401)
        code, _ = self._req("/api/articles/1/status", method="POST", body={"read_status": "read"})
        self.assertEqual(code, 401)

    def test_write_with_token(self):
        code, body = self._req("/api/articles/1/status", method="POST",
                               body={"read_status": "queued"}, token="test-token")
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_chat_validation(self):
        code, _ = self._req("/api/articles/1/chat", method="POST", body={"question": ""}, token="test-token")
        self.assertEqual(code, 400)


class TestLLMModelsEndpoint(unittest.TestCase):
    """模型列表端点：按 Base URL 列出可用模型（不依赖 model 字段）。"""

    def setUp(self):
        import shutil
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        cfg = os.path.join(self.tmp, "config.yaml")
        with open(cfg, "w", encoding="utf-8") as f:
            f.write(f"""
database:
  path: {os.path.join(self.tmp, 't.db')}
llm:
  provider: deepseek
  deepseek:
    api_key: sk-saved
    base_url: https://saved.example.com
""")
        self.ctx = web_server.WebContext(config_path=cfg)

    def test_missing_base_url_and_key(self):
        # provider 无已存配置时，缺 base_url/api_key 返回 400
        payload, code = web_server._llm_models(self.ctx, {"provider": "nobody"})
        self.assertEqual(code, 400)
        self.assertFalse(payload["ok"])
        self.assertIn("Base URL", payload["error"])

    def test_bad_url_scheme(self):
        payload, code = web_server._llm_models(
            self.ctx, {"provider": "deepseek", "base_url": "ftp://x", "api_key": "sk-x"})
        self.assertEqual(code, 400)
        self.assertIn("http", payload["error"])

    def test_form_values_take_priority_and_fallback(self):
        # 表单值优先；api_key 留空回退已保存 key；不需要 model 字段
        captured = {}

        class FakeModels:
            def list(self):
                captured["auth"] = None
                return SimpleNamespace(data=[
                    SimpleNamespace(id="deepseek-v4-pro"),
                    SimpleNamespace(id="deepseek-flash"),
                    SimpleNamespace(id="deepseek-flash"),  # 去重
                    SimpleNamespace(id=None),  # 脏数据跳过
                ])

        class FakeClient:
            def __init__(self, api_key, base_url, **kwargs):
                captured["api_key"] = api_key
                captured["base_url"] = base_url
                captured["timeout"] = kwargs.get("timeout")
                self.models = FakeModels()

        import openai as _openai
        with unittest.mock.patch.object(_openai, "OpenAI", FakeClient):
            payload, code = web_server._llm_models(
                self.ctx, {"provider": "deepseek", "base_url": "https://form.example.com/v1"})
        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual(payload["models"], ["deepseek-flash", "deepseek-v4-pro"])  # 排序 + 去重
        self.assertEqual(payload["count"], 2)
        self.assertEqual(captured["api_key"], "sk-saved")  # 表单无 key → 回退已保存
        self.assertEqual(captured["base_url"], "https://form.example.com/v1")
        self.assertEqual(captured["timeout"], 25)  # 与 /api/llm/test 一致的短超时
        self.assertNotIn("model", payload)  # 本端点与 model 无关

    def test_auth_error_returns_ok_false(self):
        import httpx2
        import openai as _openai

        class FakeModels:
            def list(self):
                req = httpx2.Request("GET", "https://x.example.com/models")
                resp = httpx2.Response(401, request=req, json={"error": {"message": "bad key"}})
                raise _openai.AuthenticationError("Auth failed", response=resp, body=None)

        class FakeClient:
            def __init__(self, api_key, base_url, **kwargs):
                self.models = FakeModels()

        with unittest.mock.patch.object(_openai, "OpenAI", FakeClient):
            payload, code = web_server._llm_models(
                self.ctx, {"provider": "deepseek", "base_url": "https://x.example.com", "api_key": "bad"})
        self.assertEqual(code, 200)  # 探测失败是业务结果，不是服务器错误
        self.assertFalse(payload["ok"])
        self.assertIn("认证失败", payload["error"])

    def test_auth_error_names_which_key_was_rejected(self):
        # 浏览器自动填充会把旧 Key 回填进输入框：认证失败时必须说明被拒的是输入框里的
        # Key 还是已保存的 Key（带掩码），明文绝不回传
        import httpx2
        import openai as _openai

        class FakeModels:
            def list(self):
                req = httpx2.Request("GET", "https://x.example.com/models")
                resp = httpx2.Response(401, request=req, json={"error": {"message": "disabled"}})
                raise _openai.AuthenticationError("Auth failed", response=resp, body=None)

        class FakeClient:
            def __init__(self, api_key, base_url, **kwargs):
                self.models = FakeModels()

        base = {"provider": "deepseek", "base_url": "https://x.example.com"}
        self.ctx.config["llm"]["deepseek"]["api_key"] = "sk-saved-config-9999"
        with unittest.mock.patch.object(_openai, "OpenAI", FakeClient):
            typed, code1 = web_server._llm_models(self.ctx, {**base, "api_key": "sk-typed-in-form-1111"})
            saved, code2 = web_server._llm_models(self.ctx, {**base, "api_key": "  "})

        self.assertEqual((code1, code2), (200, 200))
        self.assertEqual((typed["api_key_source"], typed["api_key_masked"]), ("form", "sk-t****1111"))
        self.assertEqual((saved["api_key_source"], saved["api_key_masked"]), ("saved", "sk-s****9999"))
        self.assertIn("输入框里的 Key sk-t****1111", typed["error"])
        self.assertIn("已保存的 Key sk-s****9999", saved["error"])
        for payload, secret in ((typed, "sk-typed-in-form-1111"), (saved, "sk-saved-config-9999")):
            self.assertNotIn(secret, json.dumps(payload, ensure_ascii=False))

    def test_connection_test_reports_which_key_was_used(self):
        import openai as _openai

        class FakeClient:
            def __init__(self, api_key, base_url, **kwargs):
                self.chat = SimpleNamespace(completions=SimpleNamespace(create=lambda **kw: SimpleNamespace(
                    choices=[SimpleNamespace(message=SimpleNamespace(content="正常"))])))

        with unittest.mock.patch.object(_openai, "OpenAI", FakeClient):
            payload, code = web_server._test_llm(self.ctx, {
                "provider": "deepseek", "base_url": "https://x.example.com",
                "model": "m", "api_key": "sk-typed-in-form-1111"})

        self.assertEqual(code, 200)
        self.assertTrue(payload["ok"])
        self.assertEqual((payload["api_key_source"], payload["api_key_masked"]), ("form", "sk-t****1111"))
        self.assertNotIn("sk-typed-in-form-1111", json.dumps(payload, ensure_ascii=False))

    def test_non_ascii_api_key_rejected_before_request(self):
        # 占位符 Key（中文）在构造请求头时必然编码失败，应在发请求前给出人话提示
        for endpoint, payload_body in [
            (web_server._llm_models, {"provider": "deepseek", "base_url": "https://x.example.com",
                                      "api_key": "填入你的_QWEN_API_KEY"}),
            (web_server._test_llm, {"provider": "deepseek", "base_url": "https://x.example.com",
                                    "model": "m", "api_key": "填入你的_QWEN_API_KEY"}),
        ]:
            payload, code = endpoint(self.ctx, payload_body)
            self.assertEqual(code, 400, payload)
            self.assertFalse(payload["ok"])
            self.assertIn("占位符", payload["error"])
            self.assertIn("deepseek", payload["error"])  # 提示是哪个提供方的 Key 有问题

    def test_non_ascii_base_url_rejected(self):
        payload, code = web_server._llm_models(
            self.ctx, {"provider": "deepseek", "base_url": "https://api.中文.com", "api_key": "sk-x"})
        self.assertEqual(code, 400)
        self.assertIn("Base URL 含非 ASCII", payload["error"])


if __name__ == "__main__":
    unittest.main()
