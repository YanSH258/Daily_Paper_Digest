"""End-to-end HTTP tests against a temporary library. No external requests."""

import json
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from http.server import ThreadingHTTPServer

import requests
from web_server import Handler
from core.db import Database
from core.explorer import Explorer


class ExplorerTest(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        path = Path(temp.name) / "lib.db"
        self.ctx = SimpleNamespace(
            db_path=path,
            db=Database(str(path)),
            api_token="test",
            config={
                "web": {"protect_read": True},
                "llm": {"provider": "my", "my": {"model": "chosen"}},
            },
        )
        self.addCleanup(self.ctx.db.close)
        self.ctx.explorer = Explorer(self.ctx)
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.context = self.ctx
        self.addCleanup(server.server_close)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.shutdown)
        self.url = "http://127.0.0.1:%d/api/explore" % server.server_port
        self.headers = {"X-API-Token": "test"}
        self.paper = dict(doi="10.1234/test", title="Test", abstract="Test abstract", score=8, year=2020)
        self.mock = patch(
            "core.explore_search.search", return_value={"papers": [self.paper]}
        )
        self.search = self.mock.start()
        self.addCleanup(self.mock.stop)

    def post(self, action, status=200, **data):
        res = requests.post(
            self.url, headers=self.headers, json=dict(action=action, **data), timeout=5
        )
        self.assertEqual(res.status_code, status, res.text)
        return res.json()

    def get(self, **params):
        for _ in range(100):
            res = requests.get(self.url, params=params, headers=self.headers, timeout=5)
            res.raise_for_status()
            data = res.json()
            if data.get("item", {}).get("status") != "running":
                return data
            time.sleep(0.02)
        self.fail("search stalled")

    def test_versions_and_library(self):
        eid = self.post("create", mode="keyword", query="test")["id"]
        one = self.get(id=eid)
        self.assertEqual(one["model"], "chosen")
        self.assertFalse(one["papers"][0]["saved"])
        self.post("edit", id=eid, interval=7, starred=True, name="主题")
        self.post("update", id=eid)
        self.assertFalse(self.get(id=eid)["papers"][0]["new"])
        self.assertTrue(self.get(id=eid, version=1)["papers"][0]["new"])
        selection = dict(id=eid, version=2, keys=["10.1234/test"])
        self.post("save", **selection)
        self.post("save", **selection)
        self.assertEqual(self.get()["items"][0]["saved_count"], 1)
        self.search.side_effect = ValueError("服务不可用")
        self.post("update", id=eid)
        failed = self.get(id=eid)
        self.assertEqual(failed["item"]["status"], "error")
        self.assertEqual(failed["version"], 2)
        self.post("delete", id=eid)
        self.assertEqual(self.get()["items"], [])
        with self.ctx.explorer.connection() as db:
            self.assertEqual(
                db.execute("select count(*) from articles").fetchone()[0], 1
            )
            self.assertEqual(
                db.execute("select count(*) from explore_hits").fetchone()[0], 0
            )

    def test_highlights_only_new_and_opted_in(self):
        eid = self.post("create", mode="keyword", query="topic")["id"]
        self.get(id=eid)
        self.post("edit", id=eid, interval=1, highlight=8)
        self.search.return_value = {"papers": [
            self.paper, dict(self.paper, doi="10.1234/new", title="New"),
            dict(self.paper, doi="10.1234/low", title="Low", score=4)]}
        self.post("update", id=eid)
        day = self.get(id=eid)["item"]["updated"][:10]
        self.assertEqual([p["title"] for p in self.get(highlights=day)["items"]], ["New"])
        self.post("edit", id=eid, archived=True)
        self.assertFalse(self.get(highlights=day)["items"])

    def test_translation_survives_score_and_reuse(self):
        eid = self.post("create", mode="keyword", query="test")["id"]
        self.get(id=eid)
        choice = dict(id=eid, version=1, keys=["10.1234/test"])
        with patch("core.explore_ai.translate_titles", return_value={1: "测试标题"}) as api:
            for _ in range(2):
                self.assertEqual(self.post("translate", **choice)["titles"][0]["title_zh"], "测试标题")
            api.assert_called_once()
        with patch("core.explore_ai.score", return_value=[dict(ai_score=9, title_zh="其他")]):
            self.post("score", **choice)
        p = self.get(id=eid)["papers"][0]
        self.assertEqual((p["title_zh"], p["ai_score"]), ("测试标题", 9))
        other = self.post("create", mode="keyword", query="other")["id"]
        reused = self.get(id=other)["papers"][0]
        self.assertEqual(reused["title_zh"], "测试标题")
        self.assertNotIn("ai_score", reused)

    def test_ai_actions(self):
        with patch("core.explore_ai.keywords", return_value="test") as kw:
            eid = self.post("create", mode="research", query="主题", use_ai=True)["id"]
            self.get(id=eid)
            self.post("update", id=eid)
            self.get(id=eid)
            kw.assert_called_once()
        selection = dict(id=eid, version=2, keys=["10.1234/test"])
        with patch("core.explore_ai.score", return_value=[dict(ai_score=9)]):
            self.post("score", **selection)
        with patch("core.explore_ai.ask", return_value="[1]"):
            self.post("ask", question="结论", **selection)
        new = self.get(id=eid)
        self.assertEqual(new["answers"][0]["model"], "chosen")
        self.assertEqual(new["papers"][0]["ai_score"], 9)
        self.assertFalse(self.get(id=eid, version=1)["answers"])
        self.post("save", id=eid, version=1, keys=["unknown"], status=400)

    def test_score_rejects_result_count_mismatch(self):
        # 模型返回的评分条数与所选论文不一致时必须报错，不能静默丢弃后报告成功
        eid = self.post("create", mode="keyword", query="test")["id"]
        self.get(id=eid)
        choice = dict(id=eid, version=1, keys=["10.1234/test"])
        with patch("core.explore_ai.score", return_value=[]):
            self.post("score", status=400, **choice)
        self.assertNotIn("ai_score", self.get(id=eid)["papers"][0])

    def test_saved_article_keeps_manual_score_provenance(self):
        # 入库不写入检索分 / AI 分：文章沿用手动添加的默认评分并如实标注来源
        eid = self.post("create", mode="keyword", query="test")["id"]
        self.get(id=eid)
        choice = dict(id=eid, version=1, keys=["10.1234/test"])
        with patch("core.explore_ai.score", return_value=[dict(ai_score=3)]):
            self.post("score", **choice)
        self.post("save", **choice)
        with self.ctx.explorer.connection() as db:
            row = db.execute(
                "select relevance,score_model,score_basis from articles where doi=?",
                ("10.1234/test",),
            ).fetchone()
        self.assertEqual(tuple(row), (8.0, "manual", "manual"))
        self.assertEqual(self.get(id=eid)["papers"][0]["ai_score"], 3)

    def test_saved_count_matches_doi_case_insensitively(self):
        eid = self.post("create", mode="keyword", query="test")["id"]
        self.get(id=eid)
        self.post("save", id=eid, version=1, keys=["10.1234/test"])
        # 旧库里可能存着大写 DOI 的同一篇文章，已入库计数不能漏掉它
        with self.ctx.explorer.connection() as db:
            db.execute("update articles set doi=? where doi=?", ("10.1234/Test", "10.1234/test"))
        self.assertEqual(self.get()["items"][0]["saved_count"], 1)

    @patch("core.explore_ai._complete", return_value="中文摘要")
    @patch("core.abstract_sources.lookup")
    def test_abstract_recovery_and_translation(self, lookup, complete):
        self.paper["abstract"] = ""
        doi = self.paper["doi"]
        lookup.return_value = {doi: dict(abstract="Recovered", abstract_source="Crossref")}
        eid = self.post("create", mode="keyword", query="test")["id"]
        for _ in range(100):
            detail = self.get(id=eid)
            if detail["abstract_job"] and not detail["abstract_job"]["running"]:
                break
            time.sleep(0.02)
        self.assertEqual(detail["abstract_job"]["found"], 1)
        self.assertEqual(detail["papers"][0]["abstract_source"], "Crossref")
        complete.assert_not_called()
        selection = dict(id=eid, version=1, keys=[doi])
        self.post("abstracts", **selection)
        lookup.assert_called_once()
        for _ in range(2):
            self.assertEqual(self.post("translateAbstract", **selection)["translations"][0]["abstract_zh"], "中文摘要")
        complete.assert_called_once()
        self.paper["abstract"] = "New text"
        self.post("update", id=eid)
        self.assertNotIn("abstract_zh", self.get(id=eid)["papers"][0])

    @patch("core.explore_ai._complete")
    def test_sentence_plan_reuse(self, complete):
        complete.return_value = json.dumps(dict(
            queries=["MOF ethane", "metal organic framework ethane"],
            concepts=[dict(label="金属有机框架",terms=["MOF","metal organic framework"]),
                      dict(label="乙烷",terms=["ethane","C2H6"])],
            exclude=["review"], year_from=2020, limit=3))
        self.search.return_value = {"papers":[
            dict(self.paper,title="Metal-organic frameworks",abstract="C₂H₆ uptake"),
            dict(self.paper,title="MOF ethane review",doi="10.1234/b"),
            dict(self.paper,title="MOF methane",doi="10.1234/c")], "total":3}
        eid = self.post("create",mode="sentence",query="寻找乙烷吸附的金属有机框架论文",year_from=2022)["id"]
        result = self.get(id=eid)
        self.assertEqual(result["matched"],1)
        self.assertIn("乙烷（摘要",result["papers"][0]["reason"])
        self.assertEqual(result["intent"]["year_from"],2022)
        self.assertEqual(self.search.call_args.args[0]["keywords"],"MOF ethane")
        self.assertEqual(self.search.call_args.args[0]["extra_queries"],["metal organic framework ethane"])
        self.post("update",id=eid)
        self.assertEqual(self.get(id=eid)["version"],2)
        complete.assert_called_once()

    @patch("core.explore_ai._complete", return_value='{"queries":["仅中文"],"concepts":[]}')
    def test_invalid_sentence(self, complete):
        eid = self.post("create",mode="sentence",query="中文描述")["id"]
        self.assertEqual(self.get(id=eid)["item"]["status"],"error")
        self.search.assert_not_called()

    def test_zotero_import_and_sync_status_endpoint(self):
        eid = self.post("create", mode="keyword", query="test")["id"]
        self.get(id=eid)
        fake_result = dict(
            report="Zotero 新增 1 篇，已存在 0 篇",
            cloud_saved=True,
            new=1,
            existing=0,
            target=dict(
                collection_key="NEWC0001",
                collection_name="子分类",
                collection_parent="COLL0001",
                collection_created=True,
                item_keys=["ITEM0001"],
                filed_item_keys=["ITEM0001"],
            ),
            sync=dict(
                status="pending",
                cloud_saved=True,
                desktop_reachable=True,
                reason="waiting",
                can_trigger_sync=False,
                collection_synced=False,
                items_synced=0,
                items_total=1,
                missing_items=["ITEM0001"],
                message="云端已保存，桌面端尚未看到目标分类，正在等待同步…",
                hint="请手动同步",
            ),
        )
        with patch("integrations.explore_zotero.push_detailed", return_value=fake_result):
            imported = self.post(
                "zotero",
                id=eid,
                version=1,
                keys=["10.1234/test"],
                collection_key="COLL0001",
                new_collection="子分类",
            )
        self.assertTrue(imported["ok"])
        self.assertTrue(imported["cloud_saved"])
        self.assertEqual(imported["zotero_sync"]["status"], "pending")
        self.assertEqual(imported["zotero_target"]["collection_key"], "NEWC0001")

        synced_payload = dict(fake_result["sync"], status="synced", collection_synced=True, items_synced=1, missing_items=[])
        with patch("integrations.explore_zotero.check_desktop_sync", return_value=synced_payload) as check:
            polled = self.post("zoteroSyncStatus", target=imported["zotero_target"])
            self.assertEqual(polled["status"], "synced")
            check.assert_called_once()

        self.post("zoteroSyncStatus", target={"collection_key": "../bad"}, status=400)
        self.assertEqual(
            requests.post(
                self.url,
                json={"action": "zoteroSyncStatus", "target": imported["zotero_target"]},
                timeout=4,
            ).status_code,
            401,
        )

    def test_guards(self):
        self.assertEqual(requests.get(self.url, timeout=4).status_code, 401)
        self.assertEqual(requests.post(self.url, json={}, timeout=4).status_code, 401)
        self.post("create", mode="keyword", query="test", limit=201, status=400)
        self.ctx.config["web"]["readonly"] = True
        self.post("create", mode="keyword", query="test", status=403)
        self.search.assert_not_called()
