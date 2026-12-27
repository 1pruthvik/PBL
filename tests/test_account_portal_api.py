import json
import tempfile
import threading
import unittest
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import server
from modelguard_accounts import AccountStore


class AccountPortalApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.old_store = server.ACCOUNT_STORE
        cls.old_admin_key = server.ACCOUNT_ADMIN_KEY
        cls.old_daily = server.ACCOUNT_DAILY_QUERY_LIMIT
        cls.old_minute = server.ACCOUNT_MINUTE_QUERY_LIMIT
        server.ACCOUNT_DAILY_QUERY_LIMIT = 50
        server.ACCOUNT_MINUTE_QUERY_LIMIT = 20
        server.ACCOUNT_STORE = AccountStore(Path(cls.temp.name) / "portal.sqlite3", 50, 20)
        server.ACCOUNT_ADMIN_KEY = "test-operator-secret"
        server.account_traffic_monitor.reset()
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)
        server.ACCOUNT_STORE = cls.old_store
        server.ACCOUNT_ADMIN_KEY = cls.old_admin_key
        server.ACCOUNT_DAILY_QUERY_LIMIT = cls.old_daily
        server.ACCOUNT_MINUTE_QUERY_LIMIT = cls.old_minute
        server.account_traffic_monitor.reset()
        cls.temp.cleanup()

    def setUp(self):
        self.opener = build_opener(HTTPCookieProcessor(CookieJar()))

    def request(self, path, payload=None, method=None, headers=None):
        data = None if payload is None else json.dumps(payload).encode()
        req = Request(self.base + path, data=data, headers=headers or {}, method=method)
        try:
            with self.opener.open(req, timeout=5) as response:
                return response.status, json.loads(response.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def signup(self, email="portal@example.test"):
        return self.request("/api/account/register", {
            "name": "Portal Tester", "email": email, "password": "a-long-test-password"
        }, "POST", {"Content-Type": "application/json"})

    def test_registration_session_catalog_and_prediction(self):
        status, created = self.signup()
        self.assertEqual(status, 201)
        self.assertEqual(created["user"]["status"], "active")
        status, me = self.request("/api/account/me")
        self.assertEqual(status, 200)
        self.assertEqual(me["user"]["email"], "portal@example.test")
        status, catalog = self.request("/api/account/models")
        self.assertEqual(status, 200)
        self.assertEqual({m["id"] for m in catalog["models"]}, {"student-outcome-demo", "illustrative-price-formula"})
        status, prediction = self.request("/api/account/predict", {
            "model_id": "student-outcome-demo", "features": [0.68, 0.54, 0.48, 0.55]
        }, "POST", {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(prediction["queries_remaining"], 49)
        status, price = self.request("/api/account/predict", {
            "model_id": "illustrative-price-formula", "features": [150.0, 152.0, 148.0, 50.0]
        }, "POST", {"Content-Type": "application/json"})
        self.assertEqual(status, 200)
        self.assertEqual(price["prediction"]["output_name"], "next_close_price")

    def test_repeated_queries_create_review_hold_and_operator_can_restore(self):
        self.assertEqual(self.signup("review@example.test")[0], 201)
        payload = {"model_id": "student-outcome-demo", "features": [0.5, 0.5, 0.5, 0.5]}
        status = 200
        for _ in range(12):
            status, result = self.request("/api/account/predict", payload, "POST", {"Content-Type": "application/json"})
        self.assertEqual(status, 403)
        self.assertEqual(result["account_status"], "review")
        status, accounts = self.request("/api/admin/accounts", headers={"Authorization": "Bearer test-operator-secret"})
        self.assertEqual(status, 200)
        target = next(row for row in accounts["accounts"] if row["email"] == "review@example.test")
        status, restored = self.request("/api/admin/account-status", {
            "account_id": target["id"], "status": "active", "note": "Reviewed in test"
        }, "POST", {"Content-Type": "application/json", "Authorization": "Bearer test-operator-secret"})
        self.assertEqual(status, 200)
        self.assertEqual(restored["status"], "active")

    def test_cross_site_account_write_is_rejected(self):
        status, body = self.request("/api/account/register", {
            "name": "Portal Tester", "email": "csrf@example.test", "password": "a-long-test-password"
        }, "POST", {"Content-Type": "application/json", "Origin": "https://bad.invalid", "Host": "127.0.0.1"})
        self.assertEqual(status, 403)
        self.assertIn("cross-site", body["error"])


if __name__ == "__main__":
    unittest.main()
