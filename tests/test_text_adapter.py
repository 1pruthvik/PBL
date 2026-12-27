import json
import sqlite3
import tempfile
import threading
import unittest
from contextlib import closing
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import server
from modelguard_accounts import AccountStore
from modelguard_output_defense import OrderedProbabilityQuantizer
from modelguard_text_adapter import DEFAULT_REVISION, DEFAULT_SUBDIR, TextOnnxClassifierAdapter


class TextAdapterUnitTests(unittest.TestCase):
    def setUp(self):
        self.model_dir = server.MODEL_STORE_PATH / DEFAULT_SUBDIR
        self.adapter = TextOnnxClassifierAdapter(self.model_dir)

    def test_rejects_invalid_text_inputs(self):
        for bad in ("", "   ", 12345, None, "bad\x00input", "a" * 1001):
            with self.assertRaises(ValueError):
                self.adapter.predict(bad)

    def test_inference_labels_probabilities_and_quantizer(self):
        if not self.adapter.is_available:
            self.skipTest("External DistilBERT ONNX weights not present in MODELGUARD_MODEL_STORE")
        self.adapter.load()
        self.assertEqual(self.adapter.status()["revision"], DEFAULT_REVISION)

        pos = self.adapter.predict("This project is clear, honest, and helpful for learning.")
        neg = self.adapter.predict("The service crashed repeatedly and broke my workflow.")
        self.assertEqual(pos["label"], "POSITIVE")
        self.assertEqual(neg["label"], "NEGATIVE")
        self.assertAlmostEqual(sum(pos["probabilities"]), 1.0, places=4)
        self.assertAlmostEqual(sum(neg["probabilities"]), 1.0, places=4)

        q = OrderedProbabilityQuantizer(epsilon=0.05, max_centroids=64)
        q1 = self.adapter.predict("This project is clear, honest, and helpful for learning.", quantizer=q)
        q2 = self.adapter.predict("I really enjoyed the clear design and fast response.", quantizer=q)
        self.assertEqual(q1["label"], pos["label"])
        self.assertIn(q2["output_defense_status"], ("quantized", "centroid_added", "unchanged"))
        raw2 = self.adapter.predict("I really enjoyed the clear design and fast response.")
        l1 = sum(abs(a - b) for a, b in zip(raw2["probabilities"], q2["probabilities"]))
        self.assertLessEqual(l1, 0.05 + 1e-5)


class TextAdapterPortalApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.db_path = Path(cls.temp.name) / "text_api.sqlite3"
        cls.old_store = server.ACCOUNT_STORE
        cls.old_admin_key = server.ACCOUNT_ADMIN_KEY
        cls.old_daily = server.ACCOUNT_DAILY_QUERY_LIMIT
        cls.old_minute = server.ACCOUNT_MINUTE_QUERY_LIMIT
        server.ACCOUNT_DAILY_QUERY_LIMIT = 20
        server.ACCOUNT_MINUTE_QUERY_LIMIT = 10
        server.ACCOUNT_STORE = AccountStore(cls.db_path, 20, 10)
        server.ACCOUNT_ADMIN_KEY = "text-operator-secret"
        if server.TEXT_ADAPTER.is_available:
            server.ACCOUNT_STORE.register_model(
                model_id=server.TEXT_MODEL_ID,
                name="DistilBERT SST-2 Sentiment",
                task="text_classification",
                description="English sentiment classifier test entry.",
                feature_names=["text"],
                examples=["Great work!"],
                revision=DEFAULT_REVISION,
                license_name="apache-2.0",
                storage_ref="env://MODELGUARD_MODEL_STORE/distilbert-sst2-onnx",
                is_public_demo=True,
                actor_label="test_setup",
            )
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
        cls.temp.cleanup()

    def _req(self, opener, path, payload=None, method=None, headers=None):
        hdrs = dict(headers or {})
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            hdrs.setdefault("Content-Type", "application/json")
        req = Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with opener.open(req, timeout=10) as resp:
                return resp.status, json.loads(resp.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_text_model_requires_auth_enforces_grant_and_omits_raw_text_from_db(self):
        if not server.TEXT_ADAPTER.is_available:
            self.skipTest("External DistilBERT ONNX weights not present in MODELGUARD_MODEL_STORE")
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        # Unauthenticated rejected
        status, _ = self._req(opener, "/api/account/predict", {
            "model_id": server.TEXT_MODEL_ID, "text": "hello world"
        }, "POST")
        self.assertEqual(status, 401)

        _, reg = self._req(opener, "/api/account/register", {
            "name": "Text Tester", "email": "text@example.test", "password": "a-long-text-password"
        }, "POST")
        secret_phrase = "UNIQUE_PRIVATE_PROMPT_SENTINEL_12345"
        status, out = self._req(opener, "/api/account/predict", {
            "model_id": server.TEXT_MODEL_ID, "text": f"I love this! {secret_phrase}"
        }, "POST")
        self.assertEqual(status, 200)
        self.assertEqual(out["prediction"]["label"], "POSITIVE")
        self.assertEqual(out["queries_remaining"], 19)

        # Ensure raw prompt text is NOT stored in SQLite tables
        with closing(sqlite3.connect(self.db_path)) as db:
            for tbl in ("account_queries", "account_events", "operator_actions"):
                rows = db.execute(f"SELECT * FROM {tbl}").fetchall()
                self.assertNotIn(secret_phrase, str(rows))

        # Revoke model access -> 403
        self._req(opener, "/api/admin/model-access", {
            "account_id": reg["user"]["id"], "model_id": server.TEXT_MODEL_ID, "allowed": False
        }, "POST", {"Authorization": "Bearer text-operator-secret"})
        status, _ = self._req(opener, "/api/account/predict", {
            "model_id": server.TEXT_MODEL_ID, "text": "Still blocked?"
        }, "POST")
        self.assertEqual(status, 403)


if __name__ == "__main__":
    unittest.main()
