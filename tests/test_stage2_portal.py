import hashlib
import json
import secrets
import sqlite3
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from http.cookiejar import CookieJar
from http.server import ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import HTTPCookieProcessor, Request, build_opener

import server
from modelguard_accounts import AccountStore


class Stage2AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "stage2.sqlite3"
        self.store = AccountStore(self.db_path, daily_limit=20, minute_limit=10)

    def tearDown(self):
        self.temp.cleanup()

    def test_versioned_migrations_and_v1_upgrade(self):
        versions = [m["version"] for m in self.store.applied_migrations()]
        self.assertEqual(versions, [1, 2, 3])

        # Build a legacy v1 SQLite database with a scrypt-hashed account
        legacy_path = Path(self.temp.name) / "legacy_v1.sqlite3"
        salt = secrets.token_bytes(16)
        pw = "legacy-scrypt-password-123"
        scrypt_hash = hashlib.scrypt(pw.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)
        with closing(sqlite3.connect(legacy_path)) as db:
            db.executescript("""
                CREATE TABLE accounts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','review','suspended')),
                    review_reason TEXT,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE sessions (
                    token_hash TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE TABLE account_queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    model_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE account_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    created_at INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT ''
                );
            """)
            db.execute(
                "INSERT INTO accounts(id,name,email,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                ("legacy-1", "Legacy User", "legacy@example.test", salt, scrypt_hash, 1700000000),
            )
            db.commit()

        upgraded = AccountStore(legacy_path, daily_limit=20, minute_limit=10)
        self.assertEqual([m["version"] for m in upgraded.applied_migrations()], [1, 2, 3])
        # Verify successful login transparently re-hashes to Argon2id
        user, _ = upgraded.login("legacy@example.test", pw)
        self.assertEqual(user["id"], "legacy-1")
        with closing(sqlite3.connect(legacy_path)) as db:
            algo, stored_hash = db.execute(
                "SELECT password_algo, password_hash FROM accounts WHERE id='legacy-1'"
            ).fetchone()
        self.assertEqual(algo, "argon2id")
        self.assertTrue(bytes(stored_hash).startswith(b"$argon2id$"))

    def test_argon2id_used_for_new_users_and_never_disclosed(self):
        user, _ = self.store.register("New User", "argon@example.test", "super-strong-password")
        for secret_field in ("password_hash", "password_salt", "password_algo"):
            self.assertNotIn(secret_field, user)
            self.assertNotIn(secret_field, self.store.profile(user["id"]))
        with closing(sqlite3.connect(self.db_path)) as db:
            algo, stored_hash = db.execute(
                "SELECT password_algo, password_hash FROM accounts WHERE id=?", (user["id"],)
            ).fetchone()
        self.assertEqual(algo, "argon2id")
        self.assertTrue(bytes(stored_hash).startswith(b"$argon2id$"))

    def test_suspend_revokes_sessions_and_logs_operator_audit(self):
        admin, _ = self.store.register("Admin User", "admin@example.test", "admin-password-123", role="admin")
        user, token = self.store.register("Target User", "target@example.test", "target-password-123")
        self.assertIsNotNone(self.store.get_session(token))
        self.assertTrue(
            self.store.set_status(
                user["id"],
                "suspended",
                note="Confirmed abuse in test",
                actor_id=admin["id"],
                actor_label="admin@example.test (admin)",
            )
        )
        self.assertIsNone(self.store.get_session(token))
        audit = self.store.operator_audit(target_account_id=user["id"])
        self.assertEqual(audit[0]["actor_id"], admin["id"])
        self.assertEqual(audit[0]["actor_label"], "admin@example.test (admin)")
        self.assertEqual(audit[0]["prior_value"], "active")
        self.assertEqual(audit[0]["new_value"], "suspended")

    def test_graduated_risk_and_appeal_resolution(self):
        user, _ = self.store.register("Flagged User", "flag@example.test", "flagged-password-123")
        self.store.record_risk_signal(user["id"], "warn", 0.40, "mild pattern")
        self.assertEqual(self.store.profile(user["id"])["status"], "active")
        self.assertEqual(self.store.profile(user["id"])["risk_level"], "warn")

        self.store.record_risk_signal(user["id"], "throttle", 0.55, "moderate pattern")
        self.assertEqual(self.store.profile(user["id"])["status"], "active")
        self.assertEqual(self.store.profile(user["id"])["risk_level"], "throttle")
        self.assertEqual(self.store.consume_query(user["id"], "student-outcome-demo", effective_minute_limit=1)[1], "allowed")
        self.assertEqual(self.store.consume_query(user["id"], "student-outcome-demo", effective_minute_limit=1)[1], "minute_limit")

        self.store.record_risk_signal(user["id"], "review", 0.70, "high clustering")
        self.assertEqual(self.store.profile(user["id"])["status"], "review")

        appeal = self.store.create_appeal(user["id"], "I was running repeated classroom test cases.")
        resolved = self.store.resolve_appeal(
            appeal["id"],
            "resolved",
            resolution_note="Verified classroom use",
            actor_label="admin_key_operator",
            new_account_status="active",
        )
        self.assertEqual(resolved["status"], "resolved")
        self.assertEqual(self.store.profile(user["id"])["status"], "active")
        self.assertEqual(self.store.profile(user["id"])["risk_level"], "normal")

    def test_model_catalog_and_per_account_grants(self):
        user, _ = self.store.register("Grant User", "grant@example.test", "grant-password-123")
        self.assertTrue(self.store.can_access_model(user["id"], "student-outcome-demo"))
        self.assertTrue(
            self.store.set_model_access(
                user["id"], "student-outcome-demo", False,
                actor_label="owner@example.test (model_owner)", reason="test revoke",
            )
        )
        self.assertFalse(self.store.can_access_model(user["id"], "student-outcome-demo"))
        models = {m["id"]: m for m in self.store.list_models(account_id=user["id"])}
        self.assertFalse(models["student-outcome-demo"]["access_allowed"])

        # Non-public model requires an explicit grant
        self.store.register_model(
            model_id="private-demo",
            name="Private Demo",
            task="classification",
            description="Test non-public model",
            feature_names=["a"],
            examples=[0.5],
            is_public_demo=False,
        )
        self.assertFalse(self.store.can_access_model(user["id"], "private-demo"))
        self.store.set_model_access(user["id"], "private-demo", True, actor_label="admin_key_operator")
        self.assertTrue(self.store.can_access_model(user["id"], "private-demo"))

    def test_retention_pruning(self):
        user, _ = self.store.register("Prune User", "prune@example.test", "prune-password-123")
        self.store.consume_query(user["id"], "student-outcome-demo")
        with closing(sqlite3.connect(self.db_path)) as db:
            db.execute("UPDATE account_queries SET created_at=1000")
            db.execute("UPDATE sessions SET expires_at=1000")
            db.commit()
        self.assertGreaterEqual(self.store.prune_expired_sessions(), 1)
        result = self.store.prune_old_records(query_days=1, event_days=180)
        self.assertEqual(result["queries_deleted"], 1)


