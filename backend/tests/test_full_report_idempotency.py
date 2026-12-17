"""Tests for persisted idempotency of full-report purchases."""
import hashlib
import json
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException
from starlette.requests import Request

try:
    from backend import main, wallet
    from backend.abuse_controls import short_report_request_hash
    from backend.wallet_charges import reserve_check
    from backend.providers.base import ProviderError
    from backend.report_idempotency import (claim_report_request, complete_report_request, fail_report_request, report_request_hash, prepare_report_idempotency_key, acknowledge_report_idempotency_key, release_report_request, InsufficientWalletBalanceError)
except ImportError:
    import main
    import wallet
    from abuse_controls import short_report_request_hash
    from wallet_charges import reserve_check
    from providers.base import ProviderError
    from report_idempotency import (claim_report_request, complete_report_request, fail_report_request, report_request_hash, prepare_report_idempotency_key, acknowledge_report_idempotency_key, release_report_request, InsufficientWalletBalanceError)


ACCOUNT = {"account_id": "account-1", "email": "owner@example.com"}
VIN = "Y4K8844WXKB001247"


class FullReportIdempotencyTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "test.sqlite3"
        wallet.initialize_wallet_storage()
        with wallet._connect() as db:
            db.execute(
                """
                INSERT INTO wallets (account_id, paid_checks, gift_checks, updated_at)
                VALUES (?, 3, 0, '2026-01-01T00:00:00+00:00')
                """,
                (ACCOUNT["account_id"],),
            )
        self.provider = self._provider()

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    @staticmethod
    def _provider(*, report=None, error=None, entered=None, release=None):
        class FakeProvider:
            calls = 0

            def get_report(self, *, vin=None, plate=None):
                self.calls += 1
                if entered is not None:
                    entered.set()
                    if not release.wait(timeout=5):
                        raise TimeoutError("test provider was not released")
                if error is not None:
                    raise error
                return {
                    "provider": "apipoint",
                    "vin": vin,
                    "plate": plate,
                    "price": "180.00",
                    "report": report if report is not None else {
                        "probeg": {"error": False, "result": {"mileage": 120000}}
                    },
                }

        return FakeProvider()

    def _request(self, key, *, vin=VIN):
        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car/full",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        })
        try:
            response = main.check_car_full(
                car=main.CarRequest(vin=vin),
                http_request=request,
                idempotency_key=key,
                account=ACCOUNT,
            )
            return {"status_code": 200, "json": response, "headers": {}}
        except HTTPException as error:
            return {
                "status_code": error.status_code,
                "json": {"detail": error.detail},
                "headers": error.headers or {},
            }

    def _balance(self):
        return wallet.get_wallet_balance(account_id=ACCOUNT["account_id"])["total_checks"]

    def test_short_report_hash_keeps_legacy_vin_and_plate_fingerprint(self):
        vin = VIN
        plate = "А123АА777"
        legacy_payload = json.dumps(
            {"vin": vin, "plate": plate},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        expected = hashlib.sha256(legacy_payload.encode("utf-8")).hexdigest()
        self.assertEqual(short_report_request_hash(vin=vin, plate=plate), expected)
        self.assertNotEqual(
            short_report_request_hash(vin=vin, plate=plate),
            report_request_hash(vin=vin, plate=plate),
        )

    def test_stale_owner_cannot_reserve_wallet_after_lease_transfer(self):
        first = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-reservation-owner",
            request_hash="request-hash",
        )
        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET lease_expires_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], "stale-reservation-owner"),
            )
        replacement = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-reservation-owner",
            request_hash="request-hash",
        )
        stale = reserve_check(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-reservation-owner",
            owner_token=first["owner_token"],
        )
        self.assertEqual(stale, {"success": False, "status": "processing"})
        self.assertEqual(self._balance(), 3)
        with wallet._connect() as db:
            count = db.execute(
                "SELECT COUNT(*) AS count FROM wallet_check_reservations WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            ).fetchone()["count"]
        self.assertEqual(count, 0)
        current = reserve_check(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-reservation-owner",
            owner_token=replacement["owner_token"],
        )
        self.assertTrue(current["success"])
        self.assertEqual(self._balance(), 2)

    def test_report_request_hash_normalizes_case_and_blank_optional_values(self):
        self.assertEqual(
            report_request_hash(vin="y4k8844wxkb001247", plate="  "),
            report_request_hash(vin="Y4K8844WXKB001247", plate=None),
        )

    def test_report_request_hash_normalizes_plate_like_provider(self):
        self.assertEqual(
            report_request_hash(vin=None, plate=" А 123 ВС-77 "),
            report_request_hash(vin=None, plate="А123ВС77"),
        )

    def test_report_request_hash_ignores_plate_when_vin_is_present(self):
        self.assertEqual(
            report_request_hash(vin=VIN, plate=None),
            report_request_hash(vin=VIN.lower(), plate="А123ВС77"),
        )

    def test_prepare_key_is_shared_across_concurrent_tabs(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = list(pool.map(
                lambda _: prepare_report_idempotency_key(
                    account_id=ACCOUNT["account_id"],
                    request_hash=request_hash,
                ),
                range(16),
            ))
        self.assertEqual(len(set(keys)), 1)

    def test_acknowledgement_cannot_release_an_in_progress_purchase(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=key,
            request_hash=request_hash,
        )
        self.assertFalse(acknowledge_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
            idempotency_key=key,
        ))
        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
            ),
            key,
        )

    def test_acknowledgement_keeps_successful_purchase_key_for_safe_replay(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=key,
            request_hash=request_hash,
        )
        completed = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=key,
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"ok": True}},
        )
        self.assertEqual(completed["status"], "completed")
        self.assertTrue(acknowledge_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
            idempotency_key=key,
        ))
        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
            ),
            key,
        )
        replay = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=key,
            request_hash=request_hash,
        )
        self.assertEqual(replay["status"], "completed")
        self.assertEqual(replay["response"], completed["response"])
        self.assertEqual(self._balance(), 2)

    def test_explicit_refresh_rotates_slot_but_preserves_old_paid_replay(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        first_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        first_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=first_key,
            request_hash=request_hash,
        )
        first = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=first_key,
            owner_token=first_claim["owner_token"],
            response={"status": "full", "report": {"version": 1}},
        )
        self.assertEqual(self._balance(), 2)

        # A normal repeat is a free replay; an explicit refresh allocates
        # a distinct purchase key without deleting the first paid result.
        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
            ),
            first_key,
        )
        second_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
            force_refresh=True,
        )
        self.assertNotEqual(second_key, first_key)
        replay = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=first_key,
            request_hash=request_hash,
        )
        self.assertEqual(replay["status"], "completed")
        self.assertEqual(replay["response"], first["response"])
        self.assertEqual(self._balance(), 2)

        second_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=second_key,
            request_hash=request_hash,
        )
        second = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=second_key,
            owner_token=second_claim["owner_token"],
            response={"status": "full", "report": {"version": 2}},
        )
        self.assertEqual(second["response"]["report"]["version"], 2)
        self.assertEqual(self._balance(), 1)

    # Regression guard for cross-tab replay while a paid refresh is pending.
