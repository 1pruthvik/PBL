"""Local SQLite accounts, versioned migrations, Argon2id hashing, RBAC, model grants,
graduated risk state, appeals, and operator-attributed audit records.

This is a single-host prototype. It is not an identity provider or a distributed
quota service. New passwords use Argon2id; legacy scrypt hashes are transparently
re-hashed to Argon2id after a successful login. Session tokens are stored only as
SHA-256 digests. Query feature values are never persisted here.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time
import uuid
from contextlib import closing
from pathlib import Path

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

_EMAIL_RE = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")
SESSION_SECONDS = 12 * 60 * 60
VALID_ROLES = ("user", "model_owner", "admin")
VALID_STATUSES = ("active", "review", "suspended")
VALID_RISK_LEVELS = ("normal", "warn", "throttle", "review")
VALID_APPEAL_DECISIONS = ("resolved", "rejected")

_PH = PasswordHasher(time_cost=2, memory_cost=65536, parallelism=2)
_DUMMY_ARGON2_HASH = _PH.hash("modelguard-dummy-verification-secret-value")

DEFAULT_DEMO_MODELS = (
    {
        "id": "student-outcome-demo",
        "name": "Student pass example",
        "task": "classification",
        "description": "A small UCI Student Performance example. On the held-out records, it scored below always guessing pass; it is not an assessment tool.",
        "feature_names": ["age", "studytime", "failures", "absences"],
        "examples": [18, 2, 0, 4],
        "minimum": None,
        "maximum": None,
        "revision": "builtin-v1",
        "license": "MIT (repo demo)",
        "storage_ref": "builtin://local-teacher",
        "is_public_demo": 1,
    },
    {
        "id": "illustrative-price-formula",
        "name": "Sample Price Formula",
        "task": "regression",
        "description": "An illustrative arithmetic example only; it is not trained market data or financial advice.",
        "feature_names": ["open_price", "high_price", "low_price", "volume_millions"],
        "examples": [150.0, 152.0, 148.0, 50.0],
        "minimum": None,
        "maximum": None,
        "revision": "builtin-v1",
        "license": "MIT (repo demo)",
        "storage_ref": "builtin://examples/stock_price_linear.json",
        "is_public_demo": 1,
    },
)


def _utc_now() -> int:
    return int(time.time())


def _safe_user(row: sqlite3.Row) -> dict:
    keys = row.keys()
    return {
        "id": row["id"],
        "name": row["name"],
        "email": row["email"],
        "role": row["role"] if "role" in keys else "user",
        "status": row["status"],
        "review_reason": row["review_reason"],
        "risk_level": row["risk_level"] if "risk_level" in keys else "normal",
        "risk_score": round(float(row["risk_score"]), 4) if "risk_score" in keys and row["risk_score"] is not None else 0.0,
        "created_at": row["created_at"],
    }


class AccountStore:
    SCHEMA_VERSION = 3

    def __init__(self, db_path: str | Path, daily_limit: int = 40, minute_limit: int = 12):
        if daily_limit < 1 or minute_limit < 1:
            raise ValueError("account request limits must be positive")
        self.path = Path(db_path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.daily_limit = daily_limit
        self.minute_limit = minute_limit
        self._apply_migrations()

    def _connect(self) -> sqlite3.Connection:
        db = sqlite3.connect(self.path, timeout=5.0, isolation_level=None)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=5000")
        return db

    def _column_names(self, db: sqlite3.Connection, table: str) -> set[str]:
        return {row["name"] for row in db.execute(f"PRAGMA table_info({table})").fetchall()}

    def _apply_migrations(self) -> None:
        with closing(self._connect()) as db:
            db.execute("""
                CREATE TABLE IF NOT EXISTS schema_migrations (
                    version INTEGER PRIMARY KEY,
                    name TEXT NOT NULL,
                    applied_at INTEGER NOT NULL
                );
            """)
            applied = {
                int(row["version"])
                for row in db.execute("SELECT version FROM schema_migrations").fetchall()
            }

            if 1 not in applied:
                self._migrate_v1(db)
                db.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version,name,applied_at) VALUES(?,?,?)",
                    (1, "baseline_accounts_sessions_quotas_events", _utc_now()),
                )

            if 2 not in applied:
                self._migrate_v2(db)
                db.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version,name,applied_at) VALUES(?,?,?)",
                    (2, "argon2id_roles_models_grants_risk_audit_appeals", _utc_now()),
                )

            if 3 not in applied:
                self._migrate_v3(db)
                db.execute(
                    "INSERT OR IGNORE INTO schema_migrations(version,name,applied_at) VALUES(?,?,?)",
                    (3, "shared_source_query_budgets", _utc_now()),
                )

            # Always ensure default demo catalog rows exist idempotently.
            self._seed_default_models(db)

    def _migrate_v1(self, db: sqlite3.Connection) -> None:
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
        query_columns = self._column_names(db, "account_queries")
        if "input_fingerprint" in query_columns:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DROP INDEX IF EXISTS account_queries_time_idx")
            db.execute(
                "CREATE TABLE account_queries_new ("
                "id INTEGER PRIMARY KEY AUTOINCREMENT, "
                "account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE, "
                "model_id TEXT NOT NULL, "
                "created_at INTEGER NOT NULL)"
            )
            db.execute(
                "INSERT INTO account_queries_new(id,account_id,model_id,created_at) "
                "SELECT id,account_id,model_id,created_at FROM account_queries"
            )
            db.execute("DROP TABLE account_queries")
            db.execute("ALTER TABLE account_queries_new RENAME TO account_queries")
            db.execute("CREATE INDEX account_queries_time_idx ON account_queries(account_id, created_at)")
            db.execute("COMMIT")

    def _migrate_v2(self, db: sqlite3.Connection) -> None:
        cols = self._column_names(db, "accounts")
        if "password_algo" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN password_algo TEXT NOT NULL DEFAULT 'scrypt'")
        if "role" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN role TEXT NOT NULL DEFAULT 'user'")
        if "risk_level" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN risk_level TEXT NOT NULL DEFAULT 'normal'")
        if "risk_score" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN risk_score REAL NOT NULL DEFAULT 0.0")
        if "risk_updated_at" not in cols:
            db.execute("ALTER TABLE accounts ADD COLUMN risk_updated_at INTEGER")

        db.executescript("""
            CREATE TABLE IF NOT EXISTS models (
                id TEXT PRIMARY KEY,
                name TEXT NOT NULL,
                task TEXT NOT NULL,
                description TEXT NOT NULL DEFAULT '',
                feature_names_json TEXT NOT NULL,
                examples_json TEXT NOT NULL,
                minimum REAL,
                maximum REAL,
                owner_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
                revision TEXT,
                license TEXT,
                storage_ref TEXT,
                is_public_demo INTEGER NOT NULL DEFAULT 1,
                enabled INTEGER NOT NULL DEFAULT 1,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS model_access_grants (
                account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                model_id TEXT NOT NULL REFERENCES models(id) ON DELETE CASCADE,
                granted_by TEXT,
                granted_at INTEGER NOT NULL,
                revoked_at INTEGER,
                PRIMARY KEY (account_id, model_id)
            );
            CREATE INDEX IF NOT EXISTS model_grants_model_idx ON model_access_grants(model_id);
            CREATE TABLE IF NOT EXISTS operator_actions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                actor_id TEXT REFERENCES accounts(id) ON DELETE SET NULL,
                actor_label TEXT NOT NULL,
                action_type TEXT NOT NULL,
                target_account_id TEXT,
                target_model_id TEXT,
                prior_value TEXT,
                new_value TEXT,
                reason TEXT NOT NULL DEFAULT '',
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS operator_actions_target_idx ON operator_actions(target_account_id, created_at);
            CREATE TABLE IF NOT EXISTS appeal_requests (
                id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(id) ON DELETE CASCADE,
                message TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'open' CHECK(status IN ('open','resolved','rejected')),
                resolution_note TEXT,
                resolved_by TEXT,
                created_at INTEGER NOT NULL,
                resolved_at INTEGER
            );
            CREATE INDEX IF NOT EXISTS appeal_requests_account_idx ON appeal_requests(account_id, created_at);
            CREATE INDEX IF NOT EXISTS appeal_requests_status_idx ON appeal_requests(status, created_at);
        """)

    def _migrate_v3(self, db: sqlite3.Connection) -> None:
        columns = self._column_names(db, "account_queries")
        if "origin_hash" not in columns:
            db.execute("ALTER TABLE account_queries ADD COLUMN origin_hash TEXT")
        db.execute("CREATE INDEX IF NOT EXISTS account_queries_origin_time_idx ON account_queries(origin_hash, created_at)")

    def _seed_default_models(self, db: sqlite3.Connection) -> None:
        now = _utc_now()
        for model in DEFAULT_DEMO_MODELS:
            db.execute(
                """INSERT OR IGNORE INTO models(
                    id, name, task, description, feature_names_json, examples_json,
                    minimum, maximum, owner_id, revision, license, storage_ref,
                    is_public_demo, enabled, created_at
                ) VALUES (?,?,?,?,?,?,?,?,NULL,?,?,?,?,1,?)""",
                (
                    model["id"],
                    model["name"],
                    model["task"],
                    model["description"],
                    json.dumps(model["feature_names"]),
                    json.dumps(model["examples"]),
                    model["minimum"],
                    model["maximum"],
                    model["revision"],
                    model["license"],
                    model["storage_ref"],
                    model["is_public_demo"],
                    now,
                ),
            )

    def applied_migrations(self) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT version, name, applied_at FROM schema_migrations ORDER BY version"
            ).fetchall()
            return [dict(row) for row in rows]

    @staticmethod
    def _derive_scrypt(password: str, salt: bytes) -> bytes:
        return hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1, dklen=32)

    @staticmethod
    def _hash_argon2(password: str) -> bytes:
        return _PH.hash(password).encode("utf-8")

    @staticmethod
    def _new_session() -> tuple[str, str]:
        token = secrets.token_urlsafe(32)
        return token, hashlib.sha256(token.encode()).hexdigest()

    @staticmethod
    def _log_operator_action(
        db: sqlite3.Connection,
        *,
        actor_id: str | None,
        actor_label: str,
        action_type: str,
        target_account_id: str | None = None,
        target_model_id: str | None = None,
        prior_value: str | None = None,
        new_value: str | None = None,
        reason: str = "",
        created_at: int | None = None,
    ) -> None:
        db.execute(
            """INSERT INTO operator_actions(
                actor_id, actor_label, action_type, target_account_id, target_model_id,
                prior_value, new_value, reason, created_at
            ) VALUES (?,?,?,?,?,?,?,?,?)""",
            (
                actor_id,
                str(actor_label or "system")[:120],
                str(action_type)[:64],
                target_account_id,
                target_model_id,
                str(prior_value)[:120] if prior_value is not None else None,
                str(new_value)[:120] if new_value is not None else None,
                str(reason or "")[:300],
                created_at if created_at is not None else _utc_now(),
            ),
        )

    def register(self, name: object, email: object, password: object, role: str = "user") -> tuple[dict, str]:
        clean_name = " ".join(str(name or "").split())[:80]
        clean_email = str(email or "").strip().lower()
        if len(clean_name) < 2 or not _EMAIL_RE.fullmatch(clean_email) or len(clean_email) > 254:
            raise ValueError("Enter a name and a valid email address.")
        if not isinstance(password, str) or len(password) < 10 or len(password) > 200:
            raise ValueError("Password must be between 10 and 200 characters.")
        if role not in VALID_ROLES:
            raise ValueError("Invalid account role.")
        hashed = self._hash_argon2(password)
        account_id = str(uuid.uuid4())
        token, token_hash = self._new_session()
        now = _utc_now()
        try:
            with closing(self._connect()) as db:
                db.execute("BEGIN IMMEDIATE")
                db.execute(
                    "INSERT INTO accounts(id,name,email,password_salt,password_hash,password_algo,role,created_at) "
                    "VALUES(?,?,?,?,?,?,?,?)",
                    (account_id, clean_name, clean_email, b"", hashed, "argon2id", role, now),
                )
                db.execute(
                    "INSERT INTO sessions(token_hash,account_id,expires_at) VALUES(?,?,?)",
                    (token_hash, account_id, now + SESSION_SECONDS),
                )
                db.execute(
                    "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                    (account_id, now, "account_created", "Local demo account created"),
                )
                row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
                db.execute("COMMIT")
                return _safe_user(row), token
        except sqlite3.IntegrityError as exc:
            raise ValueError("An account with this email already exists.") from exc

    def _verify_password_and_maybe_rehash(self, db: sqlite3.Connection, row: sqlite3.Row, password: str) -> bool:
        candidate_pw = password[:200]
        algo = row["password_algo"] if "password_algo" in row.keys() else "scrypt"
        stored_hash = bytes(row["password_hash"]) if isinstance(row["password_hash"], (bytes, bytearray, memoryview)) else str(row["password_hash"]).encode("utf-8")

        if algo == "argon2id":
            try:
                encoded = stored_hash.decode("utf-8")
                _PH.verify(encoded, candidate_pw)
            except (VerifyMismatchError, InvalidHashError, UnicodeDecodeError):
                return False
            if _PH.check_needs_rehash(encoded):
                new_hash = self._hash_argon2(candidate_pw)
                db.execute(
                    "UPDATE accounts SET password_hash=?, password_salt=?, password_algo='argon2id' WHERE id=?",
                    (new_hash, b"", row["id"]),
                )
            return True

        # Legacy scrypt verification with transparent Argon2id upgrade on success.
        derived = self._derive_scrypt(candidate_pw, bytes(row["password_salt"]))
        if not hmac.compare_digest(derived, stored_hash):
            return False
        new_hash = self._hash_argon2(candidate_pw)
        db.execute(
            "UPDATE accounts SET password_hash=?, password_salt=?, password_algo='argon2id' WHERE id=?",
            (new_hash, b"", row["id"]),
        )
        db.execute(
            "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
            (row["id"], _utc_now(), "password_upgraded", "Password hash transparently upgraded to Argon2id"),
        )
        return True

    def login(self, email: object, password: object) -> tuple[dict, str]:
        clean_email = str(email or "").strip().lower()
        password = password if isinstance(password, str) else ""
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT * FROM accounts WHERE email=?", (clean_email,)).fetchone()
            if not row:
                try:
                    _PH.verify(_DUMMY_ARGON2_HASH, password[:200])
                except (VerifyMismatchError, InvalidHashError):
                    pass
                db.execute("ROLLBACK")
                raise ValueError("Email or password is incorrect.")
            if not self._verify_password_and_maybe_rehash(db, row, password):
                db.execute("ROLLBACK")
                raise ValueError("Email or password is incorrect.")
            token, token_hash = self._new_session()
            now = _utc_now()
            db.execute(
                "INSERT INTO sessions(token_hash,account_id,expires_at) VALUES(?,?,?)",
                (token_hash, row["id"], now + SESSION_SECONDS),
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (row["id"], now, "login", "Successful sign-in"),
            )
            fresh = db.execute("SELECT * FROM accounts WHERE id=?", (row["id"],)).fetchone()
            db.execute("COMMIT")
            return _safe_user(fresh), token

    def get_session(self, token: str | None) -> dict | None:
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode()).hexdigest()
        now = _utc_now()
        with closing(self._connect()) as db:
            row = db.execute(
                """SELECT a.* FROM sessions s JOIN accounts a ON a.id=s.account_id
                   WHERE s.token_hash=? AND s.expires_at>?""",
                (token_hash, now),
            ).fetchone()
            return _safe_user(row) if row else None

    def logout(self, token: str | None) -> None:
        if token:
            token_hash = hashlib.sha256(token.encode()).hexdigest()
            with closing(self._connect()) as db:
                db.execute("DELETE FROM sessions WHERE token_hash=?", (token_hash,))

    def revoke_all_sessions(
        self,
        account_id: str,
        *,
        actor_id: str | None = None,
        actor_label: str = "system",
        reason: str = "Sessions revoked",
    ) -> int:
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            cur = db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
            count = cur.rowcount or 0
            self._log_operator_action(
                db,
                actor_id=actor_id,
                actor_label=actor_label,
                action_type="sessions_revoked",
                target_account_id=account_id,
                new_value=str(count),
                reason=reason,
                created_at=now,
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (account_id, now, "sessions_revoked", f"{count} active session(s) revoked"),
            )
            db.execute("COMMIT")
            return count

    def list_models(self, account_id: str | None = None, include_disabled: bool = False) -> list[dict]:
        with closing(self._connect()) as db:
            where = "" if include_disabled else "WHERE m.enabled=1"
            rows = db.execute(f"SELECT m.* FROM models m {where} ORDER BY m.is_public_demo DESC, m.id ASC").fetchall()
            grants: dict[str, int | None] = {}
            if account_id:
                for grow in db.execute(
                    "SELECT model_id, revoked_at FROM model_access_grants WHERE account_id=?",
                    (account_id,),
                ).fetchall():
                    grants[grow["model_id"]] = grow["revoked_at"]
            result = []
            for row in rows:
                mid = row["id"]
                is_public = bool(row["is_public_demo"])
                if account_id is None:
                    allowed = is_public and bool(row["enabled"])
                elif mid in grants:
                    allowed = (grants[mid] is None) and bool(row["enabled"])
                else:
                    allowed = is_public and bool(row["enabled"])
                result.append({
                    "id": mid,
                    "name": row["name"],
                    "task": row["task"],
                    "description": row["description"],
                    "feature_names": json.loads(row["feature_names_json"]),
                    "examples": json.loads(row["examples_json"]),
                    "minimum": row["minimum"],
                    "maximum": row["maximum"],
                    "revision": row["revision"],
                    "license": row["license"],
                    "is_public_demo": is_public,
                    "enabled": bool(row["enabled"]),
                    "access_allowed": allowed,
                })
            return result

    def can_access_model(self, account_id: str, model_id: str) -> bool:
        with closing(self._connect()) as db:
            model = db.execute(
                "SELECT is_public_demo, enabled FROM models WHERE id=?",
                (model_id,),
            ).fetchone()
            if not model or not model["enabled"]:
                return False
            grant = db.execute(
                "SELECT revoked_at FROM model_access_grants WHERE account_id=? AND model_id=?",
                (account_id, model_id),
            ).fetchone()
            if grant is not None:
                return grant["revoked_at"] is None
            return bool(model["is_public_demo"])

    def register_model(
        self,
        *,
        model_id: str,
        name: str,
        task: str,
        description: str,
        feature_names: list[str],
        examples: list[float],
        minimum: float | None = None,
        maximum: float | None = None,
        owner_id: str | None = None,
        revision: str | None = None,
        license_name: str | None = None,
        storage_ref: str | None = None,
        is_public_demo: bool = False,
        actor_id: str | None = None,
        actor_label: str = "system",
    ) -> dict:
        clean_id = str(model_id or "").strip()
        if not re.fullmatch(r"[a-zA-Z0-9._-]{2,64}", clean_id):
            raise ValueError("model_id must be 2-64 characters of letters, numbers, '.', '_', or '-'.")
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            db.execute(
                """INSERT INTO models(
                    id, name, task, description, feature_names_json, examples_json,
                    minimum, maximum, owner_id, revision, license, storage_ref,
                    is_public_demo, enabled, created_at
                ) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,1,?)""",
                (
                    clean_id,
                    str(name).strip()[:120],
                    str(task).strip()[:48],
                    str(description or "").strip()[:300],
                    json.dumps(feature_names),
                    json.dumps(examples),
                    minimum,
                    maximum,
                    owner_id,
                    revision,
                    license_name,
                    storage_ref,
                    int(bool(is_public_demo)),
                    now,
                ),
            )
            self._log_operator_action(
                db,
                actor_id=actor_id,
                actor_label=actor_label,
                action_type="model_registered",
                target_model_id=clean_id,
                new_value=name,
                reason=f"is_public_demo={bool(is_public_demo)}",
                created_at=now,
            )
            db.execute("COMMIT")
        return next(m for m in self.list_models(include_disabled=True) if m["id"] == clean_id)

    def set_model_access(
        self,
        account_id: str,
        model_id: str,
        allowed: bool,
        *,
        actor_id: str | None = None,
        actor_label: str = "system",
        reason: str = "",
    ) -> bool:
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            acc = db.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone()
            mod = db.execute("SELECT 1 FROM models WHERE id=?", (model_id,)).fetchone()
            if not acc or not mod:
                db.execute("ROLLBACK")
                return False
            revoked_at = None if allowed else now
            db.execute(
                """INSERT INTO model_access_grants(account_id, model_id, granted_by, granted_at, revoked_at)
                   VALUES (?,?,?,?,?)
                   ON CONFLICT(account_id, model_id)
                   DO UPDATE SET granted_by=excluded.granted_by, granted_at=excluded.granted_at, revoked_at=excluded.revoked_at""",
                (account_id, model_id, actor_label[:120], now, revoked_at),
            )
            self._log_operator_action(
                db,
                actor_id=actor_id,
                actor_label=actor_label,
                action_type="model_grant_updated",
                target_account_id=account_id,
                target_model_id=model_id,
                new_value="allowed" if allowed else "revoked",
                reason=reason,
                created_at=now,
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (
                    account_id,
                    now,
                    "model_access_updated",
                    f"Model '{model_id}' access {'granted' if allowed else 'revoked'} by {actor_label[:60]}",
                ),
            )
            db.execute("COMMIT")
            return True

    def consume_query(
        self,
        account_id: str,
        model_id: str,
        effective_minute_limit: int | None = None,
        *,
        origin_id: str | None = None,
        origin_daily_limit: int | None = None,
        model_daily_limit: int | None = None,
    ) -> tuple[bool, str, int]:
        """Atomically apply rolling account and optional shared-source budgets.

        Only a SHA-256 reference to ``origin_id`` is stored; raw IP/proxy values
        are never written to the usage ledger.
        """
        now = _utc_now()
        min_cap = max(1, int(effective_minute_limit)) if effective_minute_limit is not None else self.minute_limit
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                db.execute("ROLLBACK")
                return False, "account_not_found", 0
            if row["status"] != "active":
                db.execute("ROLLBACK")
                return False, row["status"], 0
            count_24h = db.execute(
                "SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                (account_id, now - 86400),
            ).fetchone()[0]
            count_min = db.execute(
                "SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                (account_id, now - 60),
            ).fetchone()[0]
            origin_hash = hashlib.sha256(str(origin_id).encode("utf-8")).hexdigest() if origin_id else None
            model_cap = max(1, int(model_daily_limit)) if model_daily_limit is not None else None
            if model_cap is not None:
                model_count = db.execute(
                    "SELECT COUNT(*) FROM account_queries WHERE model_id=? AND created_at>?",
                    (model_id, now - 86400),
                ).fetchone()[0]
                if model_count >= model_cap:
                    db.execute("ROLLBACK")
                    return False, "model_daily_limit", 0
            origin_cap = self.daily_limit if origin_daily_limit is None else max(1, int(origin_daily_limit))
            if origin_hash:
                origin_count = db.execute(
                    "SELECT COUNT(*) FROM account_queries WHERE origin_hash=? AND created_at>?",
                    (origin_hash, now - 86400),
                ).fetchone()[0]
                if origin_count >= origin_cap:
                    db.execute("ROLLBACK")
                    return False, "origin_daily_limit", 0
            if count_24h >= self.daily_limit:
                db.execute("ROLLBACK")
                return False, "daily_limit", 0
            if count_min >= min_cap:
                db.execute("ROLLBACK")
                return False, "minute_limit", 0
            db.execute(
                "INSERT INTO account_queries(account_id,model_id,created_at,origin_hash) VALUES(?,?,?,?)",
                (account_id, model_id, now, origin_hash),
            )
            left = self.daily_limit - count_24h - 1
            db.execute("COMMIT")
            return True, "allowed", left

    def record_risk_signal(self, account_id: str, risk_level: str, risk_score: float, reason: str) -> str:
        """Record a reversible graduated risk response. Never permanently bans automatically."""
        if risk_level not in VALID_RISK_LEVELS:
            raise ValueError("Invalid risk_level")
        now = _utc_now()
        clean_reason = str(reason or "Unusual query pattern")[:180]
        score = round(float(risk_score), 4)
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT status, risk_level FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                db.execute("ROLLBACK")
                return "missing"
            if row["status"] != "active":
                db.execute("ROLLBACK")
                return row["status"]
            db.execute(
                "UPDATE accounts SET risk_level=?, risk_score=?, risk_updated_at=? WHERE id=?",
                (risk_level, score, now, account_id),
            )
            if risk_level == "review":
                db.execute(
                    "UPDATE accounts SET status='review', review_reason=? WHERE id=? AND status='active'",
                    (clean_reason, account_id),
                )
                db.execute(
                    "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                    (account_id, now, "review_required", clean_reason),
                )
            elif risk_level == "throttle" and row["risk_level"] != "throttle":
                db.execute(
                    "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                    (account_id, now, "risk_throttled", clean_reason),
                )
            elif risk_level == "warn" and row["risk_level"] == "normal":
                db.execute(
                    "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                    (account_id, now, "risk_warning", clean_reason),
                )
            db.execute("COMMIT")
            return risk_level

    def flag_review(self, account_id: str, reason: str) -> None:
        self.record_risk_signal(account_id, "review", 1.0, reason)

    def create_appeal(self, account_id: str, message: object) -> dict:
        clean_msg = " ".join(str(message or "").split())[:1000]
        if len(clean_msg) < 10:
            raise ValueError("Please write at least 10 characters explaining your review request.")
        appeal_id = str(uuid.uuid4())
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            exists = db.execute("SELECT 1 FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not exists:
                db.execute("ROLLBACK")
                raise ValueError("Account not found.")
            open_count = db.execute(
                "SELECT COUNT(*) FROM appeal_requests WHERE account_id=? AND status='open'",
                (account_id,),
            ).fetchone()[0]
            if open_count >= 3:
                db.execute("ROLLBACK")
                raise ValueError("You already have open review requests waiting for an operator.")
            db.execute(
                "INSERT INTO appeal_requests(id,account_id,message,status,created_at) VALUES(?,?,?,'open',?)",
                (appeal_id, account_id, clean_msg, now),
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (account_id, now, "appeal_submitted", "User submitted a review/appeal request"),
            )
            db.execute("COMMIT")
        return {
            "id": appeal_id,
            "account_id": account_id,
            "message": clean_msg,
            "status": "open",
            "resolution_note": None,
            "resolved_by": None,
            "created_at": now,
            "resolved_at": None,
        }

    def list_appeals(self, account_id: str | None = None, status: str | None = None, limit: int = 100) -> list[dict]:
        clauses: list[str] = []
        params: list[object] = []
        if account_id:
            clauses.append("ap.account_id=?")
            params.append(account_id)
        if status:
            clauses.append("ap.status=?")
            params.append(status)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        params.append(max(1, min(500, limit)))
        with closing(self._connect()) as db:
            rows = db.execute(
                f"""SELECT ap.*, a.name AS account_name, a.email AS account_email, a.status AS account_status
                    FROM appeal_requests ap
                    JOIN accounts a ON a.id=ap.account_id
                    {where}
                    ORDER BY ap.created_at DESC LIMIT ?""",
                tuple(params),
            ).fetchall()
            return [dict(row) for row in rows]

    def resolve_appeal(
        self,
        appeal_id: str,
        decision: str,
        *,
        resolution_note: str = "",
        actor_id: str | None = None,
        actor_label: str = "system",
        new_account_status: str | None = None,
    ) -> dict | None:
        if decision not in VALID_APPEAL_DECISIONS:
            raise ValueError("decision must be 'resolved' or 'rejected'")
        if new_account_status is not None and new_account_status not in VALID_STATUSES:
            raise ValueError("status must be active, review, or suspended")
        now = _utc_now()
        clean_note = str(resolution_note or "")[:300]
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            appeal = db.execute("SELECT * FROM appeal_requests WHERE id=?", (appeal_id,)).fetchone()
            if not appeal:
                db.execute("ROLLBACK")
                return None
            db.execute(
                """UPDATE appeal_requests
                   SET status=?, resolution_note=?, resolved_by=?, resolved_at=?
                   WHERE id=?""",
                (decision, clean_note or None, actor_label[:120], now, appeal_id),
            )
            self._log_operator_action(
                db,
                actor_id=actor_id,
                actor_label=actor_label,
                action_type="appeal_resolved",
                target_account_id=appeal["account_id"],
                prior_value=appeal["status"],
                new_value=decision,
                reason=clean_note,
                created_at=now,
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (
                    appeal["account_id"],
                    now,
                    "appeal_updated",
                    f"Review request {decision} by {actor_label[:60]}: {clean_note[:120]}",
                ),
            )
            db.execute("COMMIT")

        if new_account_status is not None:
            self.set_status(
                appeal["account_id"],
                new_account_status,
                note=clean_note or f"Appeal {decision}",
                actor_id=actor_id,
                actor_label=actor_label,
            )
        rows = self.list_appeals(account_id=appeal["account_id"], limit=50)
        return next((r for r in rows if r["id"] == appeal_id), None)

    def profile(self, account_id: str) -> dict | None:
        now = _utc_now()
        with closing(self._connect()) as db:
            row = db.execute("SELECT * FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not row:
                return None
            used = db.execute(
                "SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                (account_id, now - 86400),
            ).fetchone()[0]
            used_min = db.execute(
                "SELECT COUNT(*) FROM account_queries WHERE account_id=? AND created_at>?",
                (account_id, now - 60),
            ).fetchone()[0]
            return {
                **_safe_user(row),
                "queries_last_24h": used,
                "queries_last_minute": used_min,
                "daily_limit": self.daily_limit,
                "minute_limit": self.minute_limit,
                "queries_remaining": max(0, self.daily_limit - used),
            }

    def events(self, account_id: str, limit: int = 30) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute(
                "SELECT created_at,event_type,details FROM account_events WHERE account_id=? ORDER BY id DESC LIMIT ?",
                (account_id, max(1, min(100, limit))),
            ).fetchall()
            return [dict(row) for row in rows]

    def operator_audit(self, target_account_id: str | None = None, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            if target_account_id:
                rows = db.execute(
                    "SELECT * FROM operator_actions WHERE target_account_id=? ORDER BY id DESC LIMIT ?",
                    (target_account_id, max(1, min(500, limit))),
                ).fetchall()
            else:
                rows = db.execute(
                    "SELECT * FROM operator_actions ORDER BY id DESC LIMIT ?",
                    (max(1, min(500, limit)),),
                ).fetchall()
            return [dict(row) for row in rows]

    def review_queue(self, limit: int = 100) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT id,name,email,role,status,review_reason,risk_level,risk_score,created_at
                   FROM accounts WHERE status IN ('review','suspended') ORDER BY created_at LIMIT ?""",
                (max(1, min(500, limit)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def set_status(
        self,
        account_id: str,
        status: str,
        note: str = "",
        *,
        actor_id: str | None = None,
        actor_label: str = "system",
    ) -> bool:
        if status not in VALID_STATUSES:
            raise ValueError("status must be active, review, or suspended")
        now = _utc_now()
        clean_note = str(note or "")[:180]
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT status FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not existing:
                db.execute("ROLLBACK")
                return False
            prior_status = existing["status"]
            if status == "active":
                db.execute(
                    "UPDATE accounts SET status=?, review_reason=?, risk_level='normal', risk_score=0.0, risk_updated_at=? WHERE id=?",
                    (status, clean_note or None, now, account_id),
                )
            else:
                db.execute(
                    "UPDATE accounts SET status=?, review_reason=? WHERE id=?",
                    (status, clean_note or None, account_id),
                )
            if status in ("active", "suspended"):
                db.execute("DELETE FROM sessions WHERE account_id=?", (account_id,))
            self._log_operator_action(
                db,
                actor_id=actor_id,
                actor_label=actor_label,
                action_type="status_changed",
                target_account_id=account_id,
                prior_value=prior_status,
                new_value=status,
                reason=clean_note,
                created_at=now,
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (account_id, now, "status_changed", f"Account status set to {status} by {actor_label[:60]}: {clean_note[:100]}"),
            )
            db.execute("COMMIT")
            return True

    def set_role(
        self,
        account_id: str,
        role: str,
        *,
        actor_id: str | None = None,
        actor_label: str = "system",
        reason: str = "",
    ) -> bool:
        if role not in VALID_ROLES:
            raise ValueError("role must be user, model_owner, or admin")
        now = _utc_now()
        with closing(self._connect()) as db:
            db.execute("BEGIN IMMEDIATE")
            existing = db.execute("SELECT role FROM accounts WHERE id=?", (account_id,)).fetchone()
            if not existing:
                db.execute("ROLLBACK")
                return False
            prior_role = existing["role"]
            db.execute("UPDATE accounts SET role=? WHERE id=?", (role, account_id))
            self._log_operator_action(
                db,
                actor_id=actor_id,
                actor_label=actor_label,
                action_type="role_changed",
                target_account_id=account_id,
                prior_value=prior_role,
                new_value=role,
                reason=reason,
                created_at=now,
            )
            db.execute(
                "INSERT INTO account_events(account_id,created_at,event_type,details) VALUES(?,?,?,?)",
                (account_id, now, "role_changed", f"Role updated to {role} by {actor_label[:60]}"),
            )
            db.execute("COMMIT")
            return True

    def admin_accounts(self, limit: int = 200) -> list[dict]:
        with closing(self._connect()) as db:
            rows = db.execute(
                """SELECT id,name,email,role,status,review_reason,risk_level,risk_score,created_at
                   FROM accounts ORDER BY created_at DESC LIMIT ?""",
                (max(1, min(500, limit)),),
            ).fetchall()
            return [dict(row) for row in rows]

    def prune_expired_sessions(self) -> int:
        now = _utc_now()
        with closing(self._connect()) as db:
            cur = db.execute("DELETE FROM sessions WHERE expires_at<=?", (now,))
            return cur.rowcount or 0

    def prune_old_records(self, query_days: int = 90, event_days: int = 180) -> dict[str, int]:
        now = _utc_now()
        q_cutoff = now - max(1, int(query_days)) * 86400
        e_cutoff = now - max(1, int(event_days)) * 86400
        with closing(self._connect()) as db:
            q_del = db.execute("DELETE FROM account_queries WHERE created_at<?", (q_cutoff,)).rowcount or 0
            e_del = db.execute("DELETE FROM account_events WHERE created_at<?", (e_cutoff,)).rowcount or 0
            return {"queries_deleted": q_del, "events_deleted": e_del}
