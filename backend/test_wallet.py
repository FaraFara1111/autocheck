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

    def test_report_reservation_refunds_on_provider_failure(self):
        wallet.admin_adjust_user_money(
            account_id="user-reserve",
            delta_rub=500,
            reason="test top-up",
        )
        reserved = wallet.reserve_report_charge(
            account_id="user-reserve",
            report_id="report-attempt-1",
        )
        self.assertEqual(reserved["charged_rub"], 200)
        self.assertEqual(reserved["balance"]["balance_rub"], 300)
        self.assertEqual(reserved["balance"]["successful_paid_reports"], 0)

        with self.assertRaisesRegex(ValueError, "уже формируется"):
            wallet.reserve_report_charge(
                account_id="user-reserve",
                report_id="report-attempt-2",
            )

        refunded = wallet.refund_report_reservation(
            account_id="user-reserve",
            report_id="report-attempt-1",
            reason="provider timeout",
        )
        self.assertEqual(refunded["balance"]["balance_rub"], 500)
        self.assertEqual(refunded["balance"]["successful_paid_reports"], 0)

        with self.assertRaisesRegex(ValueError, "уже отменена"):
            wallet.reserve_report_charge(
                account_id="user-reserve",
                report_id="report-attempt-1",
            )

        retry = wallet.reserve_report_charge(
            account_id="user-reserve",
            report_id="report-attempt-3",
        )
        completed = wallet.finalize_report_charge(
            account_id="user-reserve",
            report_id="report-attempt-3",
        )
        self.assertEqual(retry["charged_rub"], 200)
        self.assertEqual(completed["balance"]["balance_rub"], 300)
        self.assertEqual(completed["balance"]["successful_paid_reports"], 1)

    def test_expired_reservation_is_automatically_refunded(self):
        wallet.admin_adjust_user_money(
            account_id="user-expired",
            delta_rub=500,
            reason="test top-up",
        )
        wallet.reserve_report_charge(
            account_id="user-expired",
            report_id="stale-report",
        )
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallet_report_charges SET created_at=? WHERE account_id=? AND report_id=?",
                ("2020-01-01T00:00:00+00:00", "user-expired", "stale-report"),
            )
        next_report = wallet.reserve_report_charge(
            account_id="user-expired",
            report_id="fresh-report",
        )
        self.assertEqual(next_report["charged_rub"], 200)
        self.assertEqual(next_report["balance"]["balance_rub"], 300)
        with wallet._connect() as db:
            status = db.execute(
                "SELECT status FROM wallet_report_charges WHERE account_id=? AND report_id=?",
                ("user-expired", "stale-report"),
            ).fetchone()["status"]
        self.assertEqual(status, "refunded")

    def test_gift_reservation_refund_restores_gift_credit(self):
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, gift_checks, updated_at) VALUES (?, ?, ?)",
                ("user-gift-refund", 1, "2026-12-09T00:00:00+00:00"),
            )
        wallet.reserve_report_charge(
            account_id="user-gift-refund",
            report_id="gift-attempt-1",
        )
        refunded = wallet.refund_report_reservation(
            account_id="user-gift-refund",
            report_id="gift-attempt-1",
            reason="provider unavailable",
        )
        self.assertEqual(refunded["balance"]["gift_checks"], 1)
        self.assertEqual(refunded["balance"]["successful_paid_reports"], 0)

    def test_test_topup_is_idempotent_and_records_ledger(self):
        first = wallet.apply_test_topup(
            account_id="user-4",
            amount_rub=500,
            request_id="topup-request-0001",
        )
        retry = wallet.apply_test_topup(
            account_id="user-4",
            amount_rub=500,
            request_id="topup-request-0001",
        )
        self.assertFalse(first["already_applied"])
        self.assertTrue(retry["already_applied"])
        self.assertEqual(first["credited_rub"], 500)
        self.assertEqual(retry["credited_rub"], 500)
        self.assertEqual(retry["balance"]["balance_rub"], 500)
        ledger = wallet.get_wallet_ledger(account_id="user-4")
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["amount_rub"], 500)

    def test_test_topup_rejects_unapproved_amounts(self):
        with self.assertRaisesRegex(ValueError, "Недопустимая сумма"):
            wallet.apply_test_topup(
                account_id="user-5",
                amount_rub=250,
                request_id="topup-request-0002",
            )

    def test_legacy_wallet_schema_is_migrated(self):
        with wallet._connect() as db:
            db.executescript(
                """
                DROP TABLE IF EXISTS wallet_test_topups;
                DROP TABLE IF EXISTS wallet_report_charges;
                DROP TABLE IF EXISTS promo_redemptions;
                DROP TABLE IF EXISTS promo_codes;
                DROP TABLE IF EXISTS wallet_ledger;
                DROP TABLE IF EXISTS wallets;
                CREATE TABLE wallets (
                    account_id TEXT PRIMARY KEY,
                    paid_checks INTEGER NOT NULL DEFAULT 0,
                    gift_checks INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE wallet_ledger (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    account_id TEXT NOT NULL,
                    entry_type TEXT NOT NULL,
                    amount INTEGER NOT NULL,
                    description TEXT NOT NULL,
                    created_at TEXT NOT NULL
                );
                """
            )
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            wallet_columns = {row[1] for row in db.execute("PRAGMA table_info(wallets)")}
            ledger_columns = {row[1] for row in db.execute("PRAGMA table_info(wallet_ledger)")}
        self.assertIn("balance_rub", wallet_columns)
        self.assertIn("paid_report_count", wallet_columns)
        self.assertIn("amount_rub", ledger_columns)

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
