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
        get_telegram_delivery_progress,
        save_telegram_delivery_progress,
        register_account,
    )
    from backend.telegram_bot import process_update, send_message, TelegramRetryAfter, _CURRENT_UPDATE_ID, _format_full
    from backend.wallet_charges import claim_full_report_attempt, complete_full_report_attempt, consume_check, get_charged_report
except ImportError:
    import main
    import wallet
    from auth import (
        claim_telegram_update,
        get_or_create_telegram_account,
        get_telegram_account,
        get_telegram_update_response,
        register_account,
    )
    from telegram_bot import process_update, send_message, TelegramRetryAfter, _CURRENT_UPDATE_ID, _format_full
    from wallet_charges import claim_full_report_attempt, complete_full_report_attempt, consume_check, get_charged_report


class TelegramAccountTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "telegram-test.sqlite3"

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_full_report_formatter_keeps_sections_and_unknown_provider_fields(self):
        result = {
            "vin": "1HGCM82633A004352",
            "plate": "A123AA777",
            "report": {
                "vehicle": {"make": "Honda", "model": "Accord"},
                "sections": {
                    "owners": {
                        "status": "found",
                        "message": "Найдены записи",
                        "source": "ApiPoint",
                        "data": {"count": 2, "items": [{"owner": "Иван"}]},
                    },
                    "accidents": {
                        "status": "not_found",
                        "message": "Записей нет",
                        "source": "ApiPoint",
                    },
                },
                "generated_at": "2026-12-17T10:00:00+00:00",
            },
            "provider_raw": {"unknown_provider_field": {"value": "preserved"}},
        }

        rendered = _format_full(result)

        self.assertIn("Автомобиль:", rendered)
        self.assertIn("owners: found", rendered)
        self.assertIn("Найдены записи", rendered)
        self.assertIn('"owner": "Иван"', rendered)
        self.assertIn("accidents: not_found", rendered)
        self.assertIn("unknown_provider_field", rendered)
        self.assertIn("Дата формирования", rendered)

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

    def test_full_report_header_idempotency_key_replays_without_second_charge(self):
        account_id = "telegram-header-idempotency-test"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 1, 0, 'now')",
                (account_id,),
            )

        class FakeProvider:
            calls = 0

            def status(self):
                return {"ready": True}

            def get_report(self, *, vin=None, plate=None):
                self.calls += 1
                return {
                    "provider": "test",
                    "vin": vin,
                    "plate": plate,
                    "price": "39.00",
                    "report": {"probeg": {"error": False, "result": [{"mileage": 100000}]}},
                }

        provider = FakeProvider()
        request = main.Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car/full",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        })
        car = main.CarRequest(vin="1HGCM82633A004352")
        with patch.object(main, "get_provider", return_value=provider):
            first = main.check_car_full(
                car=car,
                http_request=request,
                account={"account_id": account_id},
                idempotency_key_header="flutter-header-key",
            )
            replay = main.check_car_full(
                car=car,
                http_request=request,
                account={"account_id": account_id},
                idempotency_key_header="flutter-header-key",
            )

        self.assertEqual(first, replay)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(wallet.get_wallet_balance(account_id=account_id)["total_checks"], 0)

    def test_telegram_full_report_direct_call_uses_none_header_default(self):
        account_id = "telegram-direct-full-header"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 1, 0, 'now')",
                (account_id,),
            )

        class FakeProvider:
            def status(self):
                return {"ready": True}

            def get_report(self, *, vin=None, plate=None):
                return {
                    "provider": "test",
                    "vin": vin,
                    "plate": plate,
                    "price": "39.00",
                    "report": {"history": {"result": "found"}},
                }

        request = main.Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car/full",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        })
        with patch.object(main, "get_provider", return_value=FakeProvider()):
            result = main.check_car_full(
                car=main.CarRequest(vin="1HGCM82633A004352"),
                http_request=request,
                account={"account_id": account_id},
                idempotency_key="telegram-direct-key",
                idempotency_key_header=None,
            )

        self.assertEqual(result["status"], "full")
        self.assertEqual(result["wallet"]["total_checks"], 0)

    def test_full_report_attempt_rechecks_empty_balance_atomically(self):
        account_id = "telegram-empty-balance-attempt"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 0, 0, 'now')",
                (account_id,),
            )

        result = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="no-credit",
            request_fingerprint="vehicle-a",
        )

        self.assertEqual(result, "insufficient_balance")
        with wallet._connect() as db:
            row = db.execute(
                "SELECT COUNT(*) AS count FROM wallet_report_attempts WHERE account_id = ?",
                (account_id,),
            ).fetchone()
        self.assertEqual(row["count"], 0)

    def test_full_report_provider_attempt_has_one_atomic_owner(self):
        account_id = "telegram-attempt-owner"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 1, 0, 'now')",
                (account_id,),
            )
        first = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="same-key",
            request_fingerprint="vehicle-a",
        )
        duplicate = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="same-key",
            request_fingerprint="vehicle-a",
        )
        conflict = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="same-key",
            request_fingerprint="vehicle-b",
        )
        self.assertEqual(first, "claimed")
        self.assertEqual(duplicate, "in_progress")
        self.assertEqual(conflict, "conflict")

    def test_distinct_full_report_keys_are_serialized_per_wallet(self):
        account_id = "telegram-wallet-lock-test"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 2, 0, 'now')",
                (account_id,),
            )
        first = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="first-key",
            request_fingerprint="vehicle-a",
        )
        blocked = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="second-key",
            request_fingerprint="vehicle-b",
        )
        complete_full_report_attempt(
            account_id=account_id,
            idempotency_key="first-key",
        )
        next_attempt = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="second-key",
            request_fingerprint="vehicle-b",
        )
        self.assertEqual(first, "claimed")
        self.assertEqual(blocked, "in_progress")
        self.assertEqual(next_attempt, "claimed")

    def test_wallet_lease_releases_in_same_transaction_as_report_charge(self):
        account_id = "telegram-atomic-lease-release"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 2, 0, 'now')",
                (account_id,),
            )

        self.assertEqual(
            claim_full_report_attempt(
                account_id=account_id,
                idempotency_key="first-purchase",
                request_fingerprint="vehicle-a",
            ),
            "claimed",
        )
        consume_check(
            account_id=account_id,
            idempotency_key="first-purchase",
            report_payload={"status": "full"},
            request_fingerprint="vehicle-a",
        )
        next_attempt = claim_full_report_attempt(
            account_id=account_id,
            idempotency_key="second-purchase",
            request_fingerprint="vehicle-b",
        )

        self.assertEqual(next_attempt, "claimed")

    def test_full_report_is_persisted_atomically_with_wallet_charge(self):
        account_id = "telegram-purchase-test"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 1, 0, 'now')",
                (account_id,),
            )
        report = {"vin": "1HGCM82633A004352", "report": {"sections": [{"name": "history"}]}}
        charge = consume_check(
            account_id=account_id,
            idempotency_key="telegram:42:7005",
            report_payload=report,
            request_fingerprint="vehicle-a",
        )
        recovered = get_charged_report(
            account_id=account_id,
            idempotency_key="telegram:42:7005",
        )
        duplicate = consume_check(
            account_id=account_id,
            idempotency_key="telegram:42:7005",
            report_payload={"report": {"wrong": True}},
            request_fingerprint="vehicle-b",
        )
        self.assertTrue(duplicate["idempotency_conflict"])
        self.assertEqual(charge["balance"]["total_checks"], 0)
        self.assertEqual(recovered["report_payload"], report)
        self.assertEqual(duplicate["report_payload"], report)
        self.assertEqual(duplicate["balance"]["total_checks"], 0)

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

    def test_help_update_recovers_after_claim_before_reply_save(self):
        update = {
            "update_id": 7012,
            "message": {
                "chat": {"id": 561, "type": "private"},
                "from": {"id": 561, "first_name": "Test"},
                "text": "/help",
            },
        }
        self.assertTrue(claim_telegram_update(update_id=7012))

        with patch("backend.telegram_bot._api_call") as api_call:
            process_update(update)

        api_call.assert_called_once()
        saved = get_telegram_update_response(update_id=7012)
        self.assertIn("/short VIN", saved["response_text"])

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

        # The first delivery was confirmed and its progress persisted; a
        # duplicate update must not send the same message a second time.
        self.assertEqual(api_call.call_count, 1)
        self.assertEqual(api_call.call_args_list[0].args[0], "sendMessage")
        self.assertIsNotNone(get_telegram_account(telegram_user_id=555))

    def test_telegram_delivery_progress_is_persisted_and_monotonic(self):
        update_id = 7010
        self.assertTrue(claim_telegram_update(update_id=update_id))
        save_telegram_delivery_progress(update_id=update_id, delivered_chunks=2)
        save_telegram_delivery_progress(update_id=update_id, delivered_chunks=1)
        self.assertEqual(get_telegram_delivery_progress(update_id=update_id), 2)

    def test_telegram_429_waits_and_resumes_delivery(self):
        update_id = 7011
        self.assertTrue(claim_telegram_update(update_id=update_id))
        token = _CURRENT_UPDATE_ID.set(update_id)
        try:
            with patch("backend.telegram_bot._api_call", side_effect=[TelegramRetryAfter(3), {"ok": True}]) as api_call:
                with patch("backend.telegram_bot.time.sleep") as sleep:
                    send_message(560, "hello")
            self.assertEqual(api_call.call_count, 2)
            sleep.assert_any_call(3)
            self.assertEqual(get_telegram_delivery_progress(update_id=update_id), 1)
        finally:
            _CURRENT_UPDATE_ID.reset(token)

    def test_public_registration_cannot_claim_reserved_telegram_email(self):
        with self.assertRaises(ValueError):
            register_account(
                email="telegram_123@telegram.autocheck.invalid",
                password="long-enough-password",
            )
        with self.assertRaises(ValueError):
            register_account(
                email="telegram_123@users.autocheck.invalid",
                password="long-enough-password",
            )

    def test_photo_only_update_is_terminally_ignored(self):
        update = {
            "update_id": 7003,
            "message": {
                "chat": {"id": 557, "type": "private"},
                "from": {"id": 557},
                "photo": [{"file_id": "photo"}],
            },
        }
        with patch("backend.telegram_bot._api_call") as api_call:
            process_update(update)
            process_update(update)
        api_call.assert_not_called()
        self.assertEqual(get_telegram_update_response(update_id=7003), {"ignored": True})

    def test_duplicate_full_update_recovers_already_charged_report(self):
        account = get_or_create_telegram_account(telegram_user_id=559)
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                "INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at) VALUES (?, 1, 0, 'now')",
                (account["account_id"],),
            )
        report = {"status": "full", "vin": "1HGCM82633A004352", "report": {"sections": [{"history": "complete"}]}}
        consume_check(
            account_id=account["account_id"],
            idempotency_key="telegram:559:7006",
            report_payload=report,
        )
        update = {
            "update_id": 7006,
            "message": {
                "chat": {"id": 559, "type": "private"},
                "from": {"id": 559},
                "text": "/full 1HGCM82633A004352",
            },
        }
        claim_telegram_update(update_id=7006)
        with patch("backend.main.check_car_full", return_value={**report, "wallet": {"total_checks": 0}}) as check_full:
            with patch("backend.telegram_bot._api_call") as api_call:
                process_update(update)
        check_full.assert_called_once()
        api_call.assert_called()
        saved = get_telegram_update_response(update_id=7006)
        self.assertIn("complete", saved["response_text"])

    def test_short_report_delivery_failure_replays_original_report(self):
        get_or_create_telegram_account(telegram_user_id=558)
        update = {
            "update_id": 7004,
            "message": {
                "chat": {"id": 558, "type": "private"},
                "from": {"id": 558},
                "text": "/short 1HGCM82633A004352",
            },
        }
        with patch("backend.telegram_bot._api_call", side_effect=[RuntimeError("offline"), {"ok": True}]) as api_call:
            with patch("backend.main.check_car", return_value={
                "vin": "1HGCM82633A004352",
                "plate": None,
                "precheck": {"history": "report-result"},
            }) as check_car:
                with self.assertRaises(RuntimeError):
                    process_update(update)
                process_update(update)
        self.assertEqual(check_car.call_count, 1)
        self.assertEqual(api_call.call_count, 2)
        saved = get_telegram_update_response(update_id=7004)
        self.assertIn("report-result", saved["response_text"])
        self.assertNotIn("Ошибка проверки", saved["response_text"])


class TelegramWebhookTests(unittest.IsolatedAsyncioTestCase):
    async def test_webhook_stops_processing_when_bot_token_is_removed(self):
        from fastapi import HTTPException
        from starlette.requests import Request

        secret = "s" * 32

        async def receive():
            return {"type": "http.request", "body": b"{}", "more_body": False}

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

        with patch.dict("os.environ", {
            "TELEGRAM_WEBHOOK_SECRET": secret,
            "TELEGRAM_BOT_TOKEN": "",
            "AUTOCHECK_TELEGRAM_ENABLED": "true",
        }):
            with self.assertRaises(HTTPException) as error:
                await main.telegram_webhook(request, secret)

        self.assertEqual(error.exception.status_code, 503)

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

        with patch.dict("os.environ", {
            "TELEGRAM_WEBHOOK_SECRET": secret,
            "TELEGRAM_BOT_TOKEN": "test-token",
        }):
            with self.assertRaises(HTTPException) as error:
                await main.telegram_webhook(request, secret)

        self.assertEqual(error.exception.status_code, 413)


if __name__ == "__main__":
    unittest.main()
