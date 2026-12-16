"""Durable rate-limit, proxy-trust, and provider-budget tests."""
import multiprocessing
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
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


def _process_limiter_worker(db_path, barrier, results):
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
                )
                results.put(1)
            except controls.RateLimitExceeded:
                results.put(0)
    except Exception as error:
        results.put(f"ERROR: {error}")


class AbuseControlTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.original_db_path = wallet.DB_PATH
        wallet.DB_PATH = Path(self.temp_dir.name) / "abuse.sqlite3"

    def tearDown(self):
        wallet.DB_PATH = self.original_db_path
        self.temp_dir.cleanup()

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
        processes = [
            context.Process(
                target=_process_limiter_worker,
                args=(str(wallet.DB_PATH), barrier, results),
            )
            for _ in range(4)
        ]
        for process in processes:
            process.start()
        for process in processes:
            process.join(timeout=20)
            self.assertEqual(process.exitcode, 0)

        outcomes = [results.get(timeout=2) for _ in range(20)]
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

        def reserve(index):
            barrier.wait(timeout=5)
            try:
                abuse_controls.reserve_provider_spend(
                    request_id=f"parallel-{index}",
                    amount_minor=210,
                    daily_cap_minor=420,
                    total_cap_minor=10_000,
                )
                return True
            except ProviderBudgetExceeded:
                return False

        with ThreadPoolExecutor(max_workers=8) as pool:
            outcomes = list(pool.map(reserve, range(8)))
        self.assertEqual(sum(outcomes), 2)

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
                main.check_car(main.CarRequest(vin=VIN), request)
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
            first = main.check_car(main.CarRequest(vin=VIN), self.request)
            self.assertEqual(first["status"], "short")
            second_request = main.Request({
                "type": "http",
                "method": "POST",
                "path": "/check-car",
                "headers": [],
                "client": ("192.0.2.31", 1234),
            })
            with self.assertRaises(main.HTTPException) as error:
                main.check_car(main.CarRequest(vin=VIN), second_request)

        self.assertEqual(error.exception.status_code, 429)
        self.assertEqual(provider.calls, 1)
        self.assertEqual(
            wallet.get_wallet_balance(account_id="free-short-report-user")["total_checks"],
            0,
        )

    def test_supplier_error_keeps_reservation_and_blocks_further_spend(self):
        class FailingProvider:
            calls = 0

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
                main.check_car(main.CarRequest(vin=VIN), self.request)
            with self.assertRaises(main.HTTPException) as budget_error:
                main.check_car(main.CarRequest(vin=VIN), second_request)

        self.assertEqual(provider_error.exception.status_code, 502)
        self.assertEqual(budget_error.exception.status_code, 429)
        self.assertEqual(provider.calls, 1)


if __name__ == "__main__":
    unittest.main()
