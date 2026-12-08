"""Persistent wallet and promo-code primitives for AutoCheck.

These functions are intentionally not exposed as public API routes yet.
Connect them only after real user authentication is implemented.
"""
from __future__ import annotations

import hashlib
import os
import secrets
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

DEFAULT_DB_PATH = Path(__file__).resolve().parent / "autocheck.sqlite3"
DB_PATH = Path(os.getenv("AUTOCHECK_DB_PATH", str(DEFAULT_DB_PATH)))


def _connect() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(DB_PATH, timeout=15, isolation_level=None)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA journal_mode = WAL")
    return connection


def initialize_wallet_storage() -> None:
    """Create wallet, promo, redemption and audit tables if absent."""
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS wallets (
                account_id TEXT PRIMARY KEY,
                paid_checks INTEGER NOT NULL DEFAULT 0 CHECK (paid_checks >= 0),
                gift_checks INTEGER NOT NULL DEFAULT 0 CHECK (gift_checks >= 0),
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS promo_codes (
                code_hash TEXT PRIMARY KEY,
                label TEXT,
                gift_checks INTEGER NOT NULL CHECK (gift_checks > 0),
                max_activations INTEGER,
                activation_count INTEGER NOT NULL DEFAULT 0,
                expires_at TEXT,
                active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL,
                CHECK (max_activations IS NULL OR max_activations > 0)
            );

            CREATE TABLE IF NOT EXISTS promo_redemptions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code_hash TEXT NOT NULL REFERENCES promo_codes(code_hash),
                account_id TEXT NOT NULL,
                gift_checks INTEGER NOT NULL,
                redeemed_at TEXT NOT NULL,
                UNIQUE(code_hash, account_id)
            );

            CREATE TABLE IF NOT EXISTS money_wallets (
                account_id TEXT PRIMARY KEY,
                balance_rub INTEGER NOT NULL DEFAULT 0 CHECK (balance_rub >= 0),
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS money_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                amount_rub INTEGER NOT NULL,
                description TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_money_ledger_account
                ON money_ledger(account_id, id DESC);

            CREATE TABLE IF NOT EXISTS wallet_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                amount INTEGER NOT NULL,
                description TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_wallet_ledger_account
                ON wallet_ledger(account_id, id DESC);
            """
        )


def _normalize_code(code: str) -> str:
    normalized = "".join(code.upper().split())
    if not normalized or len(normalized) > 40:
        raise ValueError("Промокод должен содержать от 1 до 40 символов")
    return normalized


def _hash_code(code: str) -> str:
    return hashlib.sha256(_normalize_code(code).encode("utf-8")).hexdigest()


def create_promo_code(
    *,
    code: str,
    gift_checks: int,
    max_activations: int | None = None,
    expires_at: datetime | None = None,
    label: str | None = None,
) -> dict[str, Any]:
    """Create a promo code. Call only from a trusted admin workflow."""
    if gift_checks < 1:
        raise ValueError("Количество подарочных проверок должно быть больше нуля")
    if max_activations is not None and max_activations < 1:
        raise ValueError("Лимит активаций должен быть больше нуля")
    if expires_at is not None and expires_at.tzinfo is None:
        raise ValueError("Срок действия должен содержать часовой пояс")

    code_hash = _hash_code(code)
    now = datetime.now(timezone.utc).isoformat()
    expiry = expires_at.astimezone(timezone.utc).isoformat() if expires_at else None

    initialize_wallet_storage()
    with _connect() as db:
        db.execute(
            """
            INSERT INTO promo_codes
                (code_hash, label, gift_checks, max_activations, expires_at, created_at)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (code_hash, label, gift_checks, max_activations, expiry, now),
        )

    return {
        "code": _normalize_code(code),
        "gift_checks": gift_checks,
        "max_activations": max_activations,
        "expires_at": expiry,
        "label": label,
    }


