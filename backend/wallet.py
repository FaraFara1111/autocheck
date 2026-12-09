"""Persistent wallet, loyalty pricing and promo-code primitives for AutoCheck.

Paid report reservations/finalization/refunds are internal server-side operations.
Reserve before calling the provider, finalize only after a successful full report,
and refund on provider or report-assembly failure.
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
                balance_rub INTEGER NOT NULL DEFAULT 0 CHECK (balance_rub >= 0),
                paid_report_count INTEGER NOT NULL DEFAULT 0 CHECK (paid_report_count >= 0),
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

            CREATE TABLE IF NOT EXISTS wallet_ledger (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                entry_type TEXT NOT NULL,
                amount INTEGER NOT NULL,
                amount_rub INTEGER NOT NULL DEFAULT 0,
                description TEXT NOT NULL,
                created_at TEXT NOT NULL
            );

            CREATE INDEX IF NOT EXISTS idx_wallet_ledger_account
                ON wallet_ledger(account_id, id DESC);

            CREATE TABLE IF NOT EXISTS wallet_report_charges (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                report_id TEXT NOT NULL,
                source TEXT NOT NULL,
                charged_rub INTEGER NOT NULL DEFAULT 0,
                report_number INTEGER,
                status TEXT NOT NULL DEFAULT 'completed',
                created_at TEXT NOT NULL,
                UNIQUE(account_id, report_id)
            );

            CREATE TABLE IF NOT EXISTS wallet_test_topups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                account_id TEXT NOT NULL,
                request_id TEXT NOT NULL,
                amount_rub INTEGER NOT NULL CHECK (amount_rub > 0),
                created_at TEXT NOT NULL,
                UNIQUE(account_id, request_id)
            );
            """
        )
        # Safe, additive migrations for databases created by earlier app versions.
        wallet_columns = {row[1] for row in db.execute("PRAGMA table_info(wallets)")}
        if "balance_rub" not in wallet_columns:
            db.execute("ALTER TABLE wallets ADD COLUMN balance_rub INTEGER NOT NULL DEFAULT 0")
        if "paid_report_count" not in wallet_columns:
            db.execute("ALTER TABLE wallets ADD COLUMN paid_report_count INTEGER NOT NULL DEFAULT 0")
        ledger_columns = {row[1] for row in db.execute("PRAGMA table_info(wallet_ledger)")}
        if "amount_rub" not in ledger_columns:
            db.execute("ALTER TABLE wallet_ledger ADD COLUMN amount_rub INTEGER NOT NULL DEFAULT 0")
        charge_columns = {row[1] for row in db.execute("PRAGMA table_info(wallet_report_charges)")}
        if "report_number" not in charge_columns:
            db.execute("ALTER TABLE wallet_report_charges ADD COLUMN report_number INTEGER")
        if "status" not in charge_columns:
            db.execute("ALTER TABLE wallet_report_charges ADD COLUMN status TEXT NOT NULL DEFAULT 'completed'")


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


REPORT_PRICE_TIERS: tuple[dict[str, Any], ...] = (
    {"from_report": 1, "to_report": 1, "price_rub": 200, "tier": "Новый клиент"},
    {"from_report": 2, "to_report": 4, "price_rub": 180, "tier": "Постоянный клиент"},
    {"from_report": 5, "to_report": 9, "price_rub": 170, "tier": "Постоянный клиент"},
    {"from_report": 10, "to_report": 19, "price_rub": 160, "tier": "Постоянный клиент"},
    {"from_report": 20, "to_report": None, "price_rub": 150, "tier": "VIP-клиент"},
)


def get_report_price_table() -> list[dict[str, Any]]:
    """Return a copy of the authoritative loyalty price table."""
    return [dict(tier) for tier in REPORT_PRICE_TIERS]


