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
        with wallet._connect() as db:
            db.execute(
                """INSERT INTO telegram_report_jobs
                   (order_id, payload, telegram_user_id, account_id, chat_id,
                    vehicle_input, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)""",
                (f"pending:{payload}", payload, "12345", "telegram:12345",
                 "12345", "vin:WVWZZZ1JZXW000001", "now", "now"),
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

    def test_precheckout_rejects_invoice_without_a_pending_report_job(self):
        payload = telegram_bot._create_payment_intent(
            telegram_user_id=12345,
            account_id="telegram:12345",
            chat_id=12345,
            amount_stars=250,
        )
        with patch.object(telegram_bot, "_telegram_call") as api:
            telegram_bot._answer_pre_checkout({
                "id": "precheckout-no-job",
                "from": {"id": 12345},
                "invoice_payload": payload,
                "currency": "XTR",
                "total_amount": 250,
            })
        self.assertFalse(api.call_args.args[1]["ok"])

    def test_stars_price_must_be_a_positive_bounded_integer(self):
        for raw in ("", "0", "-1", "1.5", "not-a-number", "100001"):
            with self.subTest(raw=raw):
                with patch.dict(os.environ, {"TELEGRAM_FULL_REPORT_PRICE_STARS": raw}):
                    self.assertEqual(telegram_bot._stars_price(), 0)
        with patch.dict(os.environ, {"TELEGRAM_FULL_REPORT_PRICE_STARS": "1"}):
            self.assertEqual(telegram_bot._stars_price(), 1)
        with patch.dict(os.environ, {"TELEGRAM_FULL_REPORT_PRICE_STARS": "100000"}):
            self.assertEqual(telegram_bot._stars_price(), 100000)

    def test_invoice_copy_does_not_misstate_ruble_price_for_stars(self):
        with patch.dict(os.environ, {"TELEGRAM_FULL_REPORT_PRICE_STARS": "250"}):
            with patch.object(telegram_bot, "_telegram_call") as api:
                telegram_bot._send_full_invoice(
                    telegram_user_id=12345,
                    account_id="telegram:12345",
                    chat_id=12345,
                    vehicle_input="vin:WVWZZZ1JZXW000001",
                )
        invoice = api.call_args.args[1]
        self.assertEqual(invoice["currency"], "XTR")
        self.assertEqual(invoice["prices"][0]["amount"], 250)
        self.assertIn("Telegram Stars", invoice["description"])
        self.assertNotIn("180 ₽", invoice["description"])

    def test_failed_invoice_send_cleans_up_pending_order(self):
        with patch.dict(os.environ, {"TELEGRAM_FULL_REPORT_PRICE_STARS": "250"}):
            with patch.object(telegram_bot, "_telegram_call", side_effect=RuntimeError("Telegram unavailable")):
                with self.assertRaisesRegex(RuntimeError, "Telegram unavailable"):
                    telegram_bot._send_full_invoice(
                        telegram_user_id=12345,
                        account_id="telegram:12345",
                        chat_id=12345,
                        vehicle_input="vin:WVWZZZ1JZXW000001",
                    )
        with wallet._connect() as db:
            intents = db.execute("SELECT COUNT(*) AS count FROM telegram_payment_intents").fetchone()
            jobs = db.execute("SELECT COUNT(*) AS count FROM telegram_report_jobs").fetchone()
        self.assertEqual(intents["count"], 0)
        self.assertEqual(jobs["count"], 0)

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


    def test_successful_stars_payment_atomically_queues_report_and_is_idempotent(self):
        payload = telegram_bot._create_payment_intent(
            telegram_user_id=12345,
            account_id="telegram:12345",
            chat_id=12345,
            amount_stars=250,
        )
        with wallet._connect() as db:
            db.execute(
                """INSERT INTO telegram_report_jobs
                   (order_id, payload, telegram_user_id, account_id, chat_id,
                    vehicle_input, status, created_at, updated_at)
                   VALUES (?, ?, ?, ?, ?, ?, 'queued', ?, ?)""",
                (f"pending:{payload}", payload, "12345", "telegram:12345",
                 "12345", "vin:WVWZZZ1JZXW000001", "now", "now"),
            )

        update = {"successful_payment": {
            "invoice_payload": payload,
            "telegram_payment_charge_id": "stars-charge-1",
            "currency": "XTR",
            "total_amount": 250,
        }}
        with patch.object(telegram_bot, "send_message") as send:
            telegram_bot._handle_successful_payment(update, 12345, 12345)
            telegram_bot._handle_successful_payment(update, 12345, 12345)

        with wallet._connect() as db:
            intent = db.execute(
                "SELECT status, telegram_charge_id FROM telegram_payment_intents WHERE payload=?",
                (payload,),
            ).fetchone()
            job = db.execute(
                "SELECT order_id, status FROM telegram_report_jobs WHERE payload=?",
                (payload,),
            ).fetchone()
        self.assertEqual(intent["status"], "paid")
        self.assertEqual(intent["telegram_charge_id"], "stars-charge-1")
        self.assertEqual(job["order_id"], "tg-" + __import__("hashlib").sha256(
            b"stars-charge-1"
        ).hexdigest()[:24])
        self.assertEqual(job["status"], "queued")
        send.assert_called_once()

    def test_payment_intent_is_not_marked_paid_when_report_job_is_missing(self):
        payload = telegram_bot._create_payment_intent(
            telegram_user_id=12345,
            account_id="telegram:12345",
            chat_id=12345,
            amount_stars=250,
        )
        update = {"successful_payment": {
            "invoice_payload": payload,
            "telegram_payment_charge_id": "stars-charge-missing-job",
            "currency": "XTR",
            "total_amount": 250,
        }}
        with patch.object(telegram_bot, "send_message"):
            telegram_bot._handle_successful_payment(update, 12345, 12345)
        with wallet._connect() as db:
            intent = db.execute(
                "SELECT status, telegram_charge_id FROM telegram_payment_intents WHERE payload=?",
                (payload,),
            ).fetchone()
        self.assertEqual(intent["status"], "pending")
        self.assertIsNone(intent["telegram_charge_id"])

if __name__ == "__main__":
    unittest.main()
