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


if __name__ == "__main__":
    unittest.main()
