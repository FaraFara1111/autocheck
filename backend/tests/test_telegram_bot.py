"""Tests for Telegram account identity and webhook update idempotency."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

try:
    from backend import main, wallet
    from backend.auth import (
        claim_telegram_update,
        get_or_create_telegram_account,
        get_telegram_account,
        get_telegram_update_response,
    )
    from backend.telegram_bot import process_update
except ImportError:
    import main
    import wallet
    from auth import (
        claim_telegram_update,
        get_or_create_telegram_account,
        get_telegram_account,
        get_telegram_update_response,
    )
    from telegram_bot import process_update


class TelegramAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "telegram-test.sqlite3"

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_telegram_user_gets_one_stable_account(self):
        first = get_or_create_telegram_account(
            telegram_user_id=123456,
            username="driver",
            first_name="Driver",
        )
        second = get_or_create_telegram_account(
            telegram_user_id=123456,
            username="driver_new",
            first_name="Updated",
        )

        self.assertEqual(first["account_id"], second["account_id"])
        self.assertEqual(first["email"], second["email"])
        self.assertEqual(
            get_telegram_account(telegram_user_id="123456")["account_id"],
            first["account_id"],
        )
        self.assertIsNone(get_telegram_account(telegram_user_id="654321"))

    def test_different_telegram_users_get_different_accounts(self):
        first = get_or_create_telegram_account(telegram_user_id=111)
        second = get_or_create_telegram_account(telegram_user_id=222)
        self.assertNotEqual(first["account_id"], second["account_id"])

    def test_update_claim_is_idempotent(self):
        self.assertTrue(claim_telegram_update(update_id=987654))
        self.assertFalse(claim_telegram_update(update_id=987654))

    def test_failed_delivery_replays_saved_reply_without_reprocessing(self):
        update = {
            "update_id": 7002,
            "message": {
                "chat": {"id": 556, "type": "private"},
                "from": {"id": 556, "first_name": "Test"},
                "text": "/start",
            },
        }
        with patch(
            "backend.telegram_bot._api_call",
            side_effect=[RuntimeError("temporary delivery failure"), {"ok": True}],
        ) as api_call:
            with self.assertRaises(RuntimeError):
                process_update(update)
            process_update(update)

        self.assertEqual(api_call.call_count, 2)
        self.assertIsNotNone(get_telegram_account(telegram_user_id=556))
        saved = get_telegram_update_response(update_id=7002)
        self.assertIsNotNone(saved)
        self.assertEqual(saved["chat_id"], 556)
        self.assertIn("Добро пожаловать в AutoCheck", saved["response_text"])

    def test_start_creates_account_and_duplicate_update_replays_saved_reply(self):
        update = {
            "update_id": 7001,
            "message": {
                "chat": {"id": 555, "type": "private"},
                "from": {"id": 555, "first_name": "Test"},
                "text": "/start",
            },
        }
        with patch("backend.telegram_bot._api_call") as api_call:
            process_update(update)
            process_update(update)

        self.assertEqual(api_call.call_count, 2)
        self.assertEqual(api_call.call_args_list[0].args[0], "sendMessage")
        self.assertEqual(api_call.call_args_list[1].args[0], "sendMessage")
        self.assertIsNotNone(get_telegram_account(telegram_user_id=555))


class TelegramWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def test_webhook_rejects_oversized_chunked_body(self):
        from fastapi import HTTPException
        from starlette.requests import Request

        secret = "s" * 32
        chunks = [b"a" * 600_000, b"b" * 500_000]
        index = 0

        async def receive():
            nonlocal index
            if index >= len(chunks):
                return {"type": "http.request", "body": b"", "more_body": False}
            chunk = chunks[index]
            index += 1
            return {
                "type": "http.request",
                "body": chunk,
                "more_body": index < len(chunks),
            }

        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "POST",
            "scheme": "https",
            "path": "/telegram/webhook",
            "raw_path": b"/telegram/webhook",
            "query_string": b"",
            "headers": [],
            "client": ("127.0.0.1", 12345),
            "server": ("localhost", 443),
        }
        request = Request(scope, receive)

        with patch.dict("os.environ", {"TELEGRAM_WEBHOOK_SECRET": secret}):
            with self.assertRaises(HTTPException) as error:
                await main.telegram_webhook(request, secret)

        self.assertEqual(error.exception.status_code, 413)


if __name__ == "__main__":
    unittest.main()
