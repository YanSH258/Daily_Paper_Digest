"""Tests for POST /api/server/shutdown authentication, guards, and graceful exit."""

from http.server import ThreadingHTTPServer
from pathlib import Path
import tempfile
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import Mock

import requests

from core.db import Database
from web_server import Handler


class ServerShutdownTests(unittest.TestCase):
    def _start_server(self, *, token="secret-token", readonly=False):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        db = Database(str(Path(temp.name) / "test.db"))
        self.addCleanup(db.close)
        explorer = SimpleNamespace(stopped=threading.Event())
        runner = SimpleNamespace(stop_scheduler=Mock())
        ctx = SimpleNamespace(
            db_path=Path(temp.name) / "test.db",
            db=db,
            api_token=token,
            config={"web": {"protect_read": False, "readonly": readonly}},
            explorer=explorer,
            runner=runner,
        )
        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        server.daemon_threads = True
        server.context = ctx
        exited = threading.Event()

        def _serve():
            try:
                server.serve_forever(poll_interval=0.05)
            finally:
                server.server_close()
                exited.set()

        thread = threading.Thread(target=_serve, daemon=True)
        thread.start()

        def _cleanup():
            if not exited.is_set():
                server.shutdown()
            thread.join(timeout=3)

        self.addCleanup(_cleanup)
        url = f"http://127.0.0.1:{server.server_port}/api/server/shutdown"
        return url, ctx, exited

    def test_requires_token_and_confirm_and_respects_readonly(self):
        url, ctx, exited = self._start_server(token="tok-1", readonly=False)

        # Missing / wrong token -> 401
        r = requests.post(url, json={"confirm": True}, timeout=4)
        self.assertEqual(r.status_code, 401)
        self.assertFalse(exited.is_set())

        # Valid token without confirm -> 400
        headers = {"X-API-Token": "tok-1"}
        r = requests.post(url, headers=headers, json={}, timeout=4)
        self.assertEqual(r.status_code, 400)
        self.assertFalse(exited.is_set())

        # Readonly mode -> 403
        ctx.config["web"]["readonly"] = True
        r = requests.post(url, headers=headers, json={"confirm": True}, timeout=4)
        self.assertEqual(r.status_code, 403)
        self.assertFalse(exited.is_set())

    def test_cross_site_simple_request_is_rejected(self):
        # 未配置 Token 的本机模式下，其他网页可以发出免预检的跨站简单请求（text/plain、表单）；
        # 非 JSON 请求体必须被拒绝，不能借用户的浏览器停掉服务
        url, ctx, exited = self._start_server(token="", readonly=False)
        r = requests.post(
            url,
            headers={"Content-Type": "text/plain", "Origin": "https://evil.example"},
            data='{"confirm": true}',
            timeout=4,
        )
        self.assertEqual(r.status_code, 415, r.text)
        r = requests.post(
            url,
            headers={"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://evil.example"},
            data='{"confirm": true}',
            timeout=4,
        )
        self.assertEqual(r.status_code, 415, r.text)
        self.assertFalse(exited.is_set())
        # 同一请求换成 JSON 内容类型（浏览器会先发预检而服务端从不放行）才是合法调用
        r = requests.post(url, json={"confirm": True}, timeout=4)
        self.assertEqual(r.status_code, 200, r.text)
        self.assertTrue(exited.wait(timeout=4), "server.serve_forever() did not exit cleanly")

    def test_confirmed_shutdown_stops_server_and_background_loops(self):
        url, ctx, exited = self._start_server(token="tok-2", readonly=False)
        r = requests.post(
            url,
            headers={"X-API-Token": "tok-2"},
            json={"confirm": True},
            timeout=4,
        )
        self.assertEqual(r.status_code, 200)
        body = r.json()
        self.assertTrue(body["ok"])
        self.assertTrue(body["stopping"])
        self.assertTrue(exited.wait(timeout=4), "server.serve_forever() did not exit cleanly")
        self.assertTrue(ctx.explorer.stopped.is_set())
        ctx.runner.stop_scheduler.assert_called_once()
