"""Durable rate-limit, proxy-trust, and provider-budget tests."""
import hashlib
import json
import multiprocessing
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from threading import Event, Thread
from unittest.mock import patch

try:
    from backend import abuse_controls, main, wallet
    from backend.abuse_controls import (
        AbuseControlStorageError,
        ProviderBudgetExceeded,
        RateLimitExceeded,
    )
    from backend.providers.base import ProviderError
except ImportError:
    import abuse_controls
    import main
    import wallet
    from abuse_controls import AbuseControlStorageError, ProviderBudgetExceeded, RateLimitExceeded
    from providers.base import ProviderError


VIN = "Y4K8844WXKB001247"


def _process_limiter_worker(db_path, barrier, results, now):
    try:
        try:
            from backend import abuse_controls as controls
            from backend import wallet as worker_wallet
        except ImportError:
            import abuse_controls as controls
            import wallet as worker_wallet
        worker_wallet.DB_PATH = Path(db_path)
        barrier.wait(timeout=10)
        for _ in range(5):
            try:
                controls.check_rate_limit(
                    action="process-test",
                    client_ip="192.0.2.10/32",
                    limit=7,
                    window_seconds=300,
                    now=now,
                )
                results.put(1)
            except controls.RateLimitExceeded:
                results.put(0)
    except Exception as error:
        import traceback
        results.put(f"ERROR: {error}\n{traceback.format_exc()}")


class AbuseControlTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "abuse.sqlite3"

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_rate_limit_cleanup_index_exists(self):
        abuse_controls.check_rate_limit(
            action="index-test",
            client_ip="192.0.2.9/32",
            limit=1,
            window_seconds=300,
            now=1_800_000_000,
        )
        with wallet._connect() as db:
            indexes = {
                row["name"]
                for row in db.execute("PRAGMA index_list(request_rate_limits)")
            }
        self.assertIn("idx_request_rate_limits_window_start", indexes)

    def test_rate_limit_survives_process_restart(self):
        abuse_controls.check_rate_limit(
            action="restart-test",
            client_ip="192.0.2.1/32",
            limit=1,
            window_seconds=300,
            now=1_800_000_000,
        )
        script = """
from backend.abuse_controls import RateLimitExceeded, check_rate_limit
try:
    check_rate_limit(action='restart-test', client_ip='192.0.2.1/32',
                     limit=1, window_seconds=300, now=1800000001)
except RateLimitExceeded:
    raise SystemExit(0)
raise SystemExit(1)
"""
        environment = os.environ.copy()
        environment["AUTOCHECK_DB_PATH"] = str(wallet.DB_PATH)
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[2],
            env=environment,
            check=False,
            capture_output=True,
            text=True,
        )
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_rate_limit_is_scoped_to_client_and_time_window(self):
        abuse_controls.check_rate_limit(
            action="client-scope",
            client_ip="192.0.2.1/32",
            limit=1,
            window_seconds=60,
            now=120,
        )
        with self.assertRaises(RateLimitExceeded):
            abuse_controls.check_rate_limit(
                action="client-scope",
                client_ip="192.0.2.1/32",
                limit=1,
                window_seconds=60,
                now=121,
            )
        abuse_controls.check_rate_limit(
            action="client-scope",
            client_ip="192.0.2.2/32",
            limit=1,
            window_seconds=60,
            now=121,
        )
        abuse_controls.check_rate_limit(
            action="client-scope",
            client_ip="192.0.2.1/32",
            limit=1,
            window_seconds=60,
            now=180,
        )

    def test_simultaneous_worker_processes_share_atomic_rate_limit(self):
        context = multiprocessing.get_context("fork")
        barrier = context.Barrier(4)
        results = context.Queue()
        fixed_now = 1_800_000_000
        processes = [
            context.Process(
                target=_process_limiter_worker,
                args=(str(wallet.DB_PATH), barrier, results, fixed_now),
            )
            for _ in range(4)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=20)
            self.assertEqual(process.exitcode, 0)

        outcomes = []
        for _ in range(20):
            try:
                outcomes.append(results.get(timeout=2))
            except Exception:
                break
        self.assertEqual(len(outcomes), 20, f"Missing worker results: {outcomes}")
        self.assertFalse(any(isinstance(result, str) for result in outcomes), outcomes)
        self.assertEqual(sum(outcomes), 7)

    def test_trusted_proxy_chain_and_untrusted_forwarded_headers(self):
        def request(remote, forwarded):
            from starlette.requests import Request
            headers = []
            if forwarded is not None:
                headers.append((b"x-forwarded-for", forwarded.encode()))
            return Request({
                "type": "http",
                "method": "POST",
                "path": "/check-car",
                "headers": headers,
                "client": (remote, 1234),
            })

        spoofed = request("198.51.100.8", "203.0.113.12")
        trusted = request("10.0.0.2", "203.0.113.12, 10.0.0.1")
        self.assertEqual(
            abuse_controls.client_address(spoofed, trusted_proxies="10.0.0.0/8"),
            "198.51.100.8",
        )
        self.assertEqual(
            abuse_controls.client_address(trusted, trusted_proxies="10.0.0.0/8"),
            "203.0.113.12",
        )

    def test_daily_and_lifetime_provider_budgets_are_atomic_and_persistent(self):
        first_morning = datetime(2026, 12, 16, 8, tzinfo=timezone.utc)
        next_day = datetime(2026, 12, 17, 8, tzinfo=timezone.utc)
        for request_id in ("one", "two"):
            abuse_controls.reserve_provider_spend(
                request_id=request_id,
                amount_minor=210,
                daily_cap_minor=420,
                total_cap_minor=630,
                now=first_morning,
            )
            abuse_controls.settle_provider_spend(
                request_id=request_id,
                actual_amount_minor=210,
            )
        with self.assertRaises(ProviderBudgetExceeded):
            abuse_controls.reserve_provider_spend(
                request_id="daily-over",
                amount_minor=210,
                daily_cap_minor=420,
                total_cap_minor=630,
                now=first_morning,
            )

        abuse_controls.reserve_provider_spend(
            request_id="next-day",
            amount_minor=210,
            daily_cap_minor=420,
            total_cap_minor=630,
            now=next_day,
        )
        with self.assertRaises(ProviderBudgetExceeded):
            abuse_controls.reserve_provider_spend(
                request_id="lifetime-over",
                amount_minor=210,
                daily_cap_minor=420,
                total_cap_minor=630,
                now=next_day,
            )

    def test_parallel_requests_cannot_exceed_provider_budget(self):
        from concurrent.futures import ThreadPoolExecutor
        import threading

        barrier = threading.Barrier(8)
        fixed_now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)

        def reserve(index):
            barrier.wait(timeout=5)
            try:
                abuse_controls.reserve_provider_spend(
                    request_id=f"parallel-{index}",
                    amount_minor=210,
                    daily_cap_minor=420,
                    total_cap_minor=10_000,
                    now=fixed_now,
                )
                return True
            except ProviderBudgetExceeded:
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(reserve, range(8)))
        self.assertEqual(sum(outcomes), 2)

    def test_active_reservation_is_distinct_from_expired_uncertain_attempt(self):
        fixed_now = datetime(2026, 12, 16, 12, tzinfo=timezone.utc)
        abuse_controls.reserve_provider_spend(
            request_id="active-lease",
            request_hash="active-hash",
            amount_minor=210,
            daily_cap_minor=420,
            total_cap_minor=420,
            now=fixed_now,
        )
        with self.assertRaises(abuse_controls.ProviderRequestInProgress):
            abuse_controls.ensure_request_not_in_progress(
                request_id="active-lease",
                request_hash="active-hash",
                now=fixed_now + timedelta(seconds=60),
            )
        with self.assertRaises(abuse_controls.ProviderRequestUncertain):
            abuse_controls.ensure_request_not_in_progress(
                request_id="active-lease",
                request_hash="active-hash",
                now=fixed_now + timedelta(seconds=121),
            )

        with self.assertRaises(abuse_controls.ProviderRequestUncertain):
            abuse_controls.reserve_provider_spend(
                request_id="active-lease",
                request_hash="active-hash",
                amount_minor=210,
                daily_cap_minor=420,
                total_cap_minor=420,
                now=fixed_now + timedelta(seconds=121),
            )

    def test_timeout_reservation_remains_counted_conservatively(self):
        abuse_controls.reserve_provider_spend(
            request_id="uncertain-provider-timeout",
            amount_minor=210,
            daily_cap_minor=420,
            total_cap_minor=420,
        )
        with self.assertRaises(ProviderBudgetExceeded):
            abuse_controls.reserve_provider_spend(
                request_id="retry-after-timeout",
                amount_minor=210,
                daily_cap_minor=210,
                total_cap_minor=210,
            )

    def test_rate_limited_public_request_does_not_acquire_write_lock(self):
        abuse_controls.check_rate_limit(
            action="read-only-rejection",
            client_ip="192.0.2.90/32",
            limit=1,
            window_seconds=300,
            now=1_800_000_000,
        )

        class RecordingConnection:
            def __init__(self):
                self.statements = []

            def execute(self, statement, params=()):
                self.statements.append(statement.strip().upper())
                with wallet._connect() as db:
                    return db.execute(statement, params)

        recording = RecordingConnection()
        with patch.object(
            abuse_controls,
            "_database_call",
            side_effect=lambda callback: callback(recording),
        ):
            with self.assertRaises(RateLimitExceeded):
                abuse_controls.check_rate_limit(
                    action="read-only-rejection",
                    client_ip="192.0.2.90/32",
                    limit=1,
                    window_seconds=300,
                    now=1_800_000_001,
                )
        self.assertFalse(any(statement.startswith("BEGIN IMMEDIATE") for statement in recording.statements))
        self.assertFalse(any(statement.startswith(("DELETE", "UPDATE")) for statement in recording.statements))

    def test_store_failure_fails_closed_before_short_provider_call(self):
        broken_path = Path(self.temp_dir.name) / "not-a-database"
        broken_path.mkdir()
        wallet.DB_PATH = broken_path
        request = main.Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car",
            "headers": [],
            "client": ("192.0.2.20", 1234),
        })
        with patch.object(main, "get_provider") as get_provider:
            with self.assertRaises(main.HTTPException) as error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    request,
                    idempotency_key="storage-failure",
                )
        self.assertEqual(error.exception.status_code, 503)
        get_provider.assert_not_called()

    def test_budget_settings_and_provider_price_are_safe(self):
        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "4.20",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "6.30",
            },
        ):
            self.assertEqual(abuse_controls.configured_budget(), (210, 420, 630))
        self.assertEqual(abuse_controls.provider_price_to_minor("2.11"), 211)
        self.assertIsNone(abuse_controls.provider_price_to_minor("not-a-price"))
        self.assertIsNone(abuse_controls.provider_price_to_minor("1e100"))
        with patch.dict("os.environ", {"AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "-1"}):
            with self.assertRaises(AbuseControlStorageError):
                abuse_controls.configured_budget()


class ShortCheckBudgetRouteTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "route.sqlite3"
        self.request = main.Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car",
            "headers": [],
            "client": ("192.0.2.30", 1234),
        })

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

    def test_free_short_report_calls_provider_only_with_budget_reservation(self):
        class FakeProvider:
            def __init__(self):
                self.calls = 0

            def status(self):
                return {"ready": True}

            def get_precheck(self, *, vin=None, plate=None):
                self.calls += 1
                return {
                    "provider": "apipoint",
                    "vin": vin,
                    "price": "2.10",
                    "data": {"vin": vin},
                }

        provider = FakeProvider()
        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "2.10",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "2.10",
            },
        ), patch.object(main, "get_provider", return_value=provider), patch.object(
            main, "decode_vin_with_nhtsa", return_value=None
        ):
            first = main.check_car(
                main.CarRequest(vin=VIN),
                self.request,
                idempotency_key="budget-first",
            )
            self.assertEqual(first["status"], "short")
            second_request = main.Request({
                "type": "http",
                "method": "POST",
                "path": "/check-car",
                "headers": [],
                "client": ("192.0.2.31", 1234),
            })
            with self.assertRaises(main.HTTPException) as error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    second_request,
                    idempotency_key="budget-second",
                )

        self.assertEqual(error.exception.status_code, 429)
        self.assertEqual(provider.calls, 1)
        with wallet._connect() as db:
            rejected_client_hash = hashlib.sha256(
                b"192.0.2.31/32"
            ).hexdigest()
            rejected_rate_count = db.execute(
                """
                SELECT request_count FROM request_rate_limits
                WHERE action = 'short_report' AND client_hash = ?
                """,
                (rejected_client_hash,),
            ).fetchone()
        self.assertIsNone(rejected_rate_count)
        self.assertEqual(
            wallet.get_wallet_balance(account_id="free-short-report-user")["total_checks"],
            0,
        )

    def test_supplier_error_keeps_reservation_and_blocks_further_spend(self):
        class FailingProvider:
            calls = 0

            def status(self):
                return {"ready": True}

            def get_precheck(self, *, vin=None, plate=None):
                self.calls += 1
                raise ProviderError("upstream timeout")

        provider = FailingProvider()
        second_request = main.Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car",
            "headers": [],
            "client": ("192.0.2.31", 1234),
        })
        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "2.10",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "2.10",
            },
        ), patch.object(main, "get_provider", return_value=provider):
            with self.assertRaises(main.HTTPException) as provider_error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    self.request,
                    idempotency_key="supplier-error",
                )
            with self.assertRaises(main.HTTPException) as budget_error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    second_request,
                    idempotency_key="supplier-error-second",
                )

        self.assertEqual(provider_error.exception.status_code, 502)
        self.assertEqual(budget_error.exception.status_code, 429)
        self.assertEqual(provider.calls, 1)

    def test_unicode_decode_error_keeps_provider_budget_reserved(self):
        from backend.providers.apipoint import ApiPointProvider

        class InvalidEncodingResponse:
            def __enter__(self):
                return self

            def __exit__(self, *_args):
                return False

            def read(self):
                return b"\xff"

        provider = ApiPointProvider()
        provider.api_key = "test-only-token"
        second_request = main.Request({
            "type": "http",
            "method": "POST",
            "path": "/check-car",
            "headers": [],
            "client": ("192.0.2.31", 1234),
        })
        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "2.10",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "2.10",
            },
        ), patch.object(main, "get_provider", return_value=provider), patch(
            "backend.providers.apipoint.urlopen", return_value=InvalidEncodingResponse()
        ):
            with self.assertRaises(main.HTTPException) as provider_error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    self.request,
                    idempotency_key="unicode-failure",
                )
            with self.assertRaises(main.HTTPException) as budget_error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    second_request,
                    idempotency_key="second-after-unicode-failure",
                )
        self.assertEqual(provider_error.exception.status_code, 502)
        self.assertEqual(budget_error.exception.status_code, 429)

    def test_primary_store_failure_keeps_reservation_and_never_repeats_provider_call(self):
        class FakeProvider:
            calls = 0

            def status(self):
                return {"ready": True}

            def get_precheck(self, *, vin=None, plate=None):
                self.calls += 1
                fail_primary["value"] = True
                return {
                    "provider": "apipoint",
                    "vin": vin,
                    "price": "2.10",
                    "data": {"vin": vin},
                }

        provider = FakeProvider()
        primary_path = str(wallet.DB_PATH)
        fail_primary = {"value": False}
        original_connection = abuse_controls._control_connection

        def fail_primary_after_provider(path=None):
            if fail_primary["value"] and str(path or wallet.DB_PATH) == primary_path:
                raise sqlite3.OperationalError("simulated transient primary database outage")
            return original_connection(path)

        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "10.00",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "10.00",
            },
        ), patch.object(main, "get_provider", return_value=provider), patch.object(
            main, "decode_vin_with_nhtsa", return_value=None
        ), patch.object(
            abuse_controls,
            "_control_connection",
            side_effect=fail_primary_after_provider,
        ):
            with self.assertRaises(main.HTTPException) as first_error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    self.request,
                    idempotency_key="primary-store-failure",
                )
            fail_primary["value"] = False
            with self.assertRaises(main.HTTPException) as retry_error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    self.request,
                    idempotency_key="primary-store-failure",
                )

        self.assertEqual(first_error.exception.status_code, 503)
        self.assertEqual(retry_error.exception.status_code, 409)
        self.assertEqual(provider.calls, 1)
        with wallet._connect() as db:
            reservation = db.execute(
                "SELECT status, response_json FROM provider_spend_reservations"
            ).fetchone()
        self.assertEqual(reservation["status"], "reserved")
        self.assertIsNone(reservation["response_json"])

    def test_idempotency_key_replays_only_matching_vehicle_request(self):
        class FakeProvider:
            calls = 0

            def status(self):
                return {"ready": True}

            def get_precheck(self, *, vin=None, plate=None):
                self.calls += 1
                return {
                    "provider": "apipoint",
                    "vin": vin,
                    "price": "2.10",
                    "data": {"vin": vin},
                }

        provider = FakeProvider()
        other_vin = "1HGCM82633A004352"
        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "10.00",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "10.00",
            },
        ), patch.object(main, "get_provider", return_value=provider), patch.object(
            main, "decode_vin_with_nhtsa", return_value=None
        ):
            first = main.check_car(
                main.CarRequest(vin=VIN),
                self.request,
                idempotency_key="short-report-purchase-one",
            )
            replay = main.check_car(
                main.CarRequest(vin=VIN),
                self.request,
                idempotency_key="short-report-purchase-one",
            )
            with self.assertRaises(main.HTTPException) as conflict:
                main.check_car(
                    main.CarRequest(vin=other_vin),
                    self.request,
                    idempotency_key="short-report-purchase-one",
                )
            second_purchase = main.check_car(
                main.CarRequest(vin=other_vin),
                self.request,
                idempotency_key="short-report-purchase-two",
            )

        self.assertEqual(first, replay)
        self.assertEqual(conflict.exception.status_code, 409)
        self.assertEqual(second_purchase["vin"], other_vin)
        self.assertEqual(provider.calls, 2)

    def test_parallel_replay_key_only_calls_provider_once(self):
        provider_started = Event()
        allow_provider_to_finish = Event()

        class FakeProvider:
            calls = 0

            def status(self):
                return {"ready": True}

            def get_precheck(self, *, vin=None, plate=None):
                self.calls += 1
                provider_started.set()
                if not allow_provider_to_finish.wait(timeout=5):
                    raise TimeoutError("test provider was not released")
                return {
                    "provider": "apipoint",
                    "vin": vin,
                    "price": "2.10",
                    "data": {"vin": vin},
                }

        provider = FakeProvider()
        response_holder = {}

        def first_request():
            response_holder["response"] = main.check_car(
                main.CarRequest(vin=VIN),
                self.request,
                idempotency_key="parallel-short-report",
            )

        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "10.00",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "10.00",
            },
        ), patch.object(main, "get_provider", return_value=provider), patch.object(
            main, "decode_vin_with_nhtsa", return_value=None
        ):
            request_thread = Thread(target=first_request)
            request_thread.start()
            self.assertTrue(provider_started.wait(timeout=3))
            try:
                with self.assertRaises(main.HTTPException) as error:
                    main.check_car(
                        main.CarRequest(vin=VIN),
                        self.request,
                        idempotency_key="parallel-short-report",
                    )
            finally:
                allow_provider_to_finish.set()
                request_thread.join(timeout=5)

        self.assertEqual(error.exception.status_code, 409)
        self.assertFalse(request_thread.is_alive())
        self.assertEqual(provider.calls, 1)
        self.assertEqual(response_holder["response"]["status"], "short")


    def test_apipoint_plate_validation_happens_before_budget_reservation(self):
        from backend.providers.apipoint import ApiPointProvider

        provider = ApiPointProvider()
        provider.api_key = "test-only-token"
        with patch.object(main, "get_provider", return_value=provider), patch.object(
            provider, "_call"
        ) as provider_call:
            with self.assertRaises(main.HTTPException) as error:
                main.check_car(
                    main.CarRequest(plate="A123AA777"),
                    self.request,
                    idempotency_key="latin-plate-no-vin",
                )

        self.assertEqual(error.exception.status_code, 400)
        provider_call.assert_not_called()
        with wallet._connect() as db:
            reservations = db.execute(
                "SELECT COUNT(*) FROM provider_spend_reservations"
            ).fetchone()[0]
        self.assertEqual(reservations, 0)

    def test_cached_short_report_replay_still_consumes_rate_limit(self):
        class FakeProvider:
            calls = 0

            def status(self):
                return {"ready": True}

            def get_precheck(self, *, vin=None, plate=None):
                self.calls += 1
                return {
                    "provider": "apipoint",
                    "vin": vin,
                    "price": "2.10",
                    "data": {"vin": vin},
                }

        provider = FakeProvider()
        with patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "100.00",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "100.00",
            },
        ), patch.object(main, "get_provider", return_value=provider), patch.object(
            main, "decode_vin_with_nhtsa", return_value=None
        ), patch.object(abuse_controls.time, "time", return_value=1_800_000_000):
            first = main.check_car(
                main.CarRequest(vin=VIN), self.request,
                idempotency_key="rate-limited-replay",
            )
            for _ in range(9):
                self.assertEqual(
                    main.check_car(
                        main.CarRequest(vin=VIN), self.request,
                        idempotency_key="rate-limited-replay",
                    ),
                    first,
                )
            with self.assertRaises(main.HTTPException) as error:
                main.check_car(
                    main.CarRequest(vin=VIN), self.request,
                    idempotency_key="rate-limited-replay",
                )

        self.assertEqual(error.exception.status_code, 429)
        self.assertEqual(provider.calls, 1)

    def test_existing_pending_key_is_checked_before_exhausted_budget(self):
        key = "pending-key-before-budget"
        request_id = hashlib.sha256(key.encode("utf-8")).hexdigest()
        request_payload = json.dumps(
            {"vin": VIN, "plate": None},
            ensure_ascii=False,
            sort_keys=True,
            separators=(",", ":"),
        )
        request_hash = hashlib.sha256(request_payload.encode("utf-8")).hexdigest()
        abuse_controls.reserve_provider_spend(
            request_id=request_id,
            request_hash=request_hash,
            amount_minor=210,
            daily_cap_minor=210,
            total_cap_minor=210,
        )

        with patch.object(main, "get_provider") as get_provider, patch.dict(
            "os.environ",
            {
                "AUTOCHECK_SHORT_CHECK_COST_RUB": "2.10",
                "AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB": "2.10",
                "AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB": "2.10",
            },
        ):
            with self.assertRaises(main.HTTPException) as error:
                main.check_car(
                    main.CarRequest(vin=VIN),
                    self.request,
                    idempotency_key=key,
                )

        self.assertEqual(error.exception.status_code, 409)
        get_provider.assert_not_called()


if __name__ == "__main__":
    unittest.main()
