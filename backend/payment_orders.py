"""Durable PayAnyWay orders and exactly-once wallet settlement."""
from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal
import secrets
from typing import Any

try:
    from .wallet import _connect, initialize_wallet_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage

REPORT_PRICE_MINOR = 18_000
APIPOINT_COST_MINOR = 4_000
AUTOCHECK_GROSS_MINOR = REPORT_PRICE_MINOR - APIPOINT_COST_MINOR


def initialize_payment_storage() -> None:
    initialize_wallet_storage()
    with _connect() as db:
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS payment_orders (
                transaction_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK (amount_minor > 0),
                currency TEXT NOT NULL DEFAULT 'RUB',
                status TEXT NOT NULL DEFAULT 'pending'
                    CHECK (status IN ('pending', 'paid', 'cancelled')),
                operation_id TEXT UNIQUE,
                created_at TEXT NOT NULL,
                paid_at TEXT
            );
            CREATE INDEX IF NOT EXISTS idx_payment_orders_account
                ON payment_orders(account_id, created_at DESC);
            CREATE TABLE IF NOT EXISTS payment_accounting (
                transaction_id TEXT PRIMARY KEY REFERENCES payment_orders(transaction_id),
                gross_minor INTEGER NOT NULL,
                antiperekup_cost_minor INTEGER NOT NULL,
                autocheck_gross_minor INTEGER NOT NULL,
                created_at TEXT NOT NULL
            );
            """
        )
        db.executescript(
            """
            CREATE TABLE IF NOT EXISTS payment_provider_costs (
                transaction_id TEXT PRIMARY KEY REFERENCES payment_orders(transaction_id),
                provider TEXT NOT NULL,
                amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
                created_at TEXT NOT NULL
            );
            """
        )


def create_payment_order(*, account_id: str) -> dict[str, Any]:
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный аккаунт")
    initialize_payment_storage()
    transaction_id = secrets.token_hex(16)
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        db.execute(
            """INSERT INTO payment_orders
               (transaction_id, account_id, amount_minor, currency, status, created_at)
               VALUES (?, ?, ?, 'RUB', 'pending', ?)""",
            (transaction_id, account_id, REPORT_PRICE_MINOR, now),
        )
    return {
        "transaction_id": transaction_id,
        "amount": "180.00",
        "currency": "RUB",
        "status": "pending",
    }


def get_payment_order(transaction_id: str) -> dict[str, Any] | None:
    initialize_payment_storage()
    with _connect() as db:
        row = db.execute(
            """SELECT transaction_id, account_id, amount_minor, currency, status,
                      operation_id
               FROM payment_orders WHERE transaction_id = ?""",
            (transaction_id,),
        ).fetchone()
    return dict(row) if row else None


def settle_payment_order(*, transaction_id: str, operation_id: str) -> dict[str, Any]:
    """Credit one check once; callback retries cannot duplicate a credit."""
    if not transaction_id or not operation_id:
        raise ValueError("Некорректные реквизиты платежа")
    initialize_payment_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        order = db.execute(
            "SELECT * FROM payment_orders WHERE transaction_id = ?",
            (transaction_id,),
        ).fetchone()
        if order is None:
            db.rollback()
            raise ValueError("Заказ не найден")
        if order["status"] == "paid":
            if order["operation_id"] != operation_id:
                db.rollback()
                raise ValueError("Заказ уже оплачен другой операцией")
            balance = db.execute(
                "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
                (order["account_id"],),
            ).fetchone()
            db.commit()
            return {"success": True, "already_paid": True,
                    "paid_checks": balance["paid_checks"] if balance else 0}
        if order["status"] != "pending":
            db.rollback()
            raise ValueError("Заказ не ожидает оплату")
        collision = db.execute(
            "SELECT transaction_id FROM payment_orders WHERE operation_id = ?",
            (operation_id,),
        ).fetchone()
        if collision:
            db.rollback()
            raise ValueError("Операция оплаты уже привязана к другому заказу")
        account = db.execute(
            "SELECT account_id FROM accounts WHERE account_id = ?",
            (order["account_id"],),
        ).fetchone()
        if account is None:
            db.rollback()
            raise ValueError("Аккаунт заказа не найден")

        db.execute(
            """UPDATE payment_orders SET status = 'paid', operation_id = ?, paid_at = ?
               WHERE transaction_id = ? AND status = 'pending'""",
            (operation_id, now, transaction_id),
        )
        db.execute(
            """INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at)
               VALUES (?, 1, 0, ?)
               ON CONFLICT(account_id) DO UPDATE SET
                 paid_checks = wallets.paid_checks + 1,
                 updated_at = excluded.updated_at""",
            (order["account_id"], now),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, description, created_at)
               VALUES (?, 'payment_purchase', 1, ?, ?)""",
            (order["account_id"], "Оплата полного отчёта AutoCheck — 180 ₽", now),
        )
        db.execute(
            """INSERT INTO payment_accounting
               (transaction_id, gross_minor, antiperekup_cost_minor,
                autocheck_gross_minor, created_at)
               VALUES (?, ?, 0, ?, ?)""",
            (transaction_id, REPORT_PRICE_MINOR, AUTOCHECK_GROSS_MINOR, now),
        )
        db.execute(
            """INSERT INTO payment_provider_costs
               (transaction_id, provider, amount_minor, created_at)
               VALUES (?, 'apipoint', ?, ?)""",
            (transaction_id, APIPOINT_COST_MINOR, now),
        )
        balance = db.execute(
            "SELECT paid_checks FROM wallets WHERE account_id = ?",
            (order["account_id"],),
        ).fetchone()["paid_checks"]
        db.commit()
    return {"success": True, "already_paid": False, "paid_checks": balance}