def get_report_price(successful_paid_reports: int) -> dict[str, Any]:
    """Price the next paid report using the customer's lifetime paid-report count."""
    count = max(0, int(successful_paid_reports))
    report_number = count + 1
    selected = next(
        tier for tier in REPORT_PRICE_TIERS
        if report_number >= tier["from_report"]
        and (tier["to_report"] is None or report_number <= tier["to_report"])
    )
    price = selected["price_rub"]
    return {
        "successful_paid_reports": count,
        "next_report_number": report_number,
        "next_report_price_rub": price,
        "tier": selected["tier"],
        "discount_rub": 200 - price,
    }


def get_wallet_balance(*, account_id: str) -> dict[str, Any]:
    """Return ruble balance, legacy check credits and the customer's current tariff."""
    initialize_wallet_storage()
    with _connect() as db:
        row = db.execute(
            """SELECT paid_checks, gift_checks, balance_rub, paid_report_count
               FROM wallets WHERE account_id = ?""",
            (account_id,),
        ).fetchone()

    paid = row["paid_checks"] if row else 0
    gifted = row["gift_checks"] if row else 0
    rubles = row["balance_rub"] if row else 0
    report_count = row["paid_report_count"] if row else 0
    return {
        "paid_checks": paid,
        "gift_checks": gifted,
        "total_checks": paid + gifted,
        "balance_rub": rubles,
        **get_report_price(report_count),
    }


