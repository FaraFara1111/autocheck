"""Grant one local test check to an existing AutoCheck account.

Run only on the developer's trusted machine:
    python grant_test_check.py account@example.com

This is a local maintenance script, not an HTTP endpoint. It grants at most
one test check per account in this database.
"""
from __future__ import annotations

import sys
from datetime import datetime, timezone

try:
    from ..wallet import _connect, initialize_wallet_storage
    from ..auth import initialize_auth_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage
    from auth import initialize_auth_storage


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: python grant_test_check.py <account-email>")
        return 2

    email = sys.argv[1].strip().lower()
    if not email or len(email) > 254 or "@" not in email:
        print("Некорректный адрес аккаунта.")
        return 2

    initialize_auth_storage()
    initialize_wallet_storage()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as db:
        db.execute("BEGIN IMMEDIATE")
        account = db.execute(
            "SELECT account_id, email FROM accounts WHERE email = ? COLLATE NOCASE",
            (email,),
        ).fetchone()
        if account is None:
            db.rollback()
            print("Аккаунт не найден в этой локальной базе AutoCheck.")
            return 1

        already_granted = db.execute(
            """
            SELECT 1 FROM wallet_ledger
            WHERE account_id = ? AND entry_type = 'admin_test_gift'
            LIMIT 1
            """,
            (account["account_id"],),
        ).fetchone()
        if already_granted:
            db.rollback()
            print("Тестовая проверка этому аккаунту уже выдавалась.")
            return 1

        db.execute(
            """
            INSERT INTO wallets (account_id, gift_checks, updated_at)
            VALUES (?, 1, ?)
            ON CONFLICT(account_id) DO UPDATE SET
                gift_checks = wallets.gift_checks + 1,
                updated_at = excluded.updated_at
            """,
            (account["account_id"], now),
        )
        db.execute(
            """
            INSERT INTO wallet_ledger
                (account_id, entry_type, amount, description, created_at)
            VALUES (?, 'admin_test_gift', 1, 'Одна тестовая проверка от администратора', ?)
            """,
            (account["account_id"], now),
        )
        balance = db.execute(
            "SELECT paid_checks, gift_checks FROM wallets WHERE account_id = ?",
            (account["account_id"],),
        ).fetchone()
        db.commit()

    print("Одна тестовая проверка успешно начислена.")
    print(f"Подарочные: {balance['gift_checks']}; купленные: {balance['paid_checks']}; всего: {balance['gift_checks'] + balance['paid_checks']}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
