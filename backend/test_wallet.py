"""Unit tests for AutoCheck wallet pricing and report charging."""
import tempfile
import unittest
from pathlib import Path

from backend import wallet


class WalletPricingTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "wallet-test.sqlite3"
        wallet.initialize_wallet_storage()

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_price_tiers(self):
        expected = {
            0: 200,
            1: 180,
            3: 180,
            4: 170,
            8: 170,
            9: 160,
            18: 160,
            19: 150,
            25: 150,
        }
        for completed_reports, expected_price in expected.items():
            with self.subTest(completed_reports=completed_reports):
                self.assertEqual(
                    wallet.get_report_price(completed_reports)["next_report_price_rub"],
                    expected_price,
                )

    def test_successful_report_charge_is_idempotent(self):
        wallet.admin_adjust_user_money(
            account_id="user-1",
            delta_rub=500,
            reason="test top-up",
        )

        first = wallet.charge_successful_report(
            account_id="user-1",
            report_id="provider-report-1",
        )
        retry = wallet.charge_successful_report(
            account_id="user-1",
            report_id="provider-report-1",
        )

        self.assertEqual(first["charged_rub"], 200)
        self.assertTrue(retry["already_charged"])
        self.assertEqual(retry["charged_rub"], 200)
        self.assertEqual(retry["balance"]["balance_rub"], 300)
        self.assertEqual(retry["balance"]["successful_paid_reports"], 1)

        second = wallet.charge_successful_report(
            account_id="user-1",
            report_id="provider-report-2",
        )
        self.assertEqual(second["charged_rub"], 180)
        self.assertEqual(second["balance"]["balance_rub"], 120)
        self.assertEqual(second["balance"]["successful_paid_reports"], 2)

    def test_gift_check_is_used_before_money_and_does_not_change_paid_tier(self):
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, gift_checks, balance_rub, updated_at) VALUES (?, ?, ?, ?)",
                ("user-2", 1, 500, "2026-12-09T00:00:00+00:00"),
            )

        result = wallet.charge_successful_report(
            account_id="user-2",
            report_id="gift-report-1",
        )
        self.assertEqual(result["source"], "gift_check")
        self.assertEqual(result["charged_rub"], 0)
        self.assertEqual(result["balance"]["balance_rub"], 500)
        self.assertEqual(result["balance"]["successful_paid_reports"], 0)

    def test_insufficient_balance_does_not_record_a_charge(self):
        with self.assertRaisesRegex(ValueError, "Недостаточно средств"):
            wallet.charge_successful_report(
                account_id="user-3",
                report_id="unpaid-report",
            )
        balance = wallet.get_wallet_balance(account_id="user-3")
        self.assertEqual(balance["balance_rub"], 0)
        self.assertEqual(balance["successful_paid_reports"], 0)


if __name__ == "__main__":
    unittest.main()
