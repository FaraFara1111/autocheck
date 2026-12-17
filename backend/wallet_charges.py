"""Atomic, idempotent wallet debit for successful full vehicle reports."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

try:
    from .wallet import _connect, initialize_wallet_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage


def consume_check(*, account_id: str, idempotency_key: str) -> dict[str, Any]:
    """Consume one check, spending gift checks before paid checks.

    Call this only after a full report has been successfully obtained and
    validated. The account ID must come from the authenticated server session.
    The idempotency key is supplied by the authenticated client for one report job.
    """
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный идентификатор аккаунта")
    if not idempotency_key or len(idempotency_key) > 128:
        raise ValueError("Некорректный ключ операции")

    initialize_wallet_storage()
    with _connect() as db:
        _create_charge_storage(db)
        db.execute("BEGIN IMMEDIATE")
        result = _consume_check_in_transaction(
            db,
            account_id=account_id,
            idempotency_key=idempotency_key,
            now=datetime.now(timezone.utc).isoformat(),
        )
        db.commit()
    return result


def _create_charge_storage(db) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS wallet_check_charges (
            account_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('gift', 'paid')),
            created_at TEXT NOT NULL,
            PRIMARY KEY (account_id, idempotency_key)
        )
        """
    )



def _create_reservation_storage(db) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS wallet_check_reservations (
            account_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            source TEXT NOT NULL CHECK (source IN ('gift', 'paid')),
            created_at TEXT NOT NULL,
            PRIMARY KEY (account_id, idempotency_key)
        )
        """
    )


def reserve_check(
    *,
    account_id: str,
    idempotency_key: str,
    owner_token: str,
) -> dict[str, Any]:
    """Hold one check only while this transaction still owns a processing claim."""
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный идентификатор аккаунта")
    if not idempotency_key or len(idempotency_key) > 128:
        raise ValueError("Некорректный ключ операции")
    if not owner_token or len(owner_token) > 128:
        raise ValueError("Некорректный владелец операции")
    initialize_wallet_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        _create_charge_storage(db)
        _create_reservation_storage(db)
        db.execute("BEGIN IMMEDIATE")
        request = db.execute(
            """
            SELECT status, owner_token
            FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()
        if request is None:
            db.commit()
            return {"success": False, "status": "missing"}
        if request["status"] != "processing" or request["owner_token"] != owner_token:
            db.commit()
            return {"success": False, "status": request["status"]}

        charged = db.execute(
            "SELECT source FROM wallet_check_charges WHERE account_id = ? AND idempotency_key = ?",
            (account_id, idempotency_key),
        ).fetchone()
        if charged is not None:
            db.commit()
            return {"success": True, "already_charged": True, "reserved": False}
        existing = db.execute(
            "SELECT source FROM wallet_check_reservations WHERE account_id = ? AND idempotency_key = ?",
            (account_id, idempotency_key),
        ).fetchone()
        if existing is not None:
            db.commit()
            return {"success": True, "already_reserved": True, "reserved_from": existing["source"]}
        row = db.execute(
            "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        paid = row["paid_checks"] if row else 0
        gifted = row["gift_checks"] if row else 0
        if paid + gifted < 1:
            db.rollback()
            raise ValueError("Недостаточно проверок на балансе")
        source = "gift" if gifted > 0 else "paid"
        if source == "gift":
            db.execute("UPDATE wallets SET gift_checks = gift_checks - 1, updated_at = ? WHERE account_id = ?", (now, account_id))
        else:
            db.execute("UPDATE wallets SET paid_checks = paid_checks - 1, updated_at = ? WHERE account_id = ?", (now, account_id))
        db.execute(
            "INSERT INTO wallet_check_reservations (account_id, idempotency_key, source, created_at) VALUES (?, ?, ?, ?)",
            (account_id, idempotency_key, source, now),
        )
        db.commit()
    return {"success": True, "reserved": True, "reserved_from": source}

def _release_check_reservation_in_transaction(db, *, account_id: str, idempotency_key: str, now: str) -> bool:
    """Refund a hold exactly once. Caller owns the active write transaction."""
    _create_reservation_storage(db)
    row = db.execute(
        "SELECT source FROM wallet_check_reservations WHERE account_id = ? AND idempotency_key = ?",
        (account_id, idempotency_key),
    ).fetchone()
    if row is None:
        return False
    source = row["source"]
    column = "gift_checks" if source == "gift" else "paid_checks"
    db.execute(
        f"UPDATE wallets SET {column} = {column} + 1, updated_at = ? WHERE account_id = ?",
        (now, account_id),
    )
    db.execute(
        "DELETE FROM wallet_check_reservations WHERE account_id = ? AND idempotency_key = ?",
        (account_id, idempotency_key),
    )
    return True


def _settle_check_reservation_in_transaction(db, *, account_id: str, idempotency_key: str, now: str) -> dict[str, Any] | None:
    """Convert an existing hold into a durable charge without a second debit."""
    _create_charge_storage(db)
    _create_reservation_storage(db)
    reservation = db.execute(
        "SELECT source FROM wallet_check_reservations WHERE account_id = ? AND idempotency_key = ?",
        (account_id, idempotency_key),
    ).fetchone()
    if reservation is None:
        return None
    source = reservation["source"]
    db.execute(
        "INSERT INTO wallet_check_charges (account_id, idempotency_key, source, created_at) VALUES (?, ?, ?, ?)",
        (account_id, idempotency_key, source, now),
    )
    db.execute(
        "INSERT INTO wallet_ledger (account_id, entry_type, amount, description, created_at) VALUES (?, 'report_check', -1, ?, ?)",
        (account_id, "Полный отчёт — списана подарочная проверка" if source == "gift" else "Полный отчёт — списана купленная проверка", now),
    )
    db.execute(
        "DELETE FROM wallet_check_reservations WHERE account_id = ? AND idempotency_key = ?",
        (account_id, idempotency_key),
    )
    balance = db.execute("SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?", (account_id,)).fetchone()
    paid = balance["paid_checks"] if balance else 0
    gifted = balance["gift_checks"] if balance else 0
    return {"success": True, "already_charged": False, "charged_from": source, "balance": {"paid_checks": paid, "gift_checks": gifted, "total_checks": paid + gifted}}


def _consume_check_in_transaction(
    db,
    *,
    account_id: str,
    idempotency_key: str,
    now: str,
) -> dict[str, Any]:
    """Debit one check in the caller's active SQLite transaction."""
    previous = db.execute(
        """
        SELECT source FROM wallet_check_charges
        WHERE account_id = ? AND idempotency_key = ?
        """,
        (account_id, idempotency_key),
    ).fetchone()

    if previous is not None:
        row = db.execute(
            "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        paid = row["paid_checks"] if row else 0
        gifted = row["gift_checks"] if row else 0
        return {
            "success": True,
            "already_charged": True,
            "charged_from": previous["source"],
            "balance": {
                "paid_checks": paid,
                "gift_checks": gifted,
                "total_checks": paid + gifted,
            },
        }

    row = db.execute(
        "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
        (account_id,),
    ).fetchone()
    paid = row["paid_checks"] if row else 0
    gifted = row["gift_checks"] if row else 0

    if paid + gifted < 1:
        raise ValueError("Недостаточно проверок на балансе")

    source = "gift" if gifted > 0 else "paid"
    if source == "gift":
        db.execute(
            "UPDATE wallets SET gift_checks = gift_checks - 1, updated_at = ? WHERE account_id = ?",
            (now, account_id),
        )
    else:
        db.execute(
            "UPDATE wallets SET paid_checks = paid_checks - 1, updated_at = ? WHERE account_id = ?",
            (now, account_id),
        )

    db.execute(
        """
        INSERT INTO wallet_check_charges
            (account_id, idempotency_key, source, created_at)
        VALUES (?, ?, ?, ?)
        """,
        (account_id, idempotency_key, source, now),
    )
    db.execute(
        """
        INSERT INTO wallet_ledger
            (account_id, entry_type, amount, description, created_at)
        VALUES (?, 'report_check', -1, ?, ?)
        """,
        (
            account_id,
            "Полный отчёт — списана подарочная проверка"
            if source == "gift"
            else "Полный отчёт — списана купленная проверка",
            now,
        ),
    )

    balance = db.execute(
        "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
        (account_id,),
    ).fetchone()

    return {
        "success": True,
        "already_charged": False,
        "charged_from": source,
        "balance": {
            "paid_checks": balance["paid_checks"],
            "gift_checks": balance["gift_checks"],
            "total_checks": balance["paid_checks"] + balance["gift_checks"],
        },
    }
