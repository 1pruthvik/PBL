"""Persistent reversible API-client holds with keyed references and audit events."""
from __future__ import annotations

import hashlib
import hmac
import json
import sqlite3
import threading
import time
from pathlib import Path
from typing import Any, Iterable


class GuardReviewStore:
    def __init__(self, path: str | Path, key: bytes):
        if not isinstance(key, bytes) or len(key) < 32:
            raise ValueError("review-store digest key must contain at least 32 bytes")
        self.key = key
        self._db = sqlite3.connect(str(path), check_same_thread=False)
        self._db.row_factory = sqlite3.Row
        self._lock = threading.RLock()
        with self._db:
            self._db.execute("PRAGMA busy_timeout=5000")
            self._db.execute('''CREATE TABLE IF NOT EXISTS guard_holds (
                client_ref TEXT PRIMARY KEY, model_id TEXT NOT NULL, reason TEXT NOT NULL,
                created REAL NOT NULL, expires REAL NOT NULL, status TEXT NOT NULL,
                monitor_refs TEXT NOT NULL, reviewed_by TEXT, reviewed_at REAL, released_by TEXT,
                released_at REAL, release_note TEXT)''')
            self._db.execute('''CREATE TABLE IF NOT EXISTS guard_audit (
                id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, client_ref TEXT NOT NULL,
                model_id TEXT NOT NULL, action TEXT NOT NULL, actor TEXT NOT NULL, note TEXT NOT NULL)''')

    def client_ref(self, client: str) -> str:
        return hmac.new(self.key, b"ModelGuard-guard-review-v1:" + client.encode("utf-8"), hashlib.sha256).hexdigest()[:32]

    def _audit(self, client_ref: str, model_id: str, action: str, actor: str, note: str, now: float) -> None:
        self._db.execute("INSERT INTO guard_audit(at,client_ref,model_id,action,actor,note) VALUES(?,?,?,?,?,?)",
                         (now, client_ref, model_id, action, actor[:120], note[:500]))

    def create_hold(self, client: str, model_id: str, reason: str, *, expires_seconds: int,
                    monitor_refs: Iterable[dict[str, str]], actor: str = "automatic detector", now: float | None = None) -> dict[str, Any]:
        if not 60 <= int(expires_seconds) <= 86400:
            raise ValueError("hold expiry must be from 60 to 86400 seconds")
        if not model_id:
            raise ValueError("model_id is required")
        current = time.time() if now is None else float(now)
        ref = self.client_ref(client)
        refs_by_key = {(str(value.get("model_id", "")), str(value.get("digest", ""))): None
                       for value in monitor_refs if value.get("model_id") and value.get("digest")}
        refs = [{"model_id": model_id, "digest": digest} for model_id, digest in sorted(refs_by_key)]
        encoded_refs = json.dumps(refs, separators=(",", ":"))
        with self._lock, self._db:
            existing = self._db.execute("SELECT status, expires FROM guard_holds WHERE client_ref=?", (ref,)).fetchone()
            if existing is not None and existing["status"] == "held" and existing["expires"] > current:
                return self._public(self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (ref,)).fetchone())
            self._db.execute("INSERT INTO guard_holds(client_ref,model_id,reason,created,expires,status,monitor_refs) "
                             "VALUES(?,?,?,?,?,'held',?) ON CONFLICT(client_ref) DO UPDATE SET "
                             "model_id=excluded.model_id,reason=excluded.reason,created=excluded.created,"
                             "expires=excluded.expires,status='held',monitor_refs=excluded.monitor_refs,"
                             "reviewed_by=NULL,reviewed_at=NULL,released_by=NULL,released_at=NULL,release_note=NULL",
                             (ref, model_id, reason[:500], current, current + int(expires_seconds), encoded_refs))
            self._audit(ref, model_id, "hold_created", actor, reason, current)
            return self._public(self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (ref,)).fetchone())

    def active_hold(self, client: str, *, now: float | None = None) -> tuple[dict[str, Any] | None, list[dict[str, str]]]: 
        current = time.time() if now is None else float(now)
        ref = self.client_ref(client)
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (ref,)).fetchone()
            if row is None or row["status"] != "held":
                return None, []
            if row["expires"] > current:
                return self._public(row), []
            refs = json.loads(row["monitor_refs"])
            self._db.execute("UPDATE guard_holds SET status='expired' WHERE client_ref=?", (ref,))
            self._audit(ref, row["model_id"], "hold_expired", "system", "automatic expiry", current)
            return None, refs

    def list_holds(self, *, include_resolved: bool = False, now: float | None = None) -> list[dict[str, Any]]:
        current = time.time() if now is None else float(now)
        with self._lock, self._db:
            expired = self._db.execute("SELECT * FROM guard_holds WHERE status='held' AND expires<=?", (current,)).fetchall()
            for row in expired:
                self._db.execute("UPDATE guard_holds SET status='expired' WHERE client_ref=?", (row["client_ref"],))
                self._audit(row["client_ref"], row["model_id"], "hold_expired", "system", "automatic expiry", current)
            query = "SELECT * FROM guard_holds" + ("" if include_resolved else " WHERE status='held'") + " ORDER BY created DESC"
            return [self._public(row) for row in self._db.execute(query).fetchall()]

    def operator_action(self, client_ref: str, action: str, actor: str, note: str = "", *, now: float | None = None) -> tuple[dict[str, Any] | None, list[dict[str, str]]]: 
        if action not in {"review", "unblock"}:
            raise ValueError("action must be review or unblock")
        current = time.time() if now is None else float(now)
        with self._lock, self._db:
            row = self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (client_ref,)).fetchone()
            if row is None:
                return None, []
            if row["status"] == "held" and row["expires"] <= current:
                self._db.execute("UPDATE guard_holds SET status='expired' WHERE client_ref=?", (client_ref,))
                self._audit(client_ref, row["model_id"], "hold_expired", "system", "automatic expiry", current)
                return self._public(self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (client_ref,)).fetchone()), json.loads(row["monitor_refs"])
            if action == "review":
                self._db.execute("UPDATE guard_holds SET reviewed_by=?,reviewed_at=? WHERE client_ref=?",
                                 (actor[:120], current, client_ref))
                self._audit(client_ref, row["model_id"], "operator_reviewed", actor, note, current)
                return self._public(self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (client_ref,)).fetchone()), []
            self._db.execute("UPDATE guard_holds SET status='unblocked',released_by=?,released_at=?,release_note=? WHERE client_ref=?",
                             (actor[:120], current, note[:500], client_ref))
            self._audit(client_ref, row["model_id"], "operator_unblocked", actor, note, current)
            return self._public(self._db.execute("SELECT * FROM guard_holds WHERE client_ref=?", (client_ref,)).fetchone()), json.loads(row["monitor_refs"])

    def audit_entries(self, limit: int = 100) -> list[dict[str, Any]]:
        bounded = min(1000, max(1, int(limit)))
        with self._lock:
            return [dict(row) for row in self._db.execute(
                "SELECT id,at,client_ref,model_id,action,actor,note FROM guard_audit ORDER BY id DESC LIMIT ?",
                (bounded,)).fetchall()]

    @staticmethod
    def _public(row: sqlite3.Row) -> dict[str, Any]:
        return {key: row[key] for key in (
            "client_ref", "model_id", "reason", "created", "expires", "status",
            "reviewed_by", "reviewed_at", "released_by", "released_at", "release_note")}