class Stage2PortalApiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory()
        cls.old_store = server.ACCOUNT_STORE
        cls.old_admin_key = server.ACCOUNT_ADMIN_KEY
        cls.old_daily = server.ACCOUNT_DAILY_QUERY_LIMIT
        cls.old_minute = server.ACCOUNT_MINUTE_QUERY_LIMIT
        server.ACCOUNT_DAILY_QUERY_LIMIT = 50
        server.ACCOUNT_MINUTE_QUERY_LIMIT = 20
        server.ACCOUNT_STORE = AccountStore(Path(cls.temp.name) / "stage2_api.sqlite3", 50, 20)
        server.ACCOUNT_ADMIN_KEY = "stage2-operator-secret"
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

    def _client(self):
        return build_opener(HTTPCookieProcessor(CookieJar()))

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

    def test_rbac_enforcement_and_model_owner_scope(self):
        admin_op = self._client()
        owner_op = self._client()
        user_op = self._client()

        _, admin_data = self._req(admin_op, "/api/account/register", {"name": "Admin", "email": "adm@example.test", "password": "long-admin-password"}, "POST")
        _, owner_data = self._req(owner_op, "/api/account/register", {"name": "Owner", "email": "own@example.test", "password": "long-owner-password"}, "POST")
        _, user_data = self._req(user_op, "/api/account/register", {"name": "User", "email": "usr@example.test", "password": "long-user-password"}, "POST")

        # Promote roles via bearer operator key
        auth_key = {"Authorization": "Bearer stage2-operator-secret"}
        self.assertEqual(self._req(self._client(), "/api/admin/account-role", {"account_id": admin_data["user"]["id"], "role": "admin"}, "POST", auth_key)[0], 200)
        self.assertEqual(self._req(self._client(), "/api/admin/account-role", {"account_id": owner_data["user"]["id"], "role": "model_owner"}, "POST", auth_key)[0], 200)

        # Unauthenticated operator call -> 401
        self.assertEqual(self._req(self._client(), "/api/admin/accounts")[0], 401)
        # Regular user -> 403
        self.assertEqual(self._req(user_op, "/api/admin/accounts")[0], 403)
        self.assertEqual(self._req(user_op, "/api/admin/models")[0], 403)

        # model_owner can manage model access, not accounts
        self.assertEqual(self._req(owner_op, "/api/admin/models")[0], 200)
        self.assertEqual(self._req(owner_op, "/api/admin/accounts")[0], 403)
        status, grant_res = self._req(owner_op, "/api/admin/model-access", {
            "account_id": user_data["user"]["id"], "model_id": "student-outcome-demo", "allowed": False, "reason": "temp revoke"
        }, "POST")
        self.assertEqual(status, 200)
        self.assertIn("own@example.test", grant_res["actor"])

        # User can no longer call revoked demo model
        status, denied = self._req(user_op, "/api/account/predict", {
            "model_id": "student-outcome-demo", "features": [0.5, 0.5, 0.5, 0.5]
        }, "POST")
        self.assertEqual(status, 403)

        # Admin session works without bearer key and records attribution
        self.assertEqual(self._req(admin_op, "/api/admin/accounts")[0], 200)
        status, audit = self._req(admin_op, "/api/admin/audit")
        self.assertEqual(status, 200)
        self.assertTrue(any("own@example.test" in e["actor_label"] for e in audit["events"]))

    def test_appeal_submission_and_operator_resolution_api(self):
        user_op = self._client()
        _, u = self._req(user_op, "/api/account/register", {"name": "Appeal User", "email": "appeal@example.test", "password": "long-appeal-password"}, "POST")
        auth_key = {"Authorization": "Bearer stage2-operator-secret"}
        self._req(self._client(), "/api/admin/account-status", {"account_id": u["user"]["id"], "status": "review", "note": "Check needed"}, "POST", auth_key)

        status, created = self._req(user_op, "/api/account/appeal", {"message": "I am testing normal benign examples for class."}, "POST")
        self.assertEqual(status, 201)
        appeal_id = created["appeal"]["id"]

        status, mine = self._req(user_op, "/api/account/appeals")
        self.assertEqual(status, 200)
        self.assertEqual(mine["appeals"][0]["id"], appeal_id)

        status, resolved = self._req(self._client(), "/api/admin/appeals/resolve", {
            "appeal_id": appeal_id, "decision": "resolved", "resolution_note": "Restored after review", "new_account_status": "active"
        }, "POST", auth_key)
        self.assertEqual(status, 200)
        self.assertEqual(resolved["appeal"]["status"], "resolved")


if __name__ == "__main__":
    unittest.main()
