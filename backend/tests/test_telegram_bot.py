import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend import telegram_bot, wallet, admin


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


    def test_admin_can_list_telegram_users_and_grant_audited_gift_checks(self):
        account_id = telegram_bot._get_or_create_user(54321, 54321)
        users = admin.list_telegram_users()
        self.assertEqual(users["total"], 1)
        self.assertEqual(users["items"][0]["telegram_user_id"], "54321")
        self.assertEqual(users["items"][0]["gift_checks"], 0)

        result = admin.grant_telegram_gift(
            telegram_user_id="54321",
            amount=2,
            reason="Тестовое начисление",
        )
        self.assertEqual(result["balance"]["gift_checks"], 2)
        self.assertEqual(result["balance"]["total_checks"], 2)
        self.assertEqual(wallet.get_wallet_balance(account_id=account_id)["gift_checks"], 2)
        ledger = wallet.get_wallet_ledger(account_id=account_id)
        self.assertEqual(ledger[0]["entry_type"], "admin_gift")
        self.assertEqual(ledger[0]["amount"], 2)

    def test_admin_gift_rejects_unregistered_user_and_invalid_amount(self):
        with self.assertRaisesRegex(ValueError, "Пользователь не найден"):
            admin.grant_telegram_gift(telegram_user_id="99999", amount=1)
        telegram_bot._get_or_create_user(54321, 54321)
        with self.assertRaisesRegex(ValueError, "от 1 до 10000"):
            admin.grant_telegram_gift(telegram_user_id="54321", amount=0)

    def test_telegram_admin_menu_and_gift_flow_are_owner_only(self):
        with patch.dict(os.environ, {"TELEGRAM_ADMIN_IDS": "12345"}):
            with patch.object(telegram_bot, "send_message") as send:
                telegram_bot.handle_update({
                    "message": {"chat": {"id": 12345, "type": "private"},
                                "from": {"id": 12345}, "text": "/admin"}
                })
                self.assertIn("Панель администратора", send.call_args.args[1])
                self.assertEqual(send.call_args.kwargs["reply_markup"], telegram_bot.ADMIN_MENU)

                telegram_bot.handle_update({
                    "message": {"chat": {"id": 12345, "type": "private"},
                                "from": {"id": 12345}, "text": "🎁 Начислить проверки"}
                })
                telegram_bot.handle_update({
                    "message": {"chat": {"id": 12345, "type": "private"},
                                "from": {"id": 12345}, "text": "12345 1"}
                })
                self.assertIn("Проверки начислены", send.call_args.args[1])
                self.assertEqual(wallet.get_wallet_balance(account_id="telegram:12345")["gift_checks"], 1)

        with patch.dict(os.environ, {"TELEGRAM_ADMIN_IDS": "12345"}):
            with patch.object(telegram_bot, "send_message") as send:
                telegram_bot.handle_update({
                    "message": {"chat": {"id": 99999, "type": "private"},
                                "from": {"id": 99999}, "text": "👥 Пользователи"}
                })
                self.assertEqual(send.call_args.args[1], "Доступ запрещён.")

if __name__ == "__main__":
    unittest.main()
