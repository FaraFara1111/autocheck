"""PostgreSQL smoke coverage; enabled only in CI with a disposable database."""
import os
import sqlite3
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch


POSTGRES_URL = os.getenv("AUTOCHECK_TEST_POSTGRES_URL", "")


@unittest.skipUnless(POSTGRES_URL, "PostgreSQL integration service is not configured")
class PostgresBackendIntegrationTests(unittest.TestCase):
    def test_auth_wallet_promos_abuse_and_idempotency_schema(self):
        from backend import admin, abuse_controls, auth, report_idempotency, wallet
        from backend import wallet_charges

        with patch.dict(
            os.environ,
            {
                "AUTOCHECK_DATABASE_BACKEND": "postgres",
                "DATABASE_URL": POSTGRES_URL,
            },
        ):
            wallet.initialize_wallet_storage()
            auth.initialize_auth_storage()

            with wallet._connect() as db:
                report_idempotency._ensure_storage(db)
                report_idempotency._ensure_purchase_slot_storage(db)
                wallet_charges._create_charge_storage(db)
                wallet_charges._create_reservation_storage(db)
                abuse_controls._ensure_storage(db)

            suffix = uuid.uuid4().hex
            account = auth.register_account(
                email=f"pg-{suffix}@example.test",
                password="a-strong-test-password",
            )
            account_id = account["account_id"]
            self.assertEqual(auth.login_account(
                email=f"PG-{suffix}@EXAMPLE.TEST",
                password="a-strong-test-password",
            )["account_id"], account_id)

            promo = wallet.create_promo_code(
                code=f"PG{suffix[:20]}",
                gift_checks=2,
                max_activations=1,
                label="PostgreSQL integration",
            )
            redeemed = wallet.redeem_promo_code(
                account_id=account_id,
                code=promo["code"],
            )
            self.assertEqual(redeemed["balance"]["gift_checks"], 2)

            admin.adjust_user_wallet(
                email=f"pg-{suffix}@example.test",
                bucket="paid_checks",
                delta=1,
                reason="PostgreSQL integration test",
            )
            balance = wallet.get_wallet_balance(account_id=account_id)
            self.assertEqual(balance["total_checks"], 3)

            abuse_controls.check_rate_limit(
                action=f"pg-test-{suffix}",
                client_ip=f"192.0.2.{1 + int(suffix[:2], 16) % 200}",
                limit=2,
                window_seconds=300,
                now=1_800_000_000,
            )
            self.assertGreaterEqual(admin.get_admin_overview()["users_total"], 1)

    def test_sqlite_migration_preserves_wallet_and_auth_rows(self):
        import psycopg
        from psycopg import sql
        from backend import auth, wallet
        from backend.migrate_sqlite_to_postgres import migrate

        suffix = uuid.uuid4().hex
        with tempfile.TemporaryDirectory() as directory:
            sqlite_path = Path(directory) / "autocheck.sqlite3"
            schema_name = f"migration_{suffix[:12]}"
            admin_connection = psycopg.connect(POSTGRES_URL, autocommit=True)
            admin_connection.execute(
                sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema_name))
            )
            target_url = psycopg.conninfo.make_conninfo(
                POSTGRES_URL, options=f"-c search_path={schema_name}"
            )
            try:
                with patch.dict(
                    os.environ,
                    {"AUTOCHECK_DATABASE_BACKEND": "sqlite"},
                ), patch.object(wallet, "DB_PATH", sqlite_path):
                    wallet.initialize_wallet_storage()
                    auth.initialize_auth_storage()
                    account = auth.register_account(
                        email=f"migrate-{suffix}@example.test",
                        password="migration-test-password",
                    )
                    promo = wallet.create_promo_code(
                        code=f"MIG{suffix[:20]}",
                        gift_checks=3,
                        max_activations=1,
                        label="migration fixture",
                    )
                    wallet.redeem_promo_code(
                        account_id=account["account_id"],
                        code=promo["code"],
                    )

                counts = migrate(sqlite_path, target_url)
                self.assertGreater(counts["accounts"], 0)
                self.assertGreater(counts["wallets"], 0)
                with psycopg.connect(target_url) as migrated:
                    row = migrated.execute(
                        "SELECT gift_checks FROM wallets WHERE account_id = %s",
                        (account["account_id"],),
                    ).fetchone()
                    self.assertEqual(row[0], 3)
                    self.assertEqual(
                        migrated.execute(
                            "SELECT COUNT(*) FROM accounts WHERE account_id = %s",
                            (account["account_id"],),
                        ).fetchone()[0],
                        1,
                    )
            finally:
                admin_connection.execute(
                    sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema_name))
                )
                admin_connection.close()


if __name__ == "__main__":
    unittest.main()