def reserve_report_charge(*, account_id: str, report_id: str) -> dict[str, Any]:
    """Reserve one available check or the current ruble price before requesting a paid report.

    Only one paid report may be in flight per account. This keeps loyalty pricing
    deterministic and prevents multiple concurrent requests from reserving the
    same tier. The backend must finalize on provider success or refund on failure.
    """
    clean_report_id = str(report_id).strip()
    if not clean_report_id or len(clean_report_id) > 160:
        raise ValueError("Некорректный идентификатор отчёта")
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    stale_before = (now_dt - timedelta(minutes=15)).isoformat()
    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        stale_reservations = db.execute(
            """SELECT report_id, source, charged_rub FROM wallet_report_charges
               WHERE account_id=? AND status='reserved' AND created_at < ?""",
            (account_id, stale_before),
        ).fetchall()
        for stale in stale_reservations:
            if stale["source"] == "gift_check":
                db.execute(
                    "UPDATE wallets SET gift_checks=gift_checks+1, updated_at=? WHERE account_id=?",
                    (now, account_id),
                )
                ledger_amount, ledger_rub, entry_type = 1, 0, "gift_report_refunded"
            elif stale["source"] == "prepaid_check":
                db.execute(
                    "UPDATE wallets SET paid_checks=paid_checks+1, updated_at=? WHERE account_id=?",
                    (now, account_id),
                )
                ledger_amount, ledger_rub, entry_type = 1, 0, "prepaid_report_refunded"
            else:
                db.execute(
                    "UPDATE wallets SET balance_rub=balance_rub+?, updated_at=? WHERE account_id=?",
                    (stale["charged_rub"], now, account_id),
                )
                ledger_amount, ledger_rub, entry_type = 0, stale["charged_rub"], "report_payment_refunded"
            db.execute(
                "UPDATE wallet_report_charges SET status='refunded' WHERE account_id=? AND report_id=?",
                (account_id, stale["report_id"]),
            )
            db.execute(
                """INSERT INTO wallet_ledger
                   (account_id, entry_type, amount, amount_rub, description, created_at)
                   VALUES (?, ?, ?, ?, 'Автоматический возврат: время формирования отчёта истекло', ?)""",
                (account_id, entry_type, ledger_amount, ledger_rub, now),
            )

        existing = db.execute(
            """SELECT source, charged_rub, report_number, status
               FROM wallet_report_charges WHERE account_id=? AND report_id=?""",
            (account_id, clean_report_id),
        ).fetchone()
        if existing:
            if existing["status"] == "refunded":
                db.rollback()
                raise ValueError("Эта попытка отчёта уже отменена. Создайте новый запрос.")
            db.commit()
            return {
                "success": True,
                "already_reserved": existing["status"] == "reserved",
                "already_charged": existing["status"] == "completed",
                "source": existing["source"],
                "charged_rub": existing["charged_rub"],
                "report_number": existing["report_number"],
                "balance": get_wallet_balance(account_id=account_id),
            }

        pending = db.execute(
            """SELECT report_id FROM wallet_report_charges
               WHERE account_id=? AND status='reserved' LIMIT 1""",
            (account_id,),
        ).fetchone()
        if pending:
            db.rollback()
            raise ValueError("У вас уже формируется полный отчёт. Дождитесь его завершения.")

        db.execute(
            """INSERT INTO wallets (account_id, updated_at)
               VALUES (?, ?) ON CONFLICT(account_id) DO NOTHING""",
            (account_id, now),
        )
        wallet = db.execute(
            """SELECT paid_checks, gift_checks, balance_rub, paid_report_count
               FROM wallets WHERE account_id=?""",
            (account_id,),
        ).fetchone()

        source = "ruble_balance"
        charged_rub = 0
        report_number = None
        paid_checks = wallet["paid_checks"]
        gift_checks = wallet["gift_checks"]
        balance_rub = wallet["balance_rub"]

        if gift_checks > 0:
            gift_checks -= 1
            source = "gift_check"
            entry_type = "gift_report_reserved"
            ledger_amount = -1
        elif paid_checks > 0:
            paid_checks -= 1
            source = "prepaid_check"
            entry_type = "prepaid_report_reserved"
            ledger_amount = -1
            report_number = wallet["paid_report_count"] + 1
        else:
            report_number = wallet["paid_report_count"] + 1
            price = get_report_price(report_number - 1)["next_report_price_rub"]
            if balance_rub < price:
                db.rollback()
                raise ValueError(
                    f"Недостаточно средств. Следующая проверка стоит {price} ₽"
                )
            balance_rub -= price
            charged_rub = price
            entry_type = "full_report_reserved"
            ledger_amount = 0

        db.execute(
            """UPDATE wallets SET paid_checks=?, gift_checks=?, balance_rub=?,
                      updated_at=? WHERE account_id=?""",
            (paid_checks, gift_checks, balance_rub, now, account_id),
        )
        db.execute(
            """INSERT INTO wallet_report_charges
               (account_id, report_id, source, charged_rub, report_number, status, created_at)
               VALUES (?, ?, ?, ?, ?, 'reserved', ?)""",
            (account_id, clean_report_id, source, charged_rub, report_number, now),
        )
        description = (
            "Зарезервирована подарочная проверка" if source == "gift_check"
            else "Зарезервирована ранее купленная проверка" if source == "prepaid_check"
            else "Зарезервирована сумма за полный отчёт"
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, amount_rub, description, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (account_id, entry_type, ledger_amount, -charged_rub, description, now),
        )
        db.commit()

    return {
        "success": True,
        "already_reserved": False,
        "already_charged": False,
        "source": source,
        "charged_rub": charged_rub,
        "report_number": report_number,
        "balance": get_wallet_balance(account_id=account_id),
    }


