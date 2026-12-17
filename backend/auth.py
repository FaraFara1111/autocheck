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
TELEGRAM_EMAIL_DOMAIN = "telegram.autocheck.invalid"


def is_admin_account(account: dict[str, Any]) -> bool:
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

            CREATE TABLE IF NOT EXISTS telegram_accounts (
                telegram_user_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL UNIQUE REFERENCES accounts(account_id) ON DELETE CASCADE,
                username TEXT,
                first_name TEXT,
                linked_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS telegram_processed_updates (
                update_id INTEGER PRIMARY KEY,
                processed_at TEXT NOT NULL,
                chat_id INTEGER,
                response_text TEXT,
                delivered_chunks INTEGER NOT NULL DEFAULT 0
            );
            """
        )
        db.execute("BEGIN IMMEDIATE")
        update_columns = {
            row["name"]
            for row in db.execute("PRAGMA table_info(telegram_processed_updates)")
        }
        if "chat_id" not in update_columns:
            db.execute("ALTER TABLE telegram_processed_updates ADD COLUMN chat_id INTEGER")
        if "response_text" not in update_columns:
            db.execute("ALTER TABLE telegram_processed_updates ADD COLUMN response_text TEXT")
        if "delivered_chunks" not in update_columns:
            db.execute("ALTER TABLE telegram_processed_updates ADD COLUMN delivered_chunks INTEGER NOT NULL DEFAULT 0")
        db.commit()


def get_or_create_telegram_account(
    *, telegram_user_id: int | str, username: str | None = None,
    first_name: str | None = None,
) -> dict[str, str]:
    """Create or retrieve the AutoCheck account bound to a Telegram user."""
    telegram_id = str(telegram_user_id).strip()
    if not telegram_id.isdigit() or len(telegram_id) > 24:
        raise ValueError("Некорректный Telegram user ID")

    initialize_auth_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT a.account_id, a.email
            FROM telegram_accounts t
            JOIN accounts a ON a.account_id = t.account_id
            WHERE t.telegram_user_id = ?
            """,
            (telegram_id,),
        ).fetchone()
        if row is None:
            account_id = str(uuid.uuid4())
            # Keep Telegram identities outside the public email namespace.
            # The account UUID makes collisions with pre-existing public accounts
            # impossible without reusing the account's own primary key.
            email = f"telegram_{telegram_id}_{account_id.replace('-', '')}@{TELEGRAM_EMAIL_DOMAIN}"
            salt = secrets.token_bytes(16)
            password = secrets.token_urlsafe(48)
            password_hash = _password_digest(password, salt)
            db.execute(
                """
                INSERT INTO accounts
                    (account_id, email, password_hash, password_salt, created_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (account_id, email, password_hash, salt.hex(), now),
            )
            db.execute(
                """
                INSERT INTO telegram_accounts
                    (telegram_user_id, account_id, username, first_name, linked_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (telegram_id, account_id, username, first_name, now),
            )
            result = {"account_id": account_id, "email": email}
        else:
            db.execute(
                """
                UPDATE telegram_accounts
                SET username = ?, first_name = ?
                WHERE telegram_user_id = ?
                """,
                (username, first_name, telegram_id),
            )
            result = {"account_id": row["account_id"], "email": row["email"]}
        db.commit()
    return result


def get_telegram_account(*, telegram_user_id: int | str) -> dict[str, str] | None:
    telegram_id = str(telegram_user_id).strip()
    if not telegram_id.isdigit() or len(telegram_id) > 24:
        return None
    initialize_auth_storage()
    with _connect() as db:
        row = db.execute(
            """
            SELECT a.account_id, a.email
            FROM telegram_accounts t
            JOIN accounts a ON a.account_id = t.account_id
            WHERE t.telegram_user_id = ?
            """,
            (telegram_id,),
        ).fetchone()
    return {"account_id": row["account_id"], "email": row["email"]} if row else None


def claim_telegram_update(*, update_id: int) -> bool:
    """Atomically claim a Telegram update to prevent duplicate paid operations."""
    if not isinstance(update_id, int) or update_id < 0:
        return False
    initialize_auth_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM telegram_processed_updates WHERE processed_at < ?",
            ((datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),),
        )
        cursor = db.execute(
            """
            INSERT OR IGNORE INTO telegram_processed_updates (update_id, processed_at)
            VALUES (?, ?)
            """,
            (update_id, now),
        )
        claimed = cursor.rowcount == 1
        db.commit()
    return claimed