# The pending key is promoted only by the transaction that claims it.
    def test_pending_refresh_keeps_normal_replay_on_old_paid_key_until_claimed(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        old_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        first_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        first = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            owner_token=first_claim["owner_token"],
            response={"status": "full", "report": {"version": 1}},
        )

        pending_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
            force_refresh=True,
        )
        self.assertNotEqual(pending_key, old_key)

        # A normal tab must still replay the previous paid report while the
        # refresh is only prepared and has not yet been claimed.
        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
            ),
            old_key,
        )
        replay = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        self.assertEqual(replay["status"], "completed")
        self.assertEqual(replay["response"], first["response"])
        self.assertEqual(self._balance(), 2)

        refresh_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=pending_key,
            request_hash=request_hash,
        )
        self.assertEqual(refresh_claim["status"], "claimed")
        with wallet._connect() as db:
            slot = db.execute(
                "SELECT idempotency_key, pending_refresh_key FROM full_report_purchase_slots WHERE account_id = ? AND request_hash = ?",
                (ACCOUNT["account_id"], request_hash),
            ).fetchone()
        self.assertEqual(slot["idempotency_key"], old_key)
        self.assertEqual(slot["pending_refresh_key"], pending_key)

        refreshed = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=pending_key,
            owner_token=refresh_claim["owner_token"],
            response={"status": "full", "report": {"version": 2}},
        )
        self.assertEqual(refreshed["response"]["report"]["version"], 2)
        with wallet._connect() as db:
            slot = db.execute(
                "SELECT idempotency_key, pending_refresh_key FROM full_report_purchase_slots WHERE account_id = ? AND request_hash = ?",
                (ACCOUNT["account_id"], request_hash),
            ).fetchone()
        self.assertEqual(slot["idempotency_key"], pending_key)
        self.assertIsNone(slot["pending_refresh_key"])
        self.assertEqual(self._balance(), 1)

    def test_failed_refresh_reservation_keeps_old_paid_report_replayable(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        old_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        old_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        old_result = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            owner_token=old_claim["owner_token"],
            response={"status": "full", "report": {"version": 1}},
        )
        pending_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
            force_refresh=True,
        )

        # Another purchase can consume the last check after prepare but before
        # this refresh reserves it. A failed reservation must not retire the
        # previous completed report or lose the user's paid result.
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 0, gift_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        pending_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=pending_key,
            request_hash=request_hash,
        )
        with self.assertRaises(ValueError):
            reserve_check(
                account_id=ACCOUNT["account_id"],
                idempotency_key=pending_key,
                owner_token=pending_claim["owner_token"],
            )
        self.assertEqual(
            release_report_request(
                account_id=ACCOUNT["account_id"],
                idempotency_key=pending_key,
                owner_token=pending_claim["owner_token"],
            )["status"],
            "released",
        )

        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
            ),
            old_key,
        )
        replay = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        self.assertEqual(replay["status"], "completed")
        self.assertEqual(replay["response"], old_result["response"])

        # Once the wallet is replenished, the still-pending key can be retried.
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 1, gift_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
                force_refresh=True,
            ),
            pending_key,
        )
        retry_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=pending_key,
            request_hash=request_hash,
        )
        self.assertEqual(retry_claim["status"], "claimed")
        reservation = reserve_check(
            account_id=ACCOUNT["account_id"],
            idempotency_key=pending_key,
            owner_token=retry_claim["owner_token"],
        )
        self.assertTrue(reservation["success"])
        refreshed = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=pending_key,
            owner_token=retry_claim["owner_token"],
            response={"status": "full", "report": {"version": 2}},
        )
        self.assertEqual(refreshed["response"]["report"]["version"], 2)
        self.assertEqual(self._balance(), 0)

    def test_concurrent_refresh_prepares_reuse_one_pending_key(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        old_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"version": 1}},
        )
        with ThreadPoolExecutor(max_workers=8) as pool:
            keys = list(pool.map(
                lambda _: prepare_report_idempotency_key(
                    account_id=ACCOUNT["account_id"],
                    request_hash=request_hash,
                    force_refresh=True,
                ),
                range(16),
            ))
        self.assertEqual(len(set(keys)), 1)
        self.assertNotEqual(keys[0], old_key)
        self.assertEqual(self._balance(), 2)

    def test_expired_completed_payload_rotates_to_fresh_key_without_losing_tombstone(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        old_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"version": 1}},
        )
        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET updated_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], old_key),
            )

        # The prepare call itself expires the old payload and rotates
        # the slot, so the first post-retention purchase attempt can proceed.
        new_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        self.assertNotEqual(new_key, old_key)
        with wallet._connect() as db:
            old_row = db.execute(
                "SELECT status, response_json FROM full_report_requests WHERE account_id = ? AND idempotency_key = ?",
                (ACCOUNT["account_id"], old_key),
            ).fetchone()
        self.assertEqual(old_row["status"], "completed")
        self.assertIsNone(old_row["response_json"])
        self.assertEqual(self._balance(), 2)

    def test_refresh_without_balance_does_not_replace_replayable_purchase_key(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        old_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            request_hash=request_hash,
        )
        complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=old_key,
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"ok": True}},
        )
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 0, gift_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        with self.assertRaises(InsufficientWalletBalanceError):
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
                force_refresh=True,
            )
        self.assertEqual(
            prepare_report_idempotency_key(
                account_id=ACCOUNT["account_id"],
                request_hash=request_hash,
            ),
            old_key,
        )

    def test_acknowledgement_releases_failed_purchase_key(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=key,
            request_hash=request_hash,
        )
        fail_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=key,
            owner_token=claim["owner_token"],
            error_status=502,
            error_detail="provider unavailable",
        )
        self.assertTrue(acknowledge_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
            idempotency_key=key,
        ))
        replacement = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        self.assertNotEqual(key, replacement)
        self.assertEqual(self._balance(), 3)

    def test_expired_completed_payload_keeps_non_billable_tombstone(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="expired-report",
            request_hash=request_hash,
        )
        complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="expired-report",
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"ok": True}},
        )
        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET updated_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], "expired-report"),
            )
        replay = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="expired-report",
            request_hash=request_hash,
        )
        self.assertEqual(replay["status"], "expired")
        self.assertEqual(self._balance(), 2)

    def test_release_lost_race_returns_completed_purchase_instead_of_stale_402(self):
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="balance-release-race",
            request_hash=report_request_hash(vin=VIN, plate=None),
        )
        expected = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="balance-release-race",
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"ok": True}},
        )
        outcome = release_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="balance-release-race",
            owner_token=claim["owner_token"],
        )
        self.assertEqual(outcome["status"], "completed")
        self.assertEqual(outcome["response"], expected["response"])
        self.assertEqual(self._balance(), 2)

    def test_prepare_reclaims_only_stale_unstarted_and_failed_records(self):
        old_hash = report_request_hash(vin=VIN, plate=None)
        abandoned_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"], request_hash=old_hash
        )
        failed = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="old-failed-attempt",
            request_hash="old-failed-hash",
        )
        fail_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="old-failed-attempt",
            owner_token=failed["owner_token"],
            error_status=502,
            error_detail="temporary provider error",
        )

        completed_hash = report_request_hash(vin="1HGCM82633A004352", plate=None)
        completed_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"], request_hash=completed_hash
        )
        completed_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=completed_key,
            request_hash=completed_hash,
        )
        complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=completed_key,
            owner_token=completed_claim["owner_token"],
            response={"status": "full", "report": {"ok": True}},
        )
        with wallet._connect() as db:
            db.execute(
                "UPDATE full_report_purchase_slots SET updated_at = '2020-01-01T00:00:00+00:00' WHERE idempotency_key IN (?, ?)",
                (abandoned_key, completed_key),
            )
            db.execute(
                "UPDATE full_report_requests SET updated_at = '2020-01-01T00:00:00+00:00' WHERE idempotency_key = ?",
                ("old-failed-attempt",),
            )

        prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=report_request_hash(vin="2C3KA53G76H123456", plate=None),
        )
        with wallet._connect() as db:
            self.assertIsNone(db.execute(
                "SELECT 1 FROM full_report_purchase_slots WHERE idempotency_key = ?",
                (abandoned_key,),
            ).fetchone())
            self.assertIsNone(db.execute(
                "SELECT 1 FROM full_report_requests WHERE idempotency_key = ?",
                ("old-failed-attempt",),
            ).fetchone())
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM full_report_purchase_slots WHERE idempotency_key = ?",
                (completed_key,),
            ).fetchone())
            self.assertIsNotNone(db.execute(
                "SELECT 1 FROM full_report_requests WHERE idempotency_key = ? AND status = 'completed'",
                (completed_key,),
            ).fetchone())

    def test_prepare_without_balance_does_not_allocate_purchase_slot(self):
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 0, gift_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car/full/prepare",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        })
        with self.assertRaises(HTTPException) as raised:
            main.prepare_full_report_key(
                payload=main.ReportKeyPreparation(vin=VIN),
                http_request=request,
                account=ACCOUNT,
            )
        self.assertEqual(raised.exception.status_code, 402)
        with wallet._connect() as db:
            slots = db.execute(
                "SELECT COUNT(*) AS count FROM full_report_purchase_slots WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            ).fetchone()["count"]
        self.assertEqual(slots, 0)

    def test_prepare_reuses_existing_paid_purchase_slot_at_zero_balance(self):
        request_hash = report_request_hash(vin=VIN, plate=None)
        existing_key = prepare_report_idempotency_key(
            account_id=ACCOUNT["account_id"],
            request_hash=request_hash,
        )
        claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=existing_key,
            request_hash=request_hash,
        )
        complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=existing_key,
            owner_token=claim["owner_token"],
            response={"status": "full", "report": {"ok": True}},
        )
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 0, gift_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        request = Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car/full/prepare",
            "headers": [],
            "client": ("127.0.0.1", 12345),
        })
        response = main.prepare_full_report_key(
            payload=main.ReportKeyPreparation(vin=VIN),
            http_request=request,
            account=ACCOUNT,
        )
        self.assertEqual(response["idempotency_key"], existing_key)

    def test_zero_balance_is_retryable_after_top_up_without_provider_call(self):
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        with patch.object(main, "get_provider", return_value=self.provider):
            no_balance = self._request("retry-after-top-up")
            self.assertEqual(no_balance["status_code"], 402)
            self.assertNotIn(
                "X-AutoCheck-Idempotency-Terminal",
                no_balance["headers"],
            )
            self.assertEqual(self.provider.calls, 0)
            with wallet._connect() as db:
                db.execute(
                    "UPDATE wallets SET paid_checks = 1 WHERE account_id = ?",
                    (ACCOUNT["account_id"],),
                )
            retried = self._request("retry-after-top-up")
        self.assertEqual(retried["status_code"], 200)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 0)

    def test_same_key_replays_saved_result_without_second_provider_call_or_charge(self):
        with patch.object(main, "get_provider", return_value=self.provider):
            first = self._request("purchase-1")
            retry = self._request("purchase-1")

        self.assertEqual(first["status_code"], 200)
        self.assertEqual(retry["status_code"], 200)
        self.assertEqual(retry["json"], first["json"])
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_concurrent_duplicate_does_not_call_provider_twice_and_can_replay(self):
        entered = threading.Event()
        release = threading.Event()
        self.provider = self._provider(entered=entered, release=release)
        with patch.object(main, "get_provider", return_value=self.provider):
            with ThreadPoolExecutor(max_workers=1) as pool:
                first_future = pool.submit(self._request, "concurrent-purchase")
                self.assertTrue(entered.wait(timeout=5))
                duplicate = self._request("concurrent-purchase")
                self.assertEqual(duplicate["status_code"], 409)
                self.assertEqual(duplicate["headers"]["Retry-After"], "2")
                release.set()
                first = first_future.result(timeout=5)
                retry = self._request("concurrent-purchase")

        self.assertEqual(first["status_code"], 200)
        self.assertEqual(retry["status_code"], 200)
        self.assertEqual(retry["json"], first["json"])
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_provider_error_is_persisted_and_never_charged(self):
        self.provider = self._provider(error=ProviderError("supplier unavailable"))
        with patch.object(main, "get_provider", return_value=self.provider):
            first = self._request("failed-purchase")
            retry = self._request("failed-purchase")

        self.assertEqual(first["status_code"], 502)
        self.assertEqual(retry["status_code"], 502)
        self.assertEqual(retry["json"], first["json"])
        self.assertEqual(first["headers"]["X-AutoCheck-Idempotency-Terminal"], "true")
        self.assertEqual(retry["headers"]["X-AutoCheck-Idempotency-Terminal"], "true")
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 3)

    def test_lost_lease_failure_is_not_reported_as_terminal(self):
        self.provider = self._provider(error=ProviderError("late supplier failure"))
        with patch.object(main, "get_provider", return_value=self.provider), patch.object(
            main, "fail_report_request", return_value={"status": "processing"}
        ):
            result = self._request("lease-lost-failure")

        self.assertEqual(result["status_code"], 409)
        self.assertNotIn("X-AutoCheck-Idempotency-Terminal", result["headers"])
        self.assertEqual(self._balance(), 2)
        with wallet._connect() as db:
            reservations = db.execute(
                "SELECT COUNT(*) AS count FROM wallet_check_reservations WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            ).fetchone()["count"]
        self.assertEqual(reservations, 1)

    def test_incomplete_report_is_persisted_and_never_charged(self):
        self.provider = self._provider(report={"Task": {"Status": 1}})
        with patch.object(main, "get_provider", return_value=self.provider):
            first = self._request("incomplete-purchase")
            retry = self._request("incomplete-purchase")

        self.assertEqual(first["status_code"], 502)
        self.assertEqual(retry["status_code"], 502)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 3)

    def test_error_only_report_sections_are_not_charged(self):
        self.provider = self._provider(
            report={
                "owners": {"error": True, "message": "source unavailable"},
                "Task": {"Status": 1},
            }
        )
        with patch.object(main, "get_provider", return_value=self.provider):
            result = self._request("error-only-purchase")

        self.assertEqual(result["status_code"], 502)
        self.assertEqual(self._balance(), 3)

    def test_null_report_section_is_not_billable(self):
        self.provider = self._provider(
            report={"Task": {"Status": 1}, "probeg": None}
        )
        with patch.object(main, "get_provider", return_value=self.provider):
            result = self._request("null-report-section")

        self.assertEqual(result["status_code"], 502)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 3)

    def test_request_params_metadata_cannot_masquerade_as_report_section(self):
        self.provider = self._provider(
            report={
                "Task": {"Status": 1},
                "RequestParams": {"mileage": []},
            }
        )
        with patch.object(main, "get_provider", return_value=self.provider):
            result = self._request("metadata-only-report")

        self.assertEqual(result["status_code"], 502)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 3)

    def test_completed_report_with_empty_recognized_section_is_billable_not_found(self):
        self.provider = self._provider(
            report={"Task": {"Status": 1}, "probeg": {"error": False, "result": []}}
        )
        with patch.object(main, "get_provider", return_value=self.provider):
            result = self._request("completed-empty-section")

        self.assertEqual(result["status_code"], 200)
        self.assertEqual(result["json"]["report"]["sections"]["mileage"]["status"], "not_found")
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_unrecognized_provider_fields_are_preserved_in_paid_report(self):
        raw_report = {
            "Task": {"Status": 1},
            "custom_vehicle_history": [{"event": "registration", "year": 2020}],
        }
        self.provider = self._provider(report=raw_report)
        with patch.object(main, "get_provider", return_value=self.provider):
            result = self._request("preserve-unknown-provider-data")

        self.assertEqual(result["status_code"], 200)
        self.assertEqual(result["json"]["report"]["provider_raw"], raw_report)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_stale_owner_cannot_persist_terminal_failure_after_lease_transfer(self):
        first = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure",
            request_hash="request-hash",
        )
        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET lease_expires_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], "stale-failure"),
            )
        replacement = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure",
            request_hash="request-hash",
        )
        outcome = fail_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure",
            owner_token=first["owner_token"],
            error_status=502,
            error_detail="stale error",
        )
        self.assertEqual(replacement["status"], "claimed")
        self.assertEqual(outcome["status"], "processing")
        with wallet._connect() as db:
            row = db.execute(
                """
                SELECT status, owner_token FROM full_report_requests
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], "stale-failure"),
            ).fetchone()
        self.assertEqual(row["status"], "processing")
        self.assertEqual(row["owner_token"], replacement["owner_token"])
        self.assertEqual(self._balance(), 3)

    def test_stale_owner_replays_another_workers_persisted_failure(self):
        first = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure-after-transfer",
            request_hash="request-hash",
        )
        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET lease_expires_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], "stale-failure-after-transfer"),
            )
        replacement = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure-after-transfer",
            request_hash="request-hash",
        )
        stored = fail_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure-after-transfer",
            owner_token=replacement["owner_token"],
            error_status=402,
            error_detail="stored insufficient balance",
        )
        stale = fail_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="stale-failure-after-transfer",
            owner_token=first["owner_token"],
            error_status=502,
            error_detail="stale provider failure",
        )
        self.assertEqual(stored["status"], "failed")
        self.assertEqual(stale["status"], "failed")
        self.assertTrue(stale["persisted_by_other_owner"])
        self.assertEqual(stale["error_status"], 402)
        self.assertEqual(stale["error_detail"], "stored insufficient balance")
        self.assertEqual(self._balance(), 3)

    def test_distinct_concurrent_purchases_cannot_spend_the_same_last_check(self):
        with wallet._connect() as db:
            db.execute(
                "UPDATE wallets SET paid_checks = 1, gift_checks = 0 WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            )
        entered = threading.Event()
        release = threading.Event()
        self.provider = self._provider(entered=entered, release=release)
        with patch.object(main, "get_provider", return_value=self.provider):
            with ThreadPoolExecutor(max_workers=1) as pool:
                first_future = pool.submit(self._request, "last-check-a")
                self.assertTrue(entered.wait(timeout=5))
                second = self._request("last-check-b", vin="1HGCM82633A004352")
                self.assertEqual(second["status_code"], 402)
                self.assertEqual(self.provider.calls, 1)
                release.set()
                first = first_future.result(timeout=5)

        self.assertEqual(first["status_code"], 200)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 0)
        with wallet._connect() as db:
            reservations = db.execute(
                "SELECT COUNT(*) AS count FROM wallet_check_reservations WHERE account_id = ?",
                (ACCOUNT["account_id"],),
            ).fetchone()["count"]
        self.assertEqual(reservations, 0)

    def test_different_keys_create_distinct_purchases(self):
        with patch.object(main, "get_provider", return_value=self.provider):
            first = self._request("purchase-a")
            second = self._request("purchase-b")

        self.assertEqual(first["status_code"], 200)
        self.assertEqual(second["status_code"], 200)
        self.assertEqual(self.provider.calls, 2)
        self.assertEqual(self._balance(), 1)

    def test_same_key_cannot_be_reused_for_another_vehicle(self):
        with patch.object(main, "get_provider", return_value=self.provider):
            first = self._request("purchase-bound-to-vin")
            conflict = self._request("purchase-bound-to-vin", vin="1HGCM82633A004352")

        self.assertEqual(first["status_code"], 200)
        self.assertEqual(conflict["status_code"], 409)
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_expired_processing_claim_can_be_recovered_safely(self):
        first = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="recoverable-purchase",
            request_hash="request-hash",
        )
        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET lease_expires_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], "recoverable-purchase"),
            )

        recovered = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="recoverable-purchase",
            request_hash="request-hash",
        )
        self.assertEqual(recovered["status"], "claimed")
        self.assertNotEqual(first["owner_token"], recovered["owner_token"])

        stale = complete_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="recoverable-purchase",
            owner_token=first["owner_token"],
            response={"status": "full"},
        )
        self.assertEqual(stale["status"], "lease_lost")
        self.assertEqual(self._balance(), 3)

    def test_idempotency_keys_are_scoped_to_the_authenticated_account(self):
        first = claim_report_request(
            account_id="account-1",
            idempotency_key="shared-key",
            request_hash="same-request",
        )
        second = claim_report_request(
            account_id="account-2",
            idempotency_key="shared-key",
            request_hash="same-request",
        )
        self.assertEqual(first["status"], "claimed")
        self.assertEqual(second["status"], "claimed")

    def test_keyless_legacy_full_report_uses_durable_purchase_slot(self):
        # Legacy APKs omit the header; backend resolves them through the same
        # account+vehicle slot as /prepare, so retries replay instead of charging twice.
        with patch.object(main, "get_provider", return_value=self.provider):
            first = self._request(None)
            retry = self._request(None)

        self.assertEqual(first["status_code"], 200)
        self.assertEqual(retry["status_code"], 200)
        self.assertEqual(retry["json"], first["json"])
        self.assertEqual(self.provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_keyless_legacy_purchase_can_retry_after_terminal_provider_failure(self):
        failed_provider = self._provider(error=ProviderError("supplier unavailable"))
        recovered_provider = self._provider()
        with patch.object(
            main,
            "get_provider",
            side_effect=[failed_provider, recovered_provider],
        ):
            first = self._request(None)
            retry = self._request(None)

        self.assertEqual(first["status_code"], 502)
        self.assertEqual(retry["status_code"], 200)
        self.assertEqual(failed_provider.calls, 1)
        self.assertEqual(recovered_provider.calls, 1)
        self.assertEqual(self._balance(), 2)

    def test_malformed_idempotency_key_is_rejected(self):
        malformed = self._request("not a valid key")
        self.assertEqual(malformed["status_code"], 400)
        self.assertEqual(self._balance(), 3)



    def test_expired_processing_hold_is_refunded_during_next_claim(self):
        stale_key = "worker-crashed-after-reserve"
        stale_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key=stale_key,
            request_hash=report_request_hash(vin=VIN, plate=None),
        )
        self.assertTrue(reserve_check(
            account_id=ACCOUNT["account_id"],
            idempotency_key=stale_key,
            owner_token=stale_claim["owner_token"],
        )["success"])
        self.assertEqual(self._balance(), 2)

        with wallet._connect() as db:
            db.execute(
                """
                UPDATE full_report_requests
                SET lease_expires_at = '2020-01-01T00:00:00+00:00'
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], stale_key),
            )

        next_claim = claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="next-report-after-recovery",
            request_hash=report_request_hash(vin="WVWZZZ1JZXW000001", plate=None),
        )
        self.assertEqual(next_claim["status"], "claimed")
        self.assertEqual(self._balance(), 3)
        with wallet._connect() as db:
            stale = db.execute(
                """
                SELECT status, error_status, owner_token, lease_expires_at
                FROM full_report_requests
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (ACCOUNT["account_id"], stale_key),
            ).fetchone()
            holds = db.execute(
                "SELECT COUNT(*) AS count FROM wallet_check_reservations WHERE account_id = ? AND idempotency_key = ?",
                (ACCOUNT["account_id"], stale_key),
            ).fetchone()["count"]
        self.assertEqual(stale["status"], "failed")
        self.assertEqual(stale["error_status"], 503)
        self.assertIsNone(stale["owner_token"])
        self.assertIsNone(stale["lease_expires_at"])
        self.assertEqual(holds, 0)

        claim_report_request(
            account_id=ACCOUNT["account_id"],
            idempotency_key="third-report-after-recovery",
            request_hash=report_request_hash(vin="WVWZZZ1JZXW000002", plate=None),
        )
        self.assertEqual(self._balance(), 3)


if __name__ == "__main__":
    unittest.main()