def finalize_report_charge(*, account_id: str, report_id: str) -> dict[str, Any]:
    """Finalize a reservation after the trusted provider successfully returns a report."""
    clean_report_id = str(report_id).strip()
    now = datetime.now(timezone.utc).isoformat()
    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        charge = db.execute(
            """SELECT source, charged_rub, status FROM wallet_report_charges
               WHERE account_id=? AND report_id=?""",
            (account_id, clean_report_id),
        ).fetchone()
        if charge is None:
            db.rollback()
            raise ValueError("Резервирование оплаты не найдено")
        if charge["status"] == "completed":
            db.commit()
            return {
                "success": True,
                "already_charged": True,
                "source": charge["source"],
                "charged_rub": charge["charged_rub"],
                "balance": get_wallet_balance(account_id=account_id),
            }
        if charge["status"] != "reserved":
            db.rollback()
            raise ValueError("Нельзя завершить отменённый платёж")
        if charge["source"] != "gift_check":
            db.execute(
                """UPDATE wallets SET paid_report_count=paid_report_count+1, updated_at=?
                   WHERE account_id=?""",
                (now, account_id),
            )
        db.execute(
            """UPDATE wallet_report_charges SET status='completed'
               WHERE account_id=? AND report_id=?""",
            (account_id, clean_report_id),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, amount_rub, description, created_at)
               VALUES (?, 'report_charge_completed', 0, 0, 'Полный отчёт успешно сформирован', ?)""",
            (account_id, now),
        )
        db.commit()
    return {
        "success": True,
        "already_charged": False,
        "source": charge["source"],
        "charged_rub": charge["charged_rub"],
        "balance": get_wallet_balance(account_id=account_id),
    }


def refund_report_reservation(*, account_id: str, report_id: str, reason: str) -> dict[str, Any]:
    """Restore a reserved check or rubles if the trusted report provider fails."""
    clean_report_id = str(report_id).strip()
    clean_reason = reason.strip()
    if not clean_report_id or len(clean_report_id) > 160:
        raise ValueError("Некорректный идентификатор отчёта")
    if not clean_reason or len(clean_reason) > 200:
        raise ValueError("Укажите причину возврата (до 200 символов)")
    now = datetime.now(timezone.utc).isoformat()
    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        charge = db.execute(
            """SELECT source, charged_rub, status FROM wallet_report_charges
               WHERE account_id=? AND report_id=?""",
            (account_id, clean_report_id),
        ).fetchone()
        if charge is None:
            db.rollback()
            raise ValueError("Резервирование оплаты не найдено")
        if charge["status"] == "refunded":
            db.commit()
            return {
                "success": True,
                "already_refunded": True,
                "balance": get_wallet_balance(account_id=account_id),
            }
        if charge["status"] != "reserved":
            db.rollback()
            raise ValueError("Нельзя вернуть оплату за уже сформированный отчёт")
        if charge["source"] == "gift_check":
            db.execute(
                "UPDATE wallets SET gift_checks=gift_checks+1, updated_at=? WHERE account_id=?",
                (now, account_id),
            )
            ledger_amount, ledger_rub, entry_type = 1, 0, "gift_report_refunded"
        elif charge["source"] == "prepaid_check":
            db.execute(
                "UPDATE wallets SET paid_checks=paid_checks+1, updated_at=? WHERE account_id=?",
                (now, account_id),
            )
            ledger_amount, ledger_rub, entry_type = 1, 0, "prepaid_report_refunded"
        else:
            db.execute(
                "UPDATE wallets SET balance_rub=balance_rub+?, updated_at=? WHERE account_id=?",
                (charge["charged_rub"], now, account_id),
            )
            ledger_amount, ledger_rub, entry_type = 0, charge["charged_rub"], "report_payment_refunded"
        db.execute(
            """UPDATE wallet_report_charges SET status='refunded'
               WHERE account_id=? AND report_id=?""",
            (account_id, clean_report_id),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, amount_rub, description, created_at)
               VALUES (?, ?, ?, ?, ?, ?)""",
            (account_id, entry_type, ledger_amount, ledger_rub,
             f"Возврат: {clean_reason}", now),
        )
        db.commit()
    return {
        "success": True,
        "already_refunded": False,
        "balance": get_wallet_balance(account_id=account_id),
    }


def charge_successful_report(*, account_id: str, report_id: str) -> dict[str, Any]:
    """Convenience wrapper for tests: reserve and immediately finalize a successful report."""
    reservation = reserve_report_charge(account_id=account_id, report_id=report_id)
    if reservation.get("already_charged"):
        return reservation
    return finalize_report_charge(account_id=account_id, report_id=report_id)


