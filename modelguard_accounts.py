"""Local SQLite accounts, expiring sessions, usage budgets, and review queue.

This is a single-host prototype. It is not an identity provider or a distributed
quota service. Passwords are scrypt-hashed; session tokens are stored only as
SHA-256 digests. Query feature values are never persisted here.
"""
from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
SESSION_SECONDS = 12 * 60 * 60


def _utc_now() -> int:
    return int(time.time())


def _utc_day_start() -> int:
    now = datetime.now(timezone.utc)
    return int(now.replace(hour=0, minute=0, second=0, microsecond=0).timestamp())


def _safe_user(row: sqlite3.Row) -> dict:
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "status": row["status"],
        "review_reason": row["review_reason"],
        "created_at": row["created_at"],
    }


class AccountStore:
    def __init__(self, db_path: str | Path, daily_limit: int = 40, minute_limit: int = 12):
        if daily_limit < 1 or minute_limit < 1:
            raise ValueError("account request limits must be positive")
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.daily_limit = daily_limit
        self.minute_limit = minute_limit
        with closing(self._connect()) as db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS accounts (
                    id TEXT PRIMARY KEY,
                    name TEXT NOT NULL,
                    email TEXT NOT NULL UNIQUE,
                    password_salt BLOB NOT NULL,
                    password_hash BLOB NOT NULL,
                    status TEXT NOT NULL DEFAULT 'active' CHECK(status IN ('active','review','suspended')),
                    review_reason TEXT,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    expires_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS sessions_account_idx ON sessions(account_id);
                CREATE TABLE IF NOT EXISTS account_queries (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    model_id TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE INDEX IF NOT EXISTS account_queries_time_idx ON account_queries(account_id, created_at);
                CREATE TABLE IF NOT EXISTS account_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                    created_at INTEGER NOT NULL,
                    event_type TEXT NOT NULL,
                    details TEXT NOT NULL DEFAULT ''
                );
                CREATE INDEX IF NOT EXISTS account_events_time_idx ON account_events(account_id, created_at);
            """)
            query_columns = {row["name"] for row in db.execute("PRAGMA table_info(account_queries)").fetchall()}
            if "input_fingerprint" in query_columns:
                # Remove an unused legacy digest column; inputs should not persist in this demo's usage ledger.
                db.execute("BEGIN IMMEDIATE")
                db.execute("DROP INDEX IF EXISTS account_queries_time_idx")
                db.execute("CREATE TABLE account_queries_new (id INTEGER PRIMARY KEY AUTOINCREMENT, account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, model_id TEXT NOT NULL, created_at INTEGER NOT NULL)")
                db.execute("INSERT INTO account_queries_new(id,account_id,model_id,created_at) SELECT id,account_id,model_id,created_at FROM account_queries")
                db.execute("DROP TABLE account_queries")
                db.execute("ALTER TABLE account_queries_new RENAME TO account_queries")
                db.execute("CREATE INDEX account_queries_time_idx ON account_queries(account_id, created_at)")
                db.execute("COMMIT")

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        return db

    @staticmethod
    def _derive(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)

    @staticmethod
    def _new_session() -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        return token, hashlib.sha256(token.encode()).hexdigest()

    def register(self, name: object, email: object, password: object) -> tuple[dict, str]:
        clean_name = " ".join(str(name or "").split())[:80]
        clean_email = str(email or "").strip().lower()
        if len(clean_name) < 2 or not _EMAIL_RE.fullmatch(clean_email) or len(clean_email) > 254:
            raise ValueError("Enter a name and a valid email address.")
        if not isinstance(password, str) or len(password) < 10 or len(password) > 200:
            raise ValueError("Password must be between 10 and 200 characters.")
        salt = secrets.token_bytes(16)
        derived = self._derive(password, salt)
        account_id = str(uuid.uuid4())
        token, token_hash = self._new_session()
        now = _utc_now()
        try:
            with closing(self._connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute("INSERT INTO accounts(id,name,email,password_salt,password_hash,created_at) VALUES(?,?,?,?,?,?)",
                           (account_id, clean_name, clean_email, salt, derived, now))
                db.execute("INSERT INTO sessions(token_hash,account_id,expires_at) VALUES(?,?,?)",
                           (token_hash, account_id, now + SESSION_SECONDS))
                db.execute("INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                           (account_id, now, "account_created", "Local demo account created"))
                row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
                db.execute("COMMIT")
                return _safe_user(row), token
        except sqlite3.IntegrityError as exc:
            raise ValueError("An account with this email already exists.") from exc

    def login(self, email: object, password: object) -> tuple[dict, str]:
        clean_email = str(email or "").strip().lower()
        password = password if isinstance(password, str) else ""
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM accounts WHERE email=?", (clean_email,)).fetchone()
            if not row:
                # Do a comparable password hash operation to reduce account-enumeration timing leaks.
                self._derive(password[:200], b"modelguard-dummy-salt")
                raise ValueError("Email or password is incorrect.")
            candidate = self._derive(password[:200], row["password_salt"])
            if not hmac.compare_digest(candidate, row["password_hash"]):
                raise ValueError("Email or password is incorrect.")
            token, token_hash = self._new_session()
            now = _utc_now()
            db.execute("INSERT INTO sessions(token_hash,account_id,expires_at) VALUES(?,?,?)",
                       (token_hash, row["id"], now + SESSION_SECONDS))
            db.execute("INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                       (row["id"], now, "login", "Successful sign-in"))
            return _safe_user(row), token

    def get_session(self, token: str | None) -> dict | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = _utc_now()
        with closing(self._connect()) as db:
            row = db.execute("""SELECT a.* FROM sessions s JOIN accounts a ON a.id=s.account_id
                               WHERE s.token_hash=? AND s.expires_at>?""", (token_hash, now)).fetchone()
            return _safe_user(row) if row else None

    def logout(self, token: str | None) -> None:
        if token:
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            with closing(self._connect()) as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))

    def consume_query(self, account_id: str, model_id: str) -> tuple[bool, str, int]:
        """Atomically apply rolling 24h and one-minute budgets."""
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                db.execute("ROLLBACK"); return False, "account_not_found", 0
            if row["status"] != "active":
                db.execute("ROLLBACK"); return False, row["status"], 0
            count_24h = db.execute("SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                                   (account_id, now - 86400)).fetchone()[0]
            count_min = db.execute("SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                                   (account_id, now - 60)).fetchone()[0]
            if count_24h >= self.daily_limit:
                db.execute("ROLLBACK"); return False, "daily_limit", 0
            if count_min >= self.minute_limit:
                db.execute("ROLLBACK"); return False, "minute_limit", 0
            db.execute("INSERT INTO account_queries(account_id,model_id,created_at) VALUES(?,?,?)",
                       (account_id, model_id, now))
            left = self.daily_limit - count_24h - 1
            db.execute("COMMIT")
            return True, "allowed", left

    def flag_review(self, account_id: str, reason: str) -> None:
        now = _utc_now()
        reason = str(reason or "Unusual query pattern")[:180]
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("UPDATE accounts SET status='review', review_reason=? WHERE id=? AND status='active'",
                       (reason, account_id))
            db.execute("INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                       (account_id, now, "review_required", reason))
            db.execute("COMMIT")

    def profile(self, account_id: str) -> dict | None:
        now = _utc_now()
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row: return None
            used = db.execute("SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                              (account_id, now-86400)).fetchone()[0]
            return {**_safe_user(row), "queries_last_24h": used, "daily_limit": self.daily_limit,
                    "queries_remaining": max(0, self.daily_limit-used)}

    def events(self, account_id: str, limit: int = 30) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT created_at,event_type,details FROM account_events WHERE account_id=? ORDER BY id DESC LIMIT ?",
                              (account_id, max(1,min(100,limit)))).fetchall()
            return [dict(row) for row in rows]

    def review_queue(self, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT id,name,email,status,review_reason,created_at FROM accounts WHERE status IN ('review','suspended') ORDER BY created_at LIMIT ?",
                              (max(1,min(500,limit)),)).fetchall()
            return [dict(row) for row in rows]

    def set_status(self, account_id: str, status: str, note: str = "") -> bool:
        if status not in ("active", "review", "suspended"):
            raise ValueError("status must be active, review, or suspended")
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not exists:
                db.execute("ROLLBACK"); return False
            db.execute("UPDATE accounts SET status=?, review_reason=? WHERE id=?",
                       (status, str(note or "")[:180] or None, account_id))
            if status == "active":
                db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
            db.execute("INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                       (account_id, now, "status_changed", f"Account status set to {status}: {str(note or '')[:120]}"))
            db.execute("COMMIT")
            return True

    def admin_accounts(self, limit: int = 200) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute("SELECT id,name,email,status,review_reason,created_at FROM accounts ORDER BY created_at DESC LIMIT ?",
                              (max(1,min(500,limit)),)).fetchall()
            return [dict(row) for row in rows]
