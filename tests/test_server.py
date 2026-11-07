"""HTTP-level tests: routing, CSRF, and DNS-rebinding protection.

Collectors are stubbed so these run on any OS without touching processes.
"""
from __future__ import annotations

import http.client
import json
import threading
import unittest
from http.server import ThreadingHTTPServer
from unittest import mock

from ram_manager import actions, server

FAKE_STATS = {"memory": {}, "swap": {}, "pressure": {}, "topGroups": [],
              "processSummary": {}}


class ServerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.patches = [
            mock.patch.object(server.memstats, "get_stats",
                              side_effect=lambda: dict(FAKE_STATS)),
            mock.patch.object(server.services_cache, "get", return_value=[]),
            mock.patch.object(server.agents_cache, "get", return_value=[]),
            mock.patch.object(server.orphans_cache, "get", return_value=[]),
        ]
        for p in cls.patches:
            p.start()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.port = cls.httpd.server_address[1]
        threading.Thread(target=cls.httpd.serve_forever, daemon=True).start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        for p in cls.patches:
            p.stop()

    def request(self, method, path, body=None, headers=None, host=None):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.putrequest(method, path, skip_host=True)
        conn.putheader("Host", host or f"127.0.0.1:{self.port}")
        payload = json.dumps(body).encode() if body is not None else b""
        conn.putheader("Content-Length", str(len(payload)))
        for key, value in (headers or {}).items():
            conn.putheader(key, value)
        conn.endheaders(payload)
        response = conn.getresponse()
        data = response.read()
        conn.close()
        return response.status, data

    def token_headers(self, **extra):
        return {"X-RAM-Token": server.CSRF_TOKEN, **extra}

    def test_index_injects_token_and_version(self):
        status, body = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(server.CSRF_TOKEN.encode(), body)
        self.assertNotIn(b"__RAM_TOKEN__", body)
        self.assertNotIn(b"__RAM_VERSION__", body)

    def test_stats_ok_with_query_string(self):
        status, body = self.request("GET", "/api/stats?x=1")
        self.assertEqual(status, 200)
        self.assertTrue(json.loads(body)["ok"])

    def test_localhost_name_is_accepted(self):
        status, _ = self.request("GET", "/api/stats",
                                 host=f"localhost:{self.port}")
        self.assertEqual(status, 200)

    def test_rebound_host_is_rejected(self):
        for host in (f"evil.example:{self.port}", "127.0.0.1:1", "127.0.0.1"):
            status, body = self.request("GET", "/", host=host)
            self.assertEqual(status, 403, host)
            self.assertNotIn(server.CSRF_TOKEN.encode(), body)

    def test_static_traversal_is_blocked(self):
        status, _ = self.request("GET", "/static/../server.py")
        self.assertEqual(status, 404)
        status, _ = self.request("GET", "/static/app.js")
        self.assertEqual(status, 200)

    def test_post_requires_token(self):
        status, _ = self.request("POST", "/api/purge", {})
        self.assertEqual(status, 403)

    def test_post_rejects_foreign_origin(self):
        status, _ = self.request(
            "POST", "/api/purge", {},
            self.token_headers(Origin="https://evil.example"))
        self.assertEqual(status, 403)

    def test_post_dispatches_and_invalidates_caches(self):
        with mock.patch.object(actions, "purge_disk_cache",
                               return_value={"purged": True}) as purge, \
             mock.patch.object(server.services_cache, "invalidate") as inv:
            status, body = self.request(
                "POST", "/api/purge", {},
                self.token_headers(Origin=f"http://127.0.0.1:{self.port}"))
        self.assertEqual(status, 200, body)
        purge.assert_called_once()
        inv.assert_called_once()

    def test_action_errors_are_400(self):
        status, body = self.request("POST", "/api/kill-group",
                                    {"name": "WindowServer"},
                                    self.token_headers())
        self.assertEqual(status, 400)
        self.assertIn("protected", json.loads(body)["error"])

    def test_bad_json_is_400(self):
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=5)
        conn.request("POST", "/api/purge", body=b"{not json",
                     headers=self.token_headers())
        self.assertEqual(conn.getresponse().status, 400)
        conn.close()

    def test_unknown_route_is_404(self):
        status, _ = self.request("POST", "/api/nope", {}, self.token_headers())
        self.assertEqual(status, 404)


class TTLCacheTests(unittest.TestCase):
    def test_caches_until_invalidated_and_falls_back_on_error(self):
        calls = []

        def fn():
            calls.append(1)
            if len(calls) == 2:
                raise actions.ActionError("boom")
            return len(calls)

        cache = server.TTLCache(fn, 60, (actions.ActionError,), "fallback")
        self.assertEqual(cache.get(), 1)
        self.assertEqual(cache.get(), 1)
        cache.invalidate()
        self.assertEqual(cache.get(), "fallback")
        cache.invalidate()
        self.assertEqual(cache.get(), 3)


if __name__ == "__main__":
    unittest.main()
