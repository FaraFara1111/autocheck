"""PostgreSQL smoke coverage; enabled only in CI with a disposable database."""
import os
import unittest
import uuid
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


if __name__ == "__main__":
    unittest.main()
