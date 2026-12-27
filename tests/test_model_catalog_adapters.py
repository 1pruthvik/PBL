import hashlib
import json
import tempfile
import threading
import unittest
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import MagicMock
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import numpy as np

from modelguard_accounts import AccountStore
from modelguard_model_registry import MODEL_REGISTRY, get_model_spec, verify_pinned_onnx_hash
from modelguard_output_defense import OrderedProbabilityQuantizer
from modelguard_text_adapter import TextOnnxClassifierAdapter
from scripts.download_model import main as download_main
import server


class _FakeEncoded:
    ids = [0, 101, 202, 2]
    attention_mask = [1, 1, 1, 1]


class _FakeTokenizer:
    def encode(self, _text: str):
        return _FakeEncoded()


def _fake_session(logits: list[float]):
    sess = MagicMock()
    sess.run.return_value = [np.array([logits], dtype=np.float32)]
    return sess


class ModelRegistryAndAdaptersTests(unittest.TestCase):
    def test_allowlist_contains_pinned_models_and_rejects_arbitrary_repo(self):
        self.assertIn("distilbert-sst2-sentiment", MODEL_REGISTRY)
        self.assertIn("distilroberta-sentfin-onnx", MODEL_REGISTRY)
        self.assertIn("roberta-go-emotions-onnx", MODEL_REGISTRY)
        with self.assertRaises(ValueError):
            get_model_spec("some-random-user/arbitrary-repo")
        rc = download_main(["--model", "https://huggingface.co/evil/repo"])
        self.assertEqual(rc, 2)

    def test_verify_pinned_onnx_hash_rejects_tampered_file(self):
        spec = get_model_spec("distilroberta-sentfin-onnx")
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "model_int8.onnx"
            p.write_bytes(b"tampered-weights")
            with self.assertRaisesRegex(ValueError, "SHA-256 mismatch"):
                verify_pinned_onnx_hash(p, spec)

    def test_3class_sentfin_softmax_adapter_mocked(self):
        spec = get_model_spec("distilroberta-sentfin-onnx")
        adapter = TextOnnxClassifierAdapter.from_spec(Path("D:/unused"), spec)
        adapter._tokenizer = _FakeTokenizer()
        adapter._session = _fake_session([-1.0, 0.2, 3.0])
        adapter._input_names = {"input_ids", "attention_mask"}
        adapter._id2label = {0: "negative", 1: "neutral", 2: "positive"}

        out = adapter.predict("Quarterly operating profit beat analyst estimates.")
        self.assertEqual(out["post_processing"], "softmax")
        self.assertEqual(out["label"], "positive")
        self.assertEqual(len(out["probabilities"]), 3)
        self.assertAlmostEqual(sum(out["probabilities"]), 1.0, places=4)

    def test_28label_go_emotions_sigmoid_adapter_mocked_and_rejects_quantizer(self):
        spec = get_model_spec("roberta-go-emotions-onnx")
        adapter = TextOnnxClassifierAdapter.from_spec(Path("D:/unused"), spec)
        adapter._tokenizer = _FakeTokenizer()
        logits = [-3.0] * 28
        logits[17] = 2.5  # joy
        logits[15] = 1.2  # gratitude
        adapter._session = _fake_session(logits)
        adapter._input_names = {"input_ids", "attention_mask"}
        adapter._id2label = {i: f"label_{i}" for i in range(28)}
        adapter._id2label[17] = "joy"
        adapter._id2label[15] = "gratitude"

        out = adapter.predict("Thank you so much, I am thrilled!")
        self.assertEqual(out["post_processing"], "sigmoid")
        self.assertEqual(out["threshold"], 0.5)
        active_names = [item["label"] for item in out["active_labels"]]
        self.assertEqual(active_names, ["joy", "gratitude"])
        # Independent sigmoids do NOT have to sum to 1.0
        self.assertGreater(sum(out["label_scores"].values()), 1.0)
        self.assertIn("mental health", out["disclaimer"])

        with self.assertRaisesRegex(ValueError, "multi-label sigmoid"):
            adapter.predict("Hello", quantizer=OrderedProbabilityQuantizer(0.05, 16))

    def test_public_metadata_omits_local_paths(self):
        for spec in MODEL_REGISTRY.values():
            meta = spec.public_metadata(available=False)
            serialized = json.dumps(meta)
            self.assertNotIn("D:\\", serialized)
            self.assertNotIn("/var/data", serialized)
            self.assertIn("license", meta)
            self.assertIn("source_url", meta)
            self.assertIn("revision", meta)


class CatalogRouteAuthorizationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.old_store = server.ACCOUNT_STORE
        cls.old_admin_key = server.ACCOUNT_ADMIN_KEY
        server.ACCOUNT_STORE = AccountStore(Path(cls.temp.name) / "cat.sqlite3", 20, 10)
        server.ACCOUNT_ADMIN_KEY = "catalog-test-admin"
        spec = get_model_spec("distilroberta-sentfin-onnx")
        server.ACCOUNT_STORE.register_model(
            model_id=spec.model_id,
            name=spec.name,
            task=spec.task,
            description=spec.description,
            feature_names=["text"],
            examples=[spec.example_text],
            revision=spec.revision,
            license_name=spec.license,
            storage_ref=f"env://MODELGUARD_MODEL_STORE/{spec.subdir}",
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
        cls.temp.cleanup()

    def _req(self, opener, path, payload=None, method=None, headers=None):
        hdrs = dict(headers or {})
        data = None
        if payload is not None:
            data = json.dumps(payload).encode()
            hdrs.setdefault("Content-Type", "application/json")
        req = Request(self.base + path, data=data, headers=hdrs, method=method)
        try:
            with opener.open(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read())
        except HTTPError as exc:
            return exc.code, json.loads(exc.read())

    def test_catalog_enriches_metadata_and_rejects_unauthenticated_predict(self):
        opener = build_opener(HTTPCookieProcessor(CookieJar()))
        status, cat = self._req(opener, "/api/account/models")
        self.assertEqual(status, 200)
        sentfin = next(m for m in cat["models"] if m["id"] == "distilroberta-sentfin-onnx")
        self.assertEqual(sentfin["license"], "apache-2.0")
        self.assertEqual(sentfin["runtime"], "local_onnx")
        self.assertEqual(sentfin["approx_size_mb"], 85.5)
        self.assertNotIn("D:\\", json.dumps(sentfin))

        # Unauthenticated predict -> 401
        status, _ = self._req(opener, "/api/account/predict", {
            "model_id": "distilroberta-sentfin-onnx", "text": "Revenue rose 10%."
        }, "POST")
        self.assertEqual(status, 401)

        # Unallowlisted model -> 422 after sign-in
        self._req(opener, "/api/account/register", {
            "name": "Catalog User", "email": "cat@example.test", "password": "long-catalog-password"
        }, "POST")
        status, _ = self._req(opener, "/api/account/predict", {
            "model_id": "arbitrary/unallowlisted-model", "text": "hello"
        }, "POST")
        self.assertEqual(status, 422)


if __name__ == "__main__":
    unittest.main()
