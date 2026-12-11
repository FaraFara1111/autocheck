"""Tests for atomic wallet check consumption."""
import tempfile
import unittest
from pathlib import Path

try:
    from backend import wallet
    from backend.wallet_charges import consume_check
except ImportError:
    import wallet
    from wallet_charges import consume_check


class WalletChargeTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "test.sqlite3"
        wallet.initialize_wallet_storage()

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def _create_wallet(self, *, paid=0, gifted=0):
        with wallet._connect() as db:
            db.execute(
                """
                INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at)
                VALUES ('account-1', ?, ?, '2026-01-01T00:00:00+00:00')
                """,
                (paid, gifted),
            )

    def test_gift_checks_are_spent_before_paid_checks(self):
        self._create_wallet(paid=2, gifted=1)

        result = consume_check(account_id="account-1", idempotency_key="report-1")

        self.assertEqual(result["charged_from"], "gift")
        self.assertEqual(result["balance"], {
            "paid_checks": 2, "gift_checks": 0, "total_checks": 2
        })

    def test_paid_check_is_spent_when_no_gifts_remain(self):
        self._create_wallet(paid=1, gifted=0)

        result = consume_check(account_id="account-1", idempotency_key="report-2")

        self.assertEqual(result["charged_from"], "paid")
        self.assertEqual(result["balance"]["total_checks"], 0)

    def test_repeated_request_does_not_charge_twice(self):
        self._create_wallet(paid=1, gifted=1)
        consume_check(account_id="account-1", idempotency_key="same-report")
        result = consume_check(account_id="account-1", idempotency_key="same-report")

        self.assertTrue(result["already_charged"])
        self.assertEqual(result["balance"]["total_checks"], 1)

    def test_empty_balance_is_not_charged(self):
        self._create_wallet()
        with self.assertRaisesRegex(ValueError, "Недостаточно"):
            consume_check(account_id="account-1", idempotency_key="report-empty")

    def test_missing_wallet_is_not_charged(self):
        with self.assertRaisesRegex(ValueError, "Недостаточно"):
            consume_check(account_id="new-account", idempotency_key="report-empty")


if __name__ == "__main__":
    unittest.main()
