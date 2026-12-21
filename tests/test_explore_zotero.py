from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import threading
import unittest
from unittest.mock import Mock, patch
from urllib.parse import parse_qs, urlparse

from integrations.explore_zotero import (
    check_desktop_sync,
    list_collections,
    poll_desktop_sync,
    push,
    push_detailed,
)
from integrations.zotero_client import ZoteroLocalClient


class _FakeLocalZotero:
    """In-process fake Zotero local API v3 server bound to 127.0.0.1 ephemeral port."""

    def __init__(self, user_id="42"):
        self.user_id = str(user_id)
        self.collections = {}
        self.items = {}
        self.status_override = None
        self.headers_seen = []
        self.requests_seen = []
        self.response_library_id = None
        outer = self

        class _Handler(BaseHTTPRequestHandler):
            def log_message(self, fmt, *args):
                pass

            def _send(self, code, payload):
                raw = json.dumps(payload, ensure_ascii=False).encode("utf-8")
                self.send_response(code)
                self.send_header("Content-Type", "application/json")
                self.send_header("Zotero-API-Version", "3")
                self.send_header("Zotero-Server-ID", "TESTLOCAL01")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self):
                parsed = urlparse(self.path)
                outer.requests_seen.append(self.path)
                outer.headers_seen.append(dict(self.headers))
                if outer.status_override is not None:
                    self._send(outer.status_override, {"error": "override"})
                    return
                parts = [p for p in parsed.path.split("/") if p]
                if len(parts) < 4 or parts[0] != "api" or parts[1] != "users":
                    self._send(404, {"error": "not found"})
                    return
                uid = parts[2]
                if uid not in ("0", outer.user_id):
                    self._send(400, {"error": f"wrong user {uid}"})
                    return
                lib_id = int(outer.response_library_id or outer.user_id)
                lib = {"type": "user", "id": lib_id, "name": "我的文库"}
                resource = parts[3]
                if resource == "collections" and len(parts) == 4:
                    rows = [
                        {"key": k, "library": lib, "data": dict(v, key=k)}
                        for k, v in outer.collections.items()
                    ]
                    self._send(200, rows[:1])
                    return
                if resource == "collections" and len(parts) == 5:
                    key = parts[4]
                    row = outer.collections.get(key)
                    if not row:
                        self._send(404, {"error": "Not found"})
                        return
                    self._send(200, {"key": key, "library": lib, "data": dict(row, key=key)})
                    return
                if resource == "items" and len(parts) == 4:
                    q = parse_qs(parsed.query)
                    want = [k for k in (q.get("itemKey", [""])[0]).split(",") if k]
                    rows = [
                        {"key": k, "library": lib, "data": dict(outer.items[k], key=k)}
                        for k in want
                        if k in outer.items
                    ]
                    self._send(200, rows)
                    return
                self._send(404, {"error": "not found"})

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