def save_telegram_update_response(*, update_id: int, chat_id: int, response_text: str) -> None:
    """Persist the reply before sending it so Telegram retries can redeliver it."""
    if not isinstance(update_id, int) or update_id < 0 or not isinstance(chat_id, int):
        raise ValueError("Некорректные данные ответа Telegram")
    initialize_auth_storage()
    with _connect() as db:
        cursor = db.execute(
            """
            UPDATE telegram_processed_updates
            SET chat_id = ?,
                delivered_chunks = CASE
                    WHEN response_text IS NOT ? THEN 0
                    ELSE delivered_chunks
                END,
                response_text = ?
            WHERE update_id = ?
            """,
            (chat_id, response_text, response_text, update_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Telegram update claim is missing")


def get_telegram_update_response(*, update_id: int) -> dict[str, Any] | None:
    if not isinstance(update_id, int) or update_id < 0:
        return None
    initialize_auth_storage()
    with _connect() as db:
        row = db.execute(
            """
            SELECT chat_id, response_text
            FROM telegram_processed_updates
            WHERE update_id = ?
            """,
            (update_id,),
        ).fetchone()
    if row is None:
        return None
    if row["chat_id"] == -1:
        return {"ignored": True}
    if row["chat_id"] is None or row["response_text"] is None:
        return None
    return {"chat_id": row["chat_id"], "response_text": row["response_text"]}


def get_telegram_delivery_progress(*, update_id: int) -> int:
    if not isinstance(update_id, int) or update_id < 0:
        return 0
    initialize_auth_storage()
    with _connect() as db:
        row = db.execute(
            "SELECT delivered_chunks FROM telegram_processed_updates WHERE update_id = ?",
            (update_id,),
        ).fetchone()
    return max(0, int(row["delivered_chunks"] or 0)) if row else 0


def save_telegram_delivery_progress(*, update_id: int, delivered_chunks: int) -> None:
    if not isinstance(update_id, int) or update_id < 0 or not isinstance(delivered_chunks, int) or delivered_chunks < 0:
        raise ValueError("Некорректный прогресс доставки Telegram")
    initialize_auth_storage()
    with _connect() as db:
        cursor = db.execute(
            "UPDATE telegram_processed_updates SET delivered_chunks = MAX(delivered_chunks, ?) WHERE update_id = ?",
            (delivered_chunks, update_id),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Telegram update claim is missing")


def mark_telegram_update_ignored(*, update_id: int) -> None:
    """Persist a terminal no-op for updates intentionally ignored (e.g. photo-only)."""
    if not isinstance(update_id, int) or update_id < 0:
        raise ValueError("Некорректный Telegram update ID")
    initialize_auth_storage()
    with _connect() as db:
        cursor = db.execute(
            "UPDATE telegram_processed_updates SET chat_id = -1, response_text = '' WHERE update_id = ?",
            (update_id,),
        )
        if cursor.rowcount != 1:
            raise RuntimeError("Telegram update claim is missing")


def _normalize_email(email: str, *, allow_reserved: bool = False) -> str:
    value = email.strip().lower()
    if len(value) > 254 or not EMAIL_PATTERN.fullmatch(value):
        raise ValueError("Укажите корректный адрес электронной почты")
    if not allow_reserved and (
        value.endswith("@users.autocheck.invalid")
        or value.endswith(f"@{TELEGRAM_EMAIL_DOMAIN}")
    ):
        raise ValueError("Этот адрес электронной почты зарезервирован системой")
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
    if normalized_email.rsplit("@", 1)[-1] == TELEGRAM_EMAIL_DOMAIN:
        raise ValueError("Этот адрес электронной почты зарезервирован")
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
    # Preserve access for any legitimate account created before these internal
    # address namespaces were reserved for new registrations.
    normalized_email = _normalize_email(email, allow_reserved=True)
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
