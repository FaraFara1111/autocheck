import json
import unittest
from unittest.mock import patch

from backend import register_telegram_webhook


class TelegramWebhookRegistrationTests(unittest.TestCase):
    def test_registers_https_webhook_with_secret_and_expected_updates(self):
        class FakeResponse:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def read(self):
                return json.dumps({
                    "ok": True,
                    "result": {
                        "url": "https://autocheck.example/telegram/webhook",
                        "pending_update_count": 0,
                    },
                }).encode()

        env = {
            "TELEGRAM_BOT_TOKEN": "123:fake-token",
            "TELEGRAM_WEBHOOK_SECRET": "a-long-random-secret",
            "TELEGRAM_WEBHOOK_URL": "https://autocheck.example/telegram/webhook",
        }
        with patch.dict("os.environ", env, clear=True):
            with patch.object(register_telegram_webhook, "urlopen", return_value=FakeResponse()) as open_url:
                result = register_telegram_webhook.register_webhook()

        self.assertEqual(result["pending_update_count"], 0)
        request = open_url.call_args.args[0]
        self.assertIn("123:fake-token", request.full_url)
        body = json.loads(request.data.decode())
        self.assertEqual(body["secret_token"], "a-long-random-secret")
        self.assertEqual(body["allowed_updates"], ["message", "pre_checkout_query"])
        self.assertFalse(body["drop_pending_updates"])

    def test_rejects_invalid_webhook_secret_characters(self):
        env = {
            "TELEGRAM_BOT_TOKEN": "123:fake-token",
            "TELEGRAM_WEBHOOK_SECRET": "bad secret with spaces",
            "TELEGRAM_WEBHOOK_URL": "https://autocheck.example/telegram/webhook",
        }
        with patch.dict("os.environ", env, clear=True):
            with patch.object(register_telegram_webhook, "urlopen") as open_url:
                with self.assertRaisesRegex(RuntimeError, "letters, digits"):
                    register_telegram_webhook.register_webhook()
                open_url.assert_not_called()

    def test_rejects_non_https_or_wrong_webhook_path_before_network_call(self):
        env = {
            "TELEGRAM_BOT_TOKEN": "123:fake-token",
            "TELEGRAM_WEBHOOK_SECRET": "a-long-random-secret",
            "TELEGRAM_WEBHOOK_URL": "http://autocheck.example/wrong-path",
        }
        with patch.dict("os.environ", env, clear=True):
            with patch.object(register_telegram_webhook, "urlopen") as open_url:
                with self.assertRaisesRegex(RuntimeError, "HTTPS URL"):
                    register_telegram_webhook.register_webhook()
                open_url.assert_not_called()


if __name__ == "__main__":
    unittest.main()
