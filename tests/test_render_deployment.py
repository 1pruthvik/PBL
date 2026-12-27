import os
import subprocess
import sys
import threading
import unittest
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

import server

ROOT = Path(__file__).resolve().parent.parent


class RenderDeploymentHardeningTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.httpd = ThreadingHTTPServer(("127.0.0.1", 0), server.Handler)
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()
        cls.base = f"http://127.0.0.1:{cls.httpd.server_port}"

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()
        cls.httpd.server_close()
        cls.thread.join(timeout=2)

    def _status(self, path: str) -> int:
        try:
            with urlopen(self.base + path, timeout=5) as resp:
                return resp.status
        except HTTPError as exc:
            return exc.code

    def test_static_allowlist_blocks_sensitive_files_and_serves_portal(self):
        for allowed in (
            "/",
            "/index.html",
            "/account.html",
            "/protection.html",
            "/models.html",
            "/help.html",
            "/accounts.js",
            "/copy-test.js",
            "/home.js",
            "/styles.css",
            "/site-nav.js",
            "/static-assets/fonts/atkinson-hyperlegible-next-400.woff2",
            "/static-assets/fonts/atkinson-hyperlegible-next-700.woff2",
            "/docs/research_notes.md",
            "/docs/http-extraction-evaluation.md",
            "/docs/model-fingerprinting.md",
            "/examples/stock_price_linear.json",
            "/examples/stock_price_linear_parity.json",
        ):
            self.assertEqual(self._status(allowed), 200, f"Expected 200 for {allowed}")
        for blocked in (
            "/server.py",
            "/modelguard_accounts.py",
            "/instance/accounts.sqlite3",
            "/.env",
            "/.env.example",
            "/.gitignore",
            "/requirements.txt",
            "/render.yaml",
            "/tests/test_render_deployment.py",
            "/docs/PROJECT_CONTEXT.md",
        ):
            self.assertEqual(self._status(blocked), 404, f"Expected 404 for {blocked}")

    def test_production_env_fails_closed_without_required_security_settings(self):
        base_env = {k: v for k, v in os.environ.items() if not k.startswith("MODELGUARD_")}
        base_env["MODELGUARD_ENV"] = "production"

        cases = [
            {**base_env, "MODELGUARD_COOKIE_SECURE": "false", "MODELGUARD_API_KEY": "a", "MODELGUARD_ADMIN_KEY": "b"},
            {**base_env, "MODELGUARD_COOKIE_SECURE": "true", "MODELGUARD_API_KEY": "", "MODELGUARD_ADMIN_KEY": "b"},
            {**base_env, "MODELGUARD_COOKIE_SECURE": "true", "MODELGUARD_API_KEY": "a", "MODELGUARD_ADMIN_KEY": ""},
            {**base_env, "MODELGUARD_COOKIE_SECURE": "true", "MODELGUARD_API_KEY": "a", "MODELGUARD_ADMIN_KEY": "b", "MODELGUARD_LOG_FEATURES": "true"},
        ]
        for env in cases:
            proc = subprocess.run(
                [sys.executable, "-c", "import server"],
                cwd=str(ROOT),
                env=env,
                capture_output=True,
                text=True,
                timeout=15,
            )
            self.assertNotEqual(proc.returncode, 0, f"Expected production config failure for {env}")

    def test_cross_account_defaults_off_and_render_blueprint_is_safe(self):
        self.assertFalse(server.TEXT_CROSS_ACCOUNT)
        blueprint = (ROOT / "render.yaml").read_text(encoding="utf-8")
        self.assertIn("healthCheckPath: /api/health", blueprint)
        self.assertIn("MODELGUARD_ENV", blueprint)
        self.assertIn("MODELGUARD_COOKIE_SECURE", blueprint)
        self.assertIn('value: "false"', blueprint)
        self.assertIn("mountPath: /var/data", blueprint)
        self.assertIn("MODELGUARD_DB_PATH", blueprint)
        self.assertIn("MODELGUARD_MODEL_STORE", blueprint)
        self.assertIn("generateValue: true", blueprint)

    def test_download_script_verify_only_if_weights_present(self):
        if not server.TEXT_ADAPTER.is_available:
            self.skipTest("External model store not present in this environment")
        proc = subprocess.run(
            [sys.executable, "scripts/download_model.py", "--verify-only", "--store", str(server.MODEL_STORE_PATH)],
            cwd=str(ROOT),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("verified", proc.stdout)


if __name__ == "__main__":
    unittest.main()