def admin_adjust_user_money(*, account_id: str, delta_rub: int, reason: str) -> dict[str, Any]:
    """Adjust a customer's ruble balance from a trusted admin workflow."""
    if not isinstance(delta_rub, int) or delta_rub == 0 or abs(delta_rub) > 1_000_000:
        raise ValueError("Изменение должно быть от -1 000 000 до 1 000 000 ₽")
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > 200:
        raise ValueError("Укажите причину операции (до 200 символов)")
    now = datetime.now(timezone.utc).isoformat()
    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            """INSERT INTO wallets (account_id, updated_at) VALUES (?, ?)
               ON CONFLICT(account_id) DO NOTHING""",
            (account_id, now),
        )
        current = db.execute(
            "SELECT balance_rub FROM wallets WHERE account_id=?",
            (account_id,),
        ).fetchone()["balance_rub"]
        updated = current + delta_rub
        if updated < 0:
            db.rollback()
            raise ValueError("Нельзя списать больше средств, чем есть на балансе")
        db.execute(
            "UPDATE wallets SET balance_rub=?, updated_at=? WHERE account_id=?",
            (updated, now, account_id),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, amount_rub, description, created_at)
               VALUES (?, 'admin_money_adjustment', 0, ?, ?, ?)""",
            (account_id, delta_rub, f"Администратор: {clean_reason}", now),
        )
        db.commit()
    return {"success": True, "balance_rub": updated, "delta_rub": delta_rub}



def apply_test_topup(*, account_id: str, amount_rub: int, request_id: str) -> dict[str, Any]:
    """Credit a development-only test top-up. The API must gate this by an env flag."""
    if type(amount_rub) is not int or amount_rub not in {100, 300, 500, 1000, 2000}:
        raise ValueError("Недопустимая сумма тестового пополнения")
    clean_request_id = str(request_id).strip()
    if not clean_request_id or len(clean_request_id) > 128:
        raise ValueError("Некорректный идентификатор операции")
    now = datetime.now(timezone.utc).isoformat()
    initialize_wallet_storage()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        existing = db.execute(
            "SELECT amount_rub FROM wallet_test_topups WHERE account_id=? AND request_id=?",
            (account_id, clean_request_id),
        ).fetchone()
        if existing:
            db.commit()
            return {
                "success": True,
                "already_applied": True,
                "credited_rub": existing["amount_rub"],
                "balance": get_wallet_balance(account_id=account_id),
            }

        db.execute(
            """INSERT INTO wallets (account_id, updated_at) VALUES (?, ?)
               ON CONFLICT(account_id) DO NOTHING""",
            (account_id, now),
        )
        db.execute(
            """UPDATE wallets SET balance_rub=balance_rub+?, updated_at=?
               WHERE account_id=?""",
            (amount_rub, now, account_id),
        )
        db.execute(
            """INSERT INTO wallet_test_topups
               (account_id, request_id, amount_rub, created_at)
               VALUES (?, ?, ?, ?)""",
            (account_id, clean_request_id, amount_rub, now),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, amount_rub, description, created_at)
               VALUES (?, 'test_topup', 0, ?, 'Тестовое пополнение (без реального платежа)', ?)""",
            (account_id, amount_rub, now),
        )
        db.commit()
    return {
        "success": True,
        "already_applied": False,
        "credited_rub": amount_rub,
        "balance": get_wallet_balance(account_id=account_id),
    }

def get_wallet_ledger(*, account_id: str, limit: int = 50) -> list[dict[str, Any]]:
    """Return recent balance changes for an authenticated account."""
    safe_limit = max(1, min(int(limit), 100))
    initialize_wallet_storage()
    with _connect() as db:
        rows = db.execute(
            """
            SELECT entry_type, amount, amount_rub, description, created_at
            FROM wallet_ledger
            WHERE account_id = ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (account_id, safe_limit),
        ).fetchall()
    return [dict(row) for row in rows]
