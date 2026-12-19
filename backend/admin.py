"""Owner-only administrative operations for AutoCheck."""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

try:
    from .wallet import _connect, initialize_wallet_storage, create_promo_code
    from .auth import initialize_auth_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage, create_promo_code
    from auth import initialize_auth_storage


def get_admin_overview() -> dict[str, Any]:
    initialize_auth_storage()
    with _connect() as db:
        users = db.execute("SELECT COUNT(*) AS n FROM accounts").fetchone()["n"]
        paid = db.execute("SELECT COALESCE(SUM(paid_checks), 0) AS n FROM wallets").fetchone()["n"]
        gifts = db.execute("SELECT COALESCE(SUM(gift_checks), 0) AS n FROM wallets").fetchone()["n"]
        promo_count = db.execute("SELECT COUNT(*) AS n FROM promo_codes WHERE active = 1").fetchone()["n"]
        ledger_count = db.execute("SELECT COUNT(*) AS n FROM wallet_ledger").fetchone()["n"]
        recent = db.execute(
            """SELECT l.entry_type, l.amount, l.description, l.created_at, a.email
               FROM wallet_ledger l LEFT JOIN accounts a ON a.account_id = l.account_id
               ORDER BY l.id DESC LIMIT 10"""
        ).fetchall()
    return {
        "users_total": users,
        "paid_checks_available": paid,
        "gift_checks_available": gifts,
        "active_promocodes": promo_count,
        "wallet_operations": ledger_count,
        "recent_operations": [dict(row) for row in recent],
    }


def list_users(limit: int = 100, offset: int = 0) -> dict[str, Any]:
    initialize_auth_storage()
    safe_limit = max(1, min(int(limit), 200))
    safe_offset = max(0, int(offset))
    with _connect() as db:
        total = db.execute("SELECT COUNT(*) AS n FROM accounts").fetchone()["n"]
        rows = db.execute(
            """SELECT a.account_id, a.email, a.created_at,
                      COALESCE(w.paid_checks, 0) AS paid_checks,
                      COALESCE(w.gift_checks, 0) AS gift_checks,
                      (SELECT COUNT(*) FROM wallet_ledger l WHERE l.account_id=a.account_id) AS operations
               FROM accounts a LEFT JOIN wallets w ON w.account_id=a.account_id
               ORDER BY a.created_at DESC LIMIT ? OFFSET ?""",
            (safe_limit, safe_offset),
        ).fetchall()
    return {"total": total, "items": [dict(row) for row in rows]}



def list_telegram_users(limit: int = 20) -> dict[str, Any]:
    """Return registered Telegram users and their shared AutoCheck wallet balances."""
    safe_limit = max(1, min(int(limit), 100))
    initialize_wallet_storage()
    with _connect() as db:
        rows = db.execute(
            """SELECT t.telegram_user_id, t.account_id, t.created_at,
                      COALESCE(w.paid_checks, 0) AS paid_checks,
                      COALESCE(w.gift_checks, 0) AS gift_checks
               FROM telegram_users t
               LEFT JOIN wallets w ON w.account_id = t.account_id
               ORDER BY t.created_at DESC
               LIMIT ?""",
            (safe_limit,),
        ).fetchall()
        total = db.execute("SELECT COUNT(*) AS n FROM telegram_users").fetchone()["n"]
    return {"total": total, "items": [dict(row) for row in rows]}


