import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import telegram_bot, wallet


class TelegramBotStorageTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "telegram.sqlite3"
        self.db_patch = patch.object(wallet, "DB_PATH", self.db_path)
        self.db_patch.start()
        telegram_bot.initialize_telegram_storage()

    def tearDown(self):
        self.db_patch.stop()
        self.temp_dir.cleanup()

    def test_telegram_user_gets_stable_internal_account(self):
        first = telegram_bot._get_or_create_user(12345, 12345)
        second = telegram_bot._get_or_create_user(12345, 12345)
        self.assertEqual(first, "telegram:12345")
        self.assertEqual(first, second)

    def test_paid_report_charge_is_recorded_once(self):
        self.assertTrue(
            telegram_bot._record_report_charge(
                charge_id="charge-unique-1",
                order_id="order-1",
                account_id="telegram:12345",
            )
        )
        self.assertTrue(
            telegram_bot._record_report_charge(
                charge_id="charge-unique-1",
                order_id="order-1",
                account_id="telegram:12345",
            )
        )
        self.assertFalse(
            telegram_bot._record_report_charge(
                charge_id="charge-unique-1",
                order_id="order-2",
                account_id="telegram:12345",
            )
        )

    def test_precheckout_accepts_only_matching_user_amount_and_xtr(self):
        payload = telegram_bot._create_payment_intent(
            telegram_user_id=12345,
            account_id="telegram:12345",
            chat_id=12345,
            amount_stars=250,
        )
        with patch.object(telegram_bot, "_telegram_call") as api:
            telegram_bot._answer_pre_checkout({
                "id": "precheckout-1",
                "from": {"id": 12345},
                "invoice_payload": payload,
                "currency": "XTR",
                "total_amount": 250,
            })
            approved = api.call_args.args[1]
            self.assertTrue(approved["ok"])

            telegram_bot._answer_pre_checkout({
                "id": "precheckout-2",
                "from": {"id": 99999},
                "invoice_payload": payload,
                "currency": "XTR",
                "total_amount": 250,
            })
            rejected = api.call_args.args[1]
            self.assertFalse(rejected["ok"])

    def test_vehicle_input_normalizes_russian_plate_and_vin(self):
        self.assertEqual(
            telegram_bot._normalize_vehicle_input("a123aa777"),
            ("plate", "А123АА777"),
        )
        self.assertEqual(
            telegram_bot._normalize_vehicle_input("XTA21100000000000"),
            ("vin", "XTA21100000000000"),
        )

    def test_webhook_secret_must_be_configured_and_match(self):
        with patch.dict(os.environ, {"TELEGRAM_WEBHOOK_SECRET": "secret-value"}):
            self.assertTrue(telegram_bot.validate_webhook_secret("secret-value"))
            self.assertFalse(telegram_bot.validate_webhook_secret("wrong"))
        with patch.dict(os.environ, {}, clear=True):
            self.assertFalse(telegram_bot.validate_webhook_secret("secret-value"))

    def test_duplicate_update_is_processed_only_once(self):
        with patch.object(telegram_bot, "handle_update") as handler:
            update = {"update_id": 777, "message": {}}
            self.assertTrue(telegram_bot.process_telegram_update(update))
            self.assertFalse(telegram_bot.process_telegram_update(update))
            handler.assert_called_once_with(update)

    def test_failed_update_can_be_retried(self):
        update = {"update_id": 778, "message": {}}
        with patch.object(telegram_bot, "handle_update", side_effect=[RuntimeError("temporary"), None]):
            with self.assertRaises(RuntimeError):
                telegram_bot.process_telegram_update(update)
            self.assertTrue(telegram_bot.process_telegram_update(update))


    def test_database_failure_during_update_claim_is_not_treated_as_duplicate(self):
        update = {"update_id": 779, "message": {}}
        with patch.object(telegram_bot, "initialize_telegram_storage"):
            with patch.object(telegram_bot, "_connect", side_effect=RuntimeError("database offline")):
                with self.assertRaisesRegex(RuntimeError, "database offline"):
                    telegram_bot.process_telegram_update(update)

if __name__ == "__main__":
    unittest.main()
