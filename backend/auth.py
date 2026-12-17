"""Account registration and opaque bearer sessions for AutoCheck.

Email ownership verification and password reset must be added before public launch.
"""
from __future__ import annotations

import hashlib
import hmac
import os
import re
import secrets
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    from .wallet import _connect, initialize_wallet_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage

PASSWORD_ITERATIONS = 310_000
SESSION_DAYS = 30
EMAIL_PATTERN = re.compile(r"^[^\s@]+@[^\s@]+\.[^\s@]+$")


def is_admin_account(account: dict[str, Any]) -> bool:
    """Authorize only the operator-configured immutable account ID."""
    trusted_account_id = os.getenv("AUTOCHECK_ADMIN_ACCOUNT_ID", "").strip()
    account_id = account.get("account_id")
    return (
        bool(trusted_account_id)
        and isinstance(account_id, str)
        and hmac.compare_digest(account_id, trusted_account_id)
    )


def initialize_auth_storage() -> None:
    initialize_wallet_storage()
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS accounts (
                account_id TEXT PRIMARY KEY,
                email TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                password_salt TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS auth_sessions (
                token_hash TEXT PRIMARY KEY,
                account_id TEXT NOT NULL REFERENCES accounts(account_id) ON DELETE CASCADE,
                expires_at TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_auth_sessions_account
                ON auth_sessions(account_id);
            """
        )


def _normalize_email(email: str) -> str:
    value = email.strip().lower()
    if len(value) > 254 or not EMAIL_PATTERN.fullmatch(value):
        raise ValueError("Укажите корректный адрес электронной почты")
    return value


def _password_digest(password: str, salt: bytes) -> str:
    return hashlib.pbkdf2_hmac(
        "sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS
    ).hex()


def _issue_session(db, account_id: str) -> dict[str, Any]:
    token = secrets.token_urlsafe(48)
    now = datetime.now(timezone.utc)
    expires = now + timedelta(days=SESSION_DAYS)
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    db.execute(
        "INSERT INTO auth_sessions (token_hash, account_id, expires_at, created_at) VALUES (?, ?, ?, ?)",
        (token_hash, account_id, expires.isoformat(), now.isoformat()),
    )
    return {"access_token": token, "token_type": "bearer", "expires_at": expires.isoformat()}


def register_account(*, email: str, password: str) -> dict[str, Any]:
    normalized_email = _normalize_email(email)
    if len(password) < 10 or len(password) > 128:
        raise ValueError("Пароль должен содержать от 10 до 128 символов")

    initialize_auth_storage()
    account_id = str(uuid.uuid4())
    salt = secrets.token_bytes(16)
    password_hash = _password_digest(password, salt)
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT 1 FROM accounts WHERE email = ? COLLATE NOCASE",
            (normalized_email,),
        ).fetchone()
        if existing:
            db.rollback()
            raise ValueError("Аккаунт с такой почтой уже существует")
        db.execute(
            "INSERT INTO accounts (account_id, email, password_hash, password_salt, created_at) VALUES (?, ?, ?, ?, ?)",
            (account_id, normalized_email, password_hash, salt.hex(), now),
        )
        session = _issue_session(db, account_id)
        db.commit()

    return {"account_id": account_id, "email": normalized_email, **session}


def login_account(*, email: str, password: str) -> dict[str, Any]:
    normalized_email = _normalize_email(email)
    initialize_auth_storage()

    with _connect() as db:
        row = db.execute(
            "SELECT account_id, email, password_hash, password_salt FROM accounts WHERE email = ? COLLATE NOCASE",
            (normalized_email,),
        ).fetchone()
        if row is None:
            # Do a dummy derivation to reduce the timing difference for unknown emails.
            _password_digest(password, bytes(16))
            raise ValueError("Неверная почта или пароль")

        actual = _password_digest(password, bytes.fromhex(row["password_salt"]))
        if not hmac.compare_digest(actual, row["password_hash"]):
            raise ValueError("Неверная почта или пароль")

        db.execute("BEGIN IMMEDIATE")
        session = _issue_session(db, row["account_id"])
        db.commit()

    return {"account_id": row["account_id"], "email": row["email"], **session}


def resolve_session(token: str) -> dict[str, str] | None:
    if not token or len(token) > 256:
        return None
    initialize_auth_storage()
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as db:
        row = db.execute(
            """
            SELECT a.account_id, a.email, s.expires_at
            FROM auth_sessions s
            JOIN accounts a ON a.account_id = s.account_id
            WHERE s.token_hash = ?
            """,
            (token_hash,),
        ).fetchone()
        if row is None:
            return None
        if row["expires_at"] <= now:
            db.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
            return None
        return {"account_id": row["account_id"], "email": row["email"]}


def revoke_session(token: str) -> None:
    if not token:
        return
    initialize_auth_storage()
    token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
    with _connect() as db:
        db.execute("DELETE FROM auth_sessions WHERE token_hash = ?", (token_hash,))
