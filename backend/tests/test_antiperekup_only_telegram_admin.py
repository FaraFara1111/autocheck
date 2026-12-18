import os
import unittest
from unittest.mock import patch

from backend import telegram_bot
from backend.providers import registry


class TelegramAdminCommandTests(unittest.TestCase):
    def test_owner_id_can_be_configured_as_comma_separated_list(self):
        with patch.dict(os.environ, {"TELEGRAM_ADMIN_IDS": "12345, 67890"}):
            self.assertTrue(telegram_bot._is_telegram_admin(12345))
            self.assertTrue(telegram_bot._is_telegram_admin(67890))
            self.assertFalse(telegram_bot._is_telegram_admin(99999))

    def test_id_command_returns_sender_id(self):
        with patch.object(telegram_bot, "send_message") as send:
            telegram_bot._handle_text(
                {"text": "/id"},
                account_id="telegram:12345",
                telegram_user_id=12345,
                chat_id=12345,
            )
        self.assertIn("12345", send.call_args.args[1])

    def test_admin_command_is_denied_to_unlisted_user(self):
        with patch.dict(os.environ, {"TELEGRAM_ADMIN_IDS": "12345"}):
            with patch.object(telegram_bot, "send_message") as send:
                telegram_bot._handle_text(
                    {"text": "/admin"},
                    account_id="telegram:99999",
                    telegram_user_id=99999,
                    chat_id=99999,
                )
        self.assertEqual(send.call_args.args[1], "Доступ запрещён.")

    def test_admin_command_returns_overview_for_owner(self):
        overview = {
            "users_total": 3,
            "paid_checks_available": 4,
            "gift_checks_available": 2,
            "active_promocodes": 1,
            "wallet_operations": 7,
        }
        with patch.dict(os.environ, {"TELEGRAM_ADMIN_IDS": "12345"}):
            with patch.object(telegram_bot, "get_admin_overview", return_value=overview):
                with patch.object(telegram_bot, "send_message") as send:
                    telegram_bot._handle_text(
                        {"text": "/admin"},
                        account_id="telegram:12345",
                        telegram_user_id=12345,
                        chat_id=12345,
                    )
        self.assertIn("Пользователей: 3", send.call_args.args[1])
        self.assertIn("Операций по балансам: 7", send.call_args.args[1])

    def test_short_check_command_is_retired(self):
        with patch.object(telegram_bot, "send_message") as send:
            telegram_bot._handle_text(
                {"text": "/check"},
                account_id="telegram:12345",
                telegram_user_id=12345,
                chat_id=12345,
            )
        self.assertIn("Краткие проверки отключены", send.call_args.args[1])


class ProviderSelectionTests(unittest.TestCase):
    def test_antiperekup_is_the_only_full_report_provider(self):
        with patch.dict(os.environ, {"AUTOCHECK_FULL_REPORT_PROVIDER": "antiperekup"}):
            self.assertIsNone(registry.get_provider())
            self.assertEqual(registry.get_full_report_provider().name, "antiperekup")

    def test_apipoint_cannot_be_selected_as_full_report_provider(self):
        with patch.dict(os.environ, {"AUTOCHECK_FULL_REPORT_PROVIDER": "apipoint"}):
            with self.assertRaises(ValueError):
                registry.get_full_report_provider()


if __name__ == "__main__":
    unittest.main()