class ExploreZoteroTests(unittest.TestCase):
    def setUp(self):
        self.local = _FakeLocalZotero(user_id="42")
        self.addCleanup(self.local.close)
        self.config = {
            "zotero": {
                "user_id": "42",
                "api_key": "fake-key",
                "local_api_url": self.local.url,
            }
        }
        self.db = Mock()
        self.p = {"article_id": 5, "doi": "10.1234/demo", "title": "Paper", "year": 2023}
        self.options = {"note": True, "pdf": True, "tag": "MOF", "collection": "探索"}
        zot = patch("pyzotero.zotero.Zotero")
        self.zot = zot.start().return_value
        self.addCleanup(zot.stop)
        delay = patch("time.sleep")
        delay.start()
        self.addCleanup(delay.stop)
        self.zot.everything.side_effect = lambda data: data
        self.zot.collections.return_value = [{"data": {"name": "探索", "key": "COLL0001"}}]
        self.zot.items.return_value = []
        self.zot.item_template.side_effect = lambda kind, **kwargs: {"itemType": kind}
        self.zot.update_item.return_value = True

    def test_existing_both_doi_casings(self):
        for field in ("DOI", "doi"):
            with self.subTest(field=field):
                self.zot.items.return_value = [{"data": {field: "10.1234/DEMO", "key": "ABCD1234"}}]
                self.zot.item.return_value = {"data": {"collections": ["OTHER"], "tags": [{"tag": "old"}]}}
                report = push(self.config, self.options, [self.p], self.db)
                self.assertIn("已存在 1", report)
                data = self.zot.update_item.call_args.args[0]
                self.assertEqual(data["collections"], ["OTHER", "COLL0001"])
                self.assertEqual(data["tags"], [{"tag": "old"}, {"tag": "MOF"}])
                self.db.update_article_fields.assert_called_with(5, zotero_key="ABCD1234")
        self.zot.create_items.assert_not_called()
        self.zot.upload_attachments.assert_not_called()

    @patch("requests.get")
    def test_create_collection_note_and_pdf(self, get):
        self.zot.collections.return_value = []
        self.zot.create_collections.return_value = {"success": {"0": "COLL0002"}}
        self.zot.create_items.side_effect = [
            {"success": {"0": "ABCD1234"}},
            {"success": {"0": "NOTE1234"}},
            {"success": {"0": "ATT12345"}},
        ]
        self.zot.upload_attachments.return_value = {"success": [{}]}
        get.return_value.content = b"%PDF" + b"0" * 1200
        p = dict(self.p, ai_reason="<test>", fulltext_url="https://example.org/paper.pdf")
        report = push(self.config, self.options, [p], self.db)
        self.assertEqual(report, "Zotero 新增 1 篇，已存在 0 篇")
        article, note, att = [call.args[0][0] for call in self.zot.create_items.call_args_list]
        self.assertEqual(article["collections"], ["COLL0002"])
        self.assertEqual(article["date"], "2023")
        self.assertEqual(note["parentItem"], "ABCD1234")
        self.assertIn("&lt;test&gt;", note["note"])
        self.assertEqual(att["parentItem"], "ABCD1234")
        self.zot.upload_attachments.assert_called_once()
        self.db.update_article_fields.assert_called_once_with(5, zotero_key="ABCD1234")

    def test_partial_failure_and_cache(self):
        self.zot.items.side_effect = RuntimeError("fake-key")
        self.zot.item.return_value = {"data": {"collections": ["COLL0001"], "tags": [{"tag": "MOF"}]}}
        report = push(self.config, self.options, [dict(self.p, zotero_key="ABCD1234"),
                       dict(self.p, article_id=7, doi="10.1234/other")], self.db)
        self.assertIn("部分未完成", report)
        self.assertNotIn("fake-key", report)
        self.zot.items.assert_called_once()
        self.zot.create_items.assert_not_called()
        self.zot.update_item.assert_not_called()

    def test_no_create_after_lookup_error(self):
        self.zot.items.side_effect = RuntimeError("fake-key")
        with self.assertRaisesRegex(ValueError, "导入失败"):
            push(self.config, self.options, [self.p], self.db)
        self.zot.create_items.assert_not_called()
        self.db.update_article_fields.assert_not_called()

    def test_tree_selection_and_creation(self):
        from integrations.explore_zotero import list_collections
        self.zot.collections.return_value.extend([
            {"data":dict(key="CHILD001",name="探索",parentCollection="COLL0001")},
            {"data":dict(key="CHILD002",name="探索",parentCollection="OTHER001")}])
        rows = list_collections(self.config)["collections"]
        self.assertEqual(rows[1],dict(key="CHILD001",name="探索",parent="COLL0001"))
        paper = dict(self.p, zotero_key="ABCD1234")
        self.zot.item.side_effect=lambda key: {"data":{"collections":[]}}
        for opts in [dict(collection_key="CHILD001"),
                     dict(collection_key="COLL0001",new_collection="探索")]:
            push(self.config,opts,[paper],self.db)
            self.assertEqual(self.zot.update_item.call_args.args[0]["collections"],["CHILD001"])
        self.zot.create_collections.assert_not_called()
        self.zot.create_collections.return_value={"success":{"0":"NEW00001"}}
        push(self.config,dict(collection_key="CHILD001",new_collection="新分类"),[paper],self.db)
        self.zot.create_collections.assert_called_once_with([{"name":"新分类","parentCollection":"CHILD001"}])
        self.assertEqual(self.zot.update_item.call_args.args[0]["collections"],["NEW00001"])

    def test_missing_parent(self):
        with self.assertRaisesRegex(ValueError,"已不存在"):
            push(self.config,dict(collection_key="DELETED1",new_collection="子分类"),[self.p],self.db)
        self.zot.create_collections.assert_not_called()
        self.zot.create_items.assert_not_called()

    def test_local_api_bypasses_proxy_and_rejects_non_loopback(self):
        self.local.collections["COLL0001"] = {"name": "探索", "parentCollection": False}
        self.local.items["ABCD1234"] = {"collections": ["COLL0001"]}
        target = dict(
            collection_key="COLL0001",
            collection_name="探索",
            collection_parent="",
            collection_created=False,
            item_keys=["ABCD1234"],
            filed_item_keys=["ABCD1234"],
        )
        with patch.dict(
            os.environ,
            {
                "HTTP_PROXY": "http://127.0.0.1:1",
                "HTTPS_PROXY": "http://127.0.0.1:1",
                "ALL_PROXY": "http://127.0.0.1:1",
                "NO_PROXY": "",
            },
        ):
            res = check_desktop_sync(self.config, target)
        self.assertEqual(res["status"], "synced")
        self.assertTrue(res["cloud_saved"])
        self.assertTrue(res["collection_synced"])
        self.assertEqual(res["items_synced"], 1)
        self.assertTrue(any(h.get("Zotero-API-Version") == "3" for h in self.local.headers_seen))
        with self.assertRaises(ValueError):
            ZoteroLocalClient("https://example.com")

    def test_desktop_sync_delay_then_synced(self):
        target = dict(
            collection_key="NEWC0001",
            collection_name="子分类",
            collection_parent="COLL0001",
            collection_created=True,
            item_keys=["ITEM0001"],
            filed_item_keys=["ITEM0001"],
        )
        now = [0.0]
        sleeps = []

        def fake_monotonic():
            return now[0]

        def fake_sleep(dt):
            sleeps.append(dt)
            now[0] += dt
            if len(sleeps) == 1:
                # 第一次轮询后分类先出现，但条目尚未归入该分类
                self.local.collections["NEWC0001"] = {"name": "子分类", "parentCollection": "COLL0001"}
                self.local.items["ITEM0001"] = {"collections": ["COLL0001"]}
            elif len(sleeps) == 2:
                # 第二次轮询后条目归入目标分类
                self.local.items["ITEM0001"] = {"collections": ["COLL0001", "NEWC0001"]}

        res = poll_desktop_sync(
            self.config,
            target,
            max_wait=10.0,
            interval=1.5,
            sleep=fake_sleep,
            monotonic=fake_monotonic,
        )
        self.assertEqual(res["status"], "synced")
        self.assertTrue(res["cloud_saved"])
        self.assertTrue(res["collection_synced"])
        self.assertEqual(res["items_synced"], 1)
        self.assertEqual(res["attempts"], 3)
        self.assertEqual(sleeps, [1.5, 1.5])

    def test_desktop_sync_offline_disabled_and_account_mismatch_keep_cloud_success(self):
        self.zot.create_items.return_value = {"success": {"0": "ITEM0001"}}
        # 1. 桌面端离线（端口已关闭）
        dead = _FakeLocalZotero(user_id="42")
        dead_url = dead.url
        dead.close()
        offline_cfg = {"zotero": {"user_id": "42", "api_key": "secret-token-xyz", "local_api_url": dead_url}}
        out = push_detailed(offline_cfg, {"collection": "探索"}, [self.p], self.db, check_sync=True)
        self.assertTrue(out["cloud_saved"])
        self.assertIn("Zotero 新增 1 篇", out["report"])
        self.assertEqual(out["sync"]["status"], "unavailable")
        self.assertEqual(out["sync"]["reason"], "unreachable")
        self.assertNotIn("secret-token-xyz", json.dumps(out, ensure_ascii=False))

        # 2. 桌面端未开启本地 API（HTTP 403）
        self.local.status_override = 403
        res403 = check_desktop_sync(self.config, out["target"])
        self.assertEqual(res403["status"], "unavailable")
        self.assertEqual(res403["reason"], "disabled")
        self.assertTrue(res403["cloud_saved"])

        # 3. 桌面端账号不一致（HTTP 400）
        self.local.status_override = None
        other_cfg = {"zotero": {"user_id": "999", "api_key": "fake-key", "local_api_url": self.local.url}}
        res400 = check_desktop_sync(other_cfg, out["target"])
        self.assertEqual(res400["status"], "unavailable")
        self.assertEqual(res400["reason"], "account_mismatch")
        self.assertTrue(res400["cloud_saved"])

        # 4. 响应体 library.id 与配置用户库不一致
        self.local.collections["COLL0001"] = {"name": "探索", "parentCollection": False}
        self.local.items["ITEM0001"] = {"collections": ["COLL0001"]}
        self.local.response_library_id = 7777
        res_lib = check_desktop_sync(self.config, out["target"])
        self.assertEqual(res_lib["status"], "unavailable")
        self.assertEqual(res_lib["reason"], "account_mismatch")

    def test_desktop_sync_same_name_collection_checks_key_and_parent(self):
        # 桌面已有根级同名分类，但新建子分类尚未同步
        self.local.collections["ROOT0001"] = {"name": "研究", "parentCollection": False}
        self.local.items["ITEM0001"] = {"collections": ["ROOT0001"]}
        target = dict(
            collection_key="SUB00001",
            collection_name="研究",
            collection_parent="COLL0001",
            collection_created=True,
            item_keys=["ITEM0001"],
            filed_item_keys=["ITEM0001"],
        )
        res1 = check_desktop_sync(self.config, target)
        self.assertEqual(res1["status"], "pending")
        self.assertFalse(res1["collection_synced"])

        # 同 key 但父级不匹配，不能误判已同步
        self.local.collections["SUB00001"] = {"name": "研究", "parentCollection": False}
        self.local.items["ITEM0001"] = {"collections": ["ROOT0001", "SUB00001"]}
        res2 = check_desktop_sync(self.config, target)
        self.assertEqual(res2["status"], "pending")
        self.assertFalse(res2["collection_synced"])

        # key、父级、名称与条目归属全部一致时才判定已同步
        self.local.collections["SUB00001"] = {"name": "研究", "parentCollection": "COLL0001"}
        res3 = check_desktop_sync(self.config, target)
        self.assertEqual(res3["status"], "synced")
        self.assertTrue(res3["collection_synced"])

    def test_desktop_sync_timeout_and_retry_without_duplicate(self):
        self.zot.create_collections.return_value = {"success": {"0": "NEWC0001"}}
        self.zot.create_items.return_value = {"success": {"0": "ITEM0001"}}
        now = [0.0]

        def fake_monotonic():
            return now[0]

        def fake_sleep(dt):
            now[0] += dt

        first = push_detailed(
            self.config,
            {"collection_key": "COLL0001", "new_collection": "新子分类"},
            [self.p],
            self.db,
            check_sync=True,
        )
        self.assertTrue(first["cloud_saved"])
        self.assertEqual(first["sync"]["status"], "pending")
        self.assertTrue(first["target"]["collection_created"])

        # 限时轮询超时，仍保持 cloud_saved=True 且给出手动同步提示
        timed = poll_desktop_sync(
            self.config,
            first["target"],
            max_wait=4.5,
            interval=1.5,
            sleep=fake_sleep,
            monotonic=fake_monotonic,
        )
        self.assertEqual(timed["status"], "timeout")
        self.assertTrue(timed["cloud_saved"])
        self.assertIn("无需重启", timed["hint"])
        self.assertIn("无需重复导入", timed["hint"])

        # 手动重检：仅只读查本地 API，不触发云端创建
        self.local.collections["NEWC0001"] = {"name": "新子分类", "parentCollection": "COLL0001"}
        self.local.items["ITEM0001"] = {"collections": ["NEWC0001"]}
        rechecked = check_desktop_sync(self.config, first["target"])
        self.assertEqual(rechecked["status"], "synced")
        self.zot.create_collections.assert_called_once()
        self.zot.create_items.assert_called_once()

        # 即使桌面延迟期间用户重复提交导入，云端已有新分类和本地已保存 zotero_key，不会重复创建
        self.local.collections.clear()
        self.zot.collections.return_value.append(
            {"data": {"name": "新子分类", "key": "NEWC0001", "parentCollection": "COLL0001"}}
        )
        self.zot.item.return_value = {"data": {"collections": ["NEWC0001"], "tags": []}}
        saved_paper = dict(self.p, zotero_key="ITEM0001")
        again = push_detailed(
            self.config,
            {"collection_key": "COLL0001", "new_collection": "新子分类"},
            [saved_paper],
            self.db,
            check_sync=True,
        )
        self.assertTrue(again["cloud_saved"])
        self.assertEqual(again["new"], 0)
        self.assertEqual(again["existing"], 1)
        self.assertFalse(again["target"]["collection_created"])
        self.zot.create_collections.assert_called_once()
        self.zot.create_items.assert_called_once()

    def test_partial_failure_does_not_block_sync_check(self):
        self.zot.create_items.return_value = {"success": {"0": "NEWI0001"}}
        self.zot.item.side_effect = RuntimeError("update failed")
        p1 = dict(self.p, article_id=5, doi="10.1234/p1")
        p2 = dict(self.p, article_id=6, doi="10.1234/p2", zotero_key="OLDI0002")
        self.local.collections["COLL0001"] = {"name": "探索", "parentCollection": False}
        self.local.items["NEWI0001"] = {"collections": ["COLL0001"]}
        self.local.items["OLDI0002"] = {"collections": []}
        out = push_detailed(self.config, {"collection": "探索"}, [p1, p2], self.db, check_sync=True)
        self.assertIn("部分未完成", out["report"])
        self.assertEqual(out["target"]["item_keys"], ["NEWI0001", "OLDI0002"])
        self.assertEqual(out["target"]["filed_item_keys"], ["NEWI0001"])
        self.assertEqual(out["sync"]["status"], "synced")

    def test_list_collections_includes_desktop_probe(self):
        self.local.collections["COLL0001"] = {"name": "探索", "parentCollection": False}
        res = list_collections(self.config)
        self.assertEqual(len(res["collections"]), 1)
        self.assertTrue(res["desktop"]["reachable"])
        self.assertFalse(res["desktop"]["can_trigger_sync"])
