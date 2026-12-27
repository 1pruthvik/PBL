import json
import tempfile
import threading
import unittest
from unittest.mock import Mock
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import server
from modelguard_accounts import AccountStore


class Phase1CredentialAndQuotaTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.old = {
            "store": server.ACCOUNT_STORE, "api": server.API_KEY,
            "admin": server.ACCOUNT_ADMIN_KEY, "daily": server.ACCOUNT_DAILY_QUERY_LIMIT,
            "origin": server.ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT,
            "model": server.ACCOUNT_MODEL_DAILY_QUERY_LIMIT,
        }
        server.ACCOUNT_STORE = AccountStore(Path(cls.temp.name) / "phase1.sqlite3", 3, 20)
        server.API_KEY = "phase1-user-key"
        server.ACCOUNT_ADMIN_KEY = "phase1-operator-key"
        server.ACCOUNT_DAILY_QUERY_LIMIT = 3
        server.ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT = 8
        server.ACCOUNT_MODEL_DAILY_QUERY_LIMIT = 9
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)
        server.ACCOUNT_STORE = cls.old["store"]
        server.API_KEY = cls.old["api"]
        server.ACCOUNT_ADMIN_KEY = cls.old["admin"]
        server.ACCOUNT_DAILY_QUERY_LIMIT = cls.old["daily"]
        server.ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT = cls.old["origin"]
        server.ACCOUNT_MODEL_DAILY_QUERY_LIMIT = cls.old["model"]
        cls.temp.cleanup()

    def req(self, path, body=None, token=None):
        headers = {"Content-Type": "application/json"} if body is not None else {}
        if token:
            headers["Authorization"] = f"Bearer {token}"
        req = Request(self.base + path, data=json.dumps(body).encode() if body is not None else None, headers=headers)
        try:
            with urlopen(req, timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_user_and_operator_keys_are_not_interchangeable(self):
        body = {"features": [0.5, 0.5, 0.5, 0.5]}
        self.assertEqual(self.req("/api/predict", body)[0], 401)
        self.assertEqual(self.req("/api/predict", body, "phase1-operator-key")[0], 401)
        self.assertEqual(self.req("/api/predict", body, "phase1-user-key")[0], 200)
        policy = {"block_flagged": True}
        self.assertEqual(self.req("/api/policy", policy, "phase1-user-key")[0], 401)
        self.assertEqual(self.req("/api/policy", policy, "phase1-operator-key")[0], 200)

    def test_account_origin_and_model_caps_are_distinct_and_atomic(self):
        user_a, _ = server.ACCOUNT_STORE.register("User A", "a-phase1@example.test", "long-password-a")
        user_b, _ = server.ACCOUNT_STORE.register("User B", "b-phase1@example.test", "long-password-b")
        # Per-account limit is lower than the configured origin cap.
        for _ in range(3):
            ok, reason, _ = server.ACCOUNT_STORE.consume_query(
                user_a["id"], "quota-model", origin_id="same-origin",
                origin_daily_limit=8, model_daily_limit=9,
            )
            self.assertTrue(ok, reason)
        ok, reason, _ = server.ACCOUNT_STORE.consume_query(
            user_a["id"], "quota-model", origin_id="same-origin",
            origin_daily_limit=8, model_daily_limit=9,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "daily_limit")
        for _ in range(3):
            ok, reason, _ = server.ACCOUNT_STORE.consume_query(
                user_b["id"], "quota-model", origin_id="same-origin",
                origin_daily_limit=8, model_daily_limit=9,
            )
            self.assertTrue(ok, reason)
        user_d, _ = server.ACCOUNT_STORE.register("User D", "d-phase1@example.test", "long-password-d")
        for _ in range(2):
            ok, reason, _ = server.ACCOUNT_STORE.consume_query(
                user_d["id"], "quota-model", origin_id="same-origin",
                origin_daily_limit=8, model_daily_limit=9,
            )
            self.assertTrue(ok, reason)
        # The aggregate origin has eight slots; a further account is denied
        # at the source cap even though its own account budget remains untouched.
        user_c, _ = server.ACCOUNT_STORE.register("User C", "c-phase1@example.test", "long-password-c")
        ok, reason, _ = server.ACCOUNT_STORE.consume_query(
            user_c["id"], "quota-model", origin_id="same-origin",
            origin_daily_limit=8, model_daily_limit=9,
        )
        self.assertFalse(ok)
        self.assertEqual(reason, "origin_daily_limit")
        for origin in ("other-origin-1", "other-origin-2"):
            ok, reason, _ = server.ACCOUNT_STORE.consume_query(
                user_c["id"], "quota-model", origin_id=origin,
                origin_daily_limit=8, model_daily_limit=9,
            )
            if origin.endswith("1"):
                self.assertTrue(ok, reason)
            else:
                self.assertFalse(ok)
                self.assertEqual(reason, "model_daily_limit")

    def test_proxy_chain_only_trusted_when_socket_peer_is_configured(self):
        handler = object.__new__(server.Handler)
        handler.client_address = ("198.51.100.20", 1234)
        handler.headers = {"X-Forwarded-For": "203.0.113.8"}
        old_enabled, old_networks = server.TRUST_PROXY, server.TRUSTED_PROXY_NETWORKS
        try:
            server.TRUST_PROXY = True
            server.TRUSTED_PROXY_NETWORKS = (server.ipaddress.ip_network("10.0.0.0/8"),)
            self.assertEqual(handler._client_ip(), "198.51.100.20")
            handler.client_address = ("10.0.0.2", 1234)
            handler.headers = {"X-Forwarded-For": "203.0.113.8, 10.0.0.3"}
            self.assertEqual(handler._client_ip(), "203.0.113.8")
            handler.headers = {"X-Forwarded-For": "not-an-ip"}
            self.assertEqual(handler._client_ip(), "10.0.0.2")
        finally:
            server.TRUST_PROXY, server.TRUSTED_PROXY_NETWORKS = old_enabled, old_networks

    def test_configured_budget_order_is_validated(self):
        self.assertGreater(server.ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT, server.ACCOUNT_DAILY_QUERY_LIMIT)
        self.assertGreater(server.ACCOUNT_MODEL_DAILY_QUERY_LIMIT, server.ACCOUNT_ORIGIN_DAILY_QUERY_LIMIT)


if __name__ == "__main__":
    unittest.main()
