import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from modelguard_accounts import AccountStore


class AccountStoreTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.store = AccountStore(Path(self.temp.name) / "accounts.sqlite3", daily_limit=3, minute_limit=2)

    def tearDown(self):
        self.temp.cleanup()

    def test_register_login_and_expiring_session_lookup(self):
        user, token = self.store.register("Demo User", " User@Example.com ", "a-long-demo-password")
        self.assertEqual(user["email"], "user@example.com")
        self.assertEqual(self.store.get_session(token)["id"], user["id"])
        signed_in, second_token = self.store.login("USER@example.com", "a-long-demo-password")
        self.assertEqual(signed_in["id"], user["id"])
        self.store.logout(second_token)
        self.assertIsNone(self.store.get_session(second_token))

    def test_duplicate_email_and_bad_password_are_rejected(self):
        self.store.register("Demo User", "user@example.com", "a-long-demo-password")
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.store.register("Another User", "USER@example.com", "another-long-password")
        with self.assertRaisesRegex(ValueError, "incorrect"):
            self.store.login("user@example.com", "wrong-password")
        with self.assertRaisesRegex(ValueError, "10"):
            self.store.register("Demo User", "other@example.com", "short")

    def test_atomic_daily_and_minute_budgets(self):
        user, _ = self.store.register("Demo User", "user@example.com", "a-long-demo-password")
        self.assertEqual(self.store.consume_query(user["id"], "demo")[1], "allowed")
        self.assertEqual(self.store.consume_query(user["id"], "demo")[1], "allowed")
        allowed, reason, _ = self.store.consume_query(user["id"], "demo")
        self.assertFalse(allowed)
        self.assertEqual(reason, "minute_limit")

    def test_concurrent_requests_cannot_overspend_minute_budget(self):
        user, _ = self.store.register("Demo User", "race@example.com", "a-long-demo-password")
        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(lambda _: self.store.consume_query(user["id"], "demo"), range(20)))
        self.assertEqual(sum(1 for allowed, _, _ in outcomes if allowed), 2)
        self.assertTrue(all(reason == "minute_limit" for allowed, reason, _ in outcomes if not allowed))

    def test_review_hold_and_operator_can_restore_access(self):
        user, token = self.store.register("Demo User", "user@example.com", "a-long-demo-password")
        self.store.flag_review(user["id"], "repeated query pattern")
        self.assertEqual(self.store.get_session(token)["status"], "review")
        self.assertEqual(self.store.review_queue()[0]["id"], user["id"])
        self.assertTrue(self.store.set_status(user["id"], "active", "reviewed by operator"))
        self.assertIsNone(self.store.get_session(token))
        self.assertEqual(self.store.profile(user["id"])["status"], "active")
        with self.assertRaises(ValueError):
            self.store.set_status(user["id"], "banned")


if __name__ == "__main__":
    unittest.main()