def grant_telegram_gift(*, telegram_user_id: str, amount: int, reason: str = "Подарок администратора Telegram") -> dict[str, Any]:
    """Atomically grant gift checks to a registered Telegram account and audit the change."""
    user_id = str(telegram_user_id).strip()
    if not user_id.isdigit() or len(user_id) > 20:
        raise ValueError("Укажите корректный Telegram ID")
    if not isinstance(amount, int) or amount < 1 or amount > 10000:
        raise ValueError("Количество проверок должно быть от 1 до 10000")
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > 200:
        raise ValueError("Некорректная причина начисления")

    initialize_wallet_storage()
    account_id = f"telegram:{user_id}"
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        user = db.execute(
            "SELECT telegram_user_id FROM telegram_users WHERE telegram_user_id = ?",
            (user_id,),
        ).fetchone()
        if user is None:
            db.rollback()
            raise ValueError("Пользователь не найден. Он должен сначала запустить бота командой /start.")
        db.execute(
            """INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at)
               VALUES (?, 0, ?, ?)
               ON CONFLICT(account_id) DO UPDATE SET
                   gift_checks = wallets.gift_checks + excluded.gift_checks,
                   updated_at = excluded.updated_at""",
            (account_id, amount, now),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, description, created_at)
               VALUES (?, 'admin_gift', ?, ?, ?)""",
            (account_id, amount, clean_reason, now),
        )
        balance = db.execute(
            "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
            (account_id,),
        ).fetchone()
        db.commit()
    return {
        "success": True,
        "telegram_user_id": user_id,
        "gifted_checks": amount,
        "balance": {
            "paid_checks": balance["paid_checks"],
            "gift_checks": balance["gift_checks"],
            "total_checks": balance["paid_checks"] + balance["gift_checks"],
        },
    }


def adjust_user_wallet(*, email: str, bucket: str, delta: int, reason: str) -> dict[str, Any]:
    normalized_email = email.strip().lower()
    if bucket not in {"paid_checks", "gift_checks"}:
        raise ValueError("Неизвестный тип баланса")
    if not isinstance(delta, int) or delta == 0 or abs(delta) > 10000:
        raise ValueError("Изменение должно быть целым числом от -10000 до 10000")
    clean_reason = reason.strip()
    if not clean_reason or len(clean_reason) > 200:
        raise ValueError("Укажите причину (до 200 символов)")
    initialize_auth_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        account = db.execute(
            "SELECT account_id, email FROM accounts WHERE email = ? COLLATE NOCASE",
            (normalized_email,),
        ).fetchone()
        if account is None:
            db.rollback()
            raise ValueError("Пользователь не найден")
        account_id = account["account_id"]
        current = db.execute(
            "SELECT paid_checks, gift_checks FROM wallets WHERE account_id=?",
            (account_id,),
        ).fetchone()
        old_value = current[bucket] if current else 0
        new_value = old_value + delta
        if new_value < 0:
            db.rollback()
            raise ValueError("Нельзя списать больше проверок, чем есть на балансе")
        db.execute(
            """INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at)
               VALUES (?, ?, ?, ?)
               ON CONFLICT(account_id) DO UPDATE SET
                 paid_checks=excluded.paid_checks,
                 gift_checks=excluded.gift_checks,
                 updated_at=excluded.updated_at""",
            (
                account_id,
                new_value if bucket == "paid_checks" else (current["paid_checks"] if current else 0),
                new_value if bucket == "gift_checks" else (current["gift_checks"] if current else 0),
                now,
            ),
        )
        db.execute(
            """INSERT INTO wallet_ledger
               (account_id, entry_type, amount, description, created_at)
               VALUES (?, 'admin_adjustment', ?, ?, ?)""",
            (account_id, delta, f"Администратор: {clean_reason} ({bucket})", now),
        )
        db.commit()
    return {
        "success": True,
        "email": account["email"],
        "bucket": bucket,
        "delta": delta,
        "balance": {
            "paid_checks": new_value if bucket == "paid_checks" else (current["paid_checks"] if current else 0),
            "gift_checks": new_value if bucket == "gift_checks" else (current["gift_checks"] if current else 0),
        },
    }


def admin_create_promo(*, code: str, gift_checks: int, max_activations: int | None,
                       expires_at: datetime | None, label: str | None) -> dict[str, Any]:
    return create_promo_code(
        code=code,
        gift_checks=gift_checks,
        max_activations=max_activations,
        expires_at=expires_at,
        label=label,
    )