def redeem_promo_code(*, account_id: str, code: str) -> dict[str, Any]:
    """Atomically redeem a promo once per account and credit gift checks.

    account_id must come from a verified authentication session, never directly
    from an untrusted request body or client-generated identifier.
    """
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный идентификатор аккаунта")

    code_hash = _hash_code(code)
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()

    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        promo = db.execute(
            "SELECT * FROM promo_codes WHERE code_hash = ?",
            (code_hash,),
        ).fetchone()

        if promo is None or not promo["active"]:
            db.rollback()
            raise ValueError("Промокод не найден или отключён")

        if promo["expires_at"] and datetime.fromisoformat(
            promo["expires_at"]
        ) <= now_dt:
            db.rollback()
            raise ValueError("Срок действия промокода истёк")

        if (
            promo["max_activations"] is not None
            and promo["activation_count"] >= promo["max_activations"]
        ):
            db.rollback()
            raise ValueError("Лимит активаций промокода исчерпан")

        already_used = db.execute(
            """
            SELECT 1 FROM promo_redemptions
            WHERE code_hash = ? AND account_id = ?
            """,
            (code_hash, account_id),
        ).fetchone()
        if already_used:
            db.rollback()
            raise ValueError("Вы уже активировали этот промокод")

        db.execute(
            """
            INSERT INTO wallets (account_id, gift_checks, updated_at)
            VALUES (?, ?, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                gift_checks = wallets.gift_checks + excluded.gift_checks,
                updated_at = excluded.updated_at
            """,
            (account_id, promo["gift_checks"], now),
        )
        db.execute(
            """
            INSERT INTO promo_redemptions
                (code_hash, account_id, gift_checks, redeemed_at)
            VALUES (?, ?, ?, ?)
            """,
            (code_hash, account_id, promo["gift_checks"], now),
        )
        db.execute(
            """
            UPDATE promo_codes
            SET activation_count = activation_count + 1
            WHERE code_hash = ?
            """,
            (code_hash,),
        )
        db.execute(
            """
            INSERT INTO wallet_ledger
                (account_id, entry_type, amount, description, created_at)
            VALUES (?, 'promo_gift', ?, ?, ?)
            """,
            (account_id, promo["gift_checks"], f"Промокод: {promo['label'] or 'подарок'}", now),
        )
        balance = db.execute(
            """
            SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?
            """,
            (account_id,),
        ).fetchone()
        db.commit()

    return {
        "success": True,
        "gifted_checks": promo["gift_checks"],
        "balance": {
            "paid_checks": balance["paid_checks"],
            "gift_checks": balance["gift_checks"],
            "total_checks": balance["paid_checks"] + balance["gift_checks"],
        },
    }


def get_wallet_balance(*, account_id: str) -> dict[str, int]:
    """Return a balance for an authenticated account."""
    initialize_wallet_storage()
    with _connect() as db:
        row = db.execute(
            "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
            (account_id,),
        ).fetchone()

    paid = row["paid_checks"] if row else 0
    gifted = row["gift_checks"] if row else 0
    return {
        "paid_checks": paid,
        "gift_checks": gifted,
        "total_checks": paid + gifted,
    }


def get_wallet_ledger(*, account_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent balance changes for an authenticated account."""
    safe_limit = max(1, min(int(limit), 100))
    initialize_wallet_storage()
    with _connect() as db:
        rows = db.execute(
            """
            SELECT entry_type, amount, description, created_at
            FROM wallet_ledger
            WHERE account_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (account_id, safe_limit),
        ).fetchall()
    return [dict(row) for row in rows]



def get_money_balance(*, account_id: str) -> dict[str, int]:
    """Return a separate RUB balance; it is not a payment-provider balance."""
    initialize_wallet_storage()
    with _connect() as db:
        row = db.execute(
            "SELECT balance_rub FROM money_wallets WHERE account_id = ?",
            (account_id,),
        ).fetchone()
    return {"balance_rub": int(row["balance_rub"]) if row else 0}


def get_money_ledger(*, account_id: str, limit: int = 50) -> list[dict[str, Any]]:
    safe_limit = max(1, min(int(limit), 100))
    initialize_wallet_storage()
    with _connect() as db:
        rows = db.execute(
            """SELECT entry_type, amount_rub, description, created_at
               FROM money_ledger WHERE account_id = ?
               ORDER BY id DESC LIMIT ?""",
            (account_id, safe_limit),
        ).fetchall()
    return [dict(row) for row in rows]


def demo_top_up_money_wallet(*, account_id: str, amount_rub: int) -> dict[str, Any]:
    """Credit demo-only funds. Never use as proof of a real payment."""
    allowed_amounts = {100, 300, 500, 1000}
    if amount_rub not in allowed_amounts:
        raise ValueError("Выберите тестовое пополнение: 100, 300, 500 или 1000 ₽")
    now = datetime.now(timezone.utc).isoformat()
    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO money_wallets (account_id, balance_rub, updated_at)
               VALUES (?, ?, ?)
               ON CONFLICT(account_id) DO UPDATE SET
                 balance_rub = money_wallets.balance_rub + excluded.balance_rub,
                 updated_at = excluded.updated_at""",
            (account_id, amount_rub, now),
        )
        db.execute(
            """INSERT INTO money_ledger
               (account_id, entry_type, amount_rub, description, created_at)
               VALUES (?, 'demo_top_up', ?, ?, ?)""",
            (account_id, amount_rub, f"ТЕСТОВОЕ пополнение (+{amount_rub} ₽)", now),
        )
        row = db.execute(
            "SELECT balance_rub FROM money_wallets WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        db.commit()
    return {"success": True, "demo": True, "balance_rub": row["balance_rub"]}
