import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.auth import register_account
from backend.payment_orders import (
    AUTOCHECK_GROSS_MINOR,
    APIPOINT_COST_MINOR,
    REPORT_PRICE_MINOR,
    create_payment_order,
    get_payment_order,
    settle_payment_order,
)
from backend.wallet import _connect, get_wallet_balance, get_wallet_ledger


class PaymentOrderTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp.name) / "autocheck.sqlite3"
        self.wallet_patch = patch("backend.wallet.DB_PATH", self.db_path)
        self.wallet_patch.start()
        self.account = register_account(
            email="payment-test@example.com",
            password="correct-horse-battery",
        )

    def tearDown(self):
        self.wallet_patch.stop()
        self.temp.cleanup()

    def test_order_is_persisted_and_paid_callback_credits_once(self):
        order = create_payment_order(account_id=self.account["account_id"])
        self.assertEqual(order["amount"], "180.00")
        self.assertEqual(get_payment_order(order["transaction_id"])["status"], "pending")
        first = settle_payment_order(
            transaction_id=order["transaction_id"], operation_id="moneta-op-1"
        )
        second = settle_payment_order(
            transaction_id=order["transaction_id"], operation_id="moneta-op-1"
        )
        self.assertFalse(first["already_paid"])
        self.assertTrue(second["already_paid"])
        self.assertEqual(get_wallet_balance(account_id=self.account["account_id"])["paid_checks"], 1)
        ledger = get_wallet_ledger(account_id=self.account["account_id"])
        self.assertEqual(len(ledger), 1)
        self.assertEqual(ledger[0]["amount"], 1)

    def test_operation_id_cannot_be_reused_for_another_order(self):
        first = create_payment_order(account_id=self.account["account_id"])
        second = create_payment_order(account_id=self.account["account_id"])
        settle_payment_order(transaction_id=first["transaction_id"], operation_id="same-op")
        with self.assertRaises(ValueError):
            settle_payment_order(transaction_id=second["transaction_id"], operation_id="same-op")
        self.assertEqual(get_wallet_balance(account_id=self.account["account_id"])["paid_checks"], 1)

    def test_accounting_split_is_exact(self):
        self.assertEqual(REPORT_PRICE_MINOR, 18_000)
        self.assertEqual(APIPOINT_COST_MINOR, 4_000)
        self.assertEqual(AUTOCHECK_GROSS_MINOR, 14_000)
        self.assertEqual(APIPOINT_COST_MINOR + AUTOCHECK_GROSS_MINOR, REPORT_PRICE_MINOR)

    def test_settlement_records_apipoint_cost_separately(self):
        order = create_payment_order(account_id=self.account["account_id"])
        settle_payment_order(transaction_id=order["transaction_id"], operation_id="apipoint-cost-op")
        with _connect() as db:
            row = db.execute(
                "SELECT provider, amount_minor FROM payment_provider_costs WHERE transaction_id = ?",
                (order["transaction_id"],),
            ).fetchone()
        self.assertEqual(row["provider"], "apipoint")
        self.assertEqual(row["amount_minor"], APIPOINT_COST_MINOR)


if __name__ == "__main__":
    unittest.main()
