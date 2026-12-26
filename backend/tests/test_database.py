import os
import uuid
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.database import _PostgresConnection, connect_database


class _FakePostgresConnection:
    def __init__(self):
        self.calls = []

    def execute(self, statement, parameters=()):
        self.calls.append((statement, parameters))
        return self

    def commit(self):
        self.calls.append(("COMMIT", ()))

    def rollback(self):
        self.calls.append(("ROLLBACK", ()))

    def close(self):
        self.calls.append(("CLOSE", ()))


class DatabaseAdapterTests(unittest.TestCase):
    def test_postgres_sql_translates_existing_sqlite_syntax(self):
        sql = _PostgresConnection._sql(
            "BEGIN IMMEDIATE; SELECT * FROM accounts WHERE email = ? COLLATE NOCASE"
        )
        self.assertEqual(
            sql,
            "BEGIN; SELECT * FROM accounts WHERE email = %s",
        )

    def test_postgres_schema_translates_autoincrement_primary_key(self):
        sql = _PostgresConnection._sql(
            "CREATE TABLE sample (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT)"
        )
        self.assertIn("id BIGSERIAL PRIMARY KEY", sql)

    def test_begin_immediate_uses_transaction_advisory_lock(self):
        raw = _FakePostgresConnection()
        connection = _PostgresConnection(raw)

        connection.execute("BEGIN IMMEDIATE")

        self.assertEqual(raw.calls[0][0], "BEGIN")
        self.assertEqual(
            raw.calls[1][0],
            "SELECT pg_advisory_xact_lock(71420261214)",
        )
        self.assertEqual(raw.calls[2][0], "SELECT 1")

    def test_executescript_translates_each_schema_statement(self):
        raw = _FakePostgresConnection()
        connection = _PostgresConnection(raw)

        connection.executescript(
            "CREATE TABLE sample (id INTEGER PRIMARY KEY AUTOINCREMENT);"
            "CREATE INDEX sample_id ON sample(id);"
        )

        self.assertEqual(len(raw.calls), 2)
        self.assertIn("BIGSERIAL PRIMARY KEY", raw.calls[0][0])
        self.assertEqual(raw.calls[1][0], "CREATE INDEX sample_id ON sample(id)")

    def test_real_postgres_auth_wallet_and_telegram_schema(self):
        database_url = os.getenv("TEST_POSTGRES_URL")
        if not database_url:
            self.skipTest("TEST_POSTGRES_URL is not configured")

        from backend.auth import login_account, register_account
        from backend.telegram_bot import initialize_telegram_storage
        from backend.wallet import get_wallet_balance, initialize_wallet_storage

        email = f"postgres-{uuid.uuid4().hex}@example.test"
        with patch.dict(os.environ, {"DATABASE_URL": database_url}):
            initialize_wallet_storage()
            account = register_account(email=email, password="correct-horse-battery")
            logged_in = login_account(email=email.upper(), password="correct-horse-battery")
            balance = get_wallet_balance(account_id=account["account_id"])
            initialize_telegram_storage()

            self.assertEqual(logged_in["account_id"], account["account_id"])
            self.assertEqual(balance["total_checks"], 0)

            from backend.wallet import _connect
            with _connect() as db:
                tables = {
                    row["table_name"]
                    for row in db.execute(
                        "SELECT table_name FROM information_schema.tables WHERE table_schema = 'public'"
                    ).fetchall()
                }
            self.assertTrue({"accounts", "auth_sessions", "wallets", "telegram_report_jobs"}.issubset(tables))

    def test_real_postgres_wallet_admin_and_telegram_workflows(self):
        database_url = os.getenv("TEST_POSTGRES_URL")
        if not database_url:
            self.skipTest("TEST_POSTGRES_URL is not configured")

        from backend.auth import register_account
        from backend.admin import adjust_user_wallet, get_admin_overview
        from backend.payment_orders import create_payment_order, settle_payment_order
        from backend.wallet import (
            create_promo_code, redeem_promo_code, get_wallet_balance,
            reserve_daily_short_check, release_daily_short_check,
        )
        from backend.wallet_charges import consume_check
        from backend.telegram_bot import (
            initialize_telegram_storage, _get_or_create_user,
            _set_pending_action, _get_pending_action, _record_report_charge,
        )

        suffix = uuid.uuid4().hex
        email = f"pg-workflow-{suffix}@example.test"
        account_id = None
        with patch.dict(os.environ, {"DATABASE_URL": database_url}):
            account = register_account(email=email, password="correct-horse-battery")
            account_id = account["account_id"]

            payment_order = create_payment_order(account_id=account_id)
            first_settlement = settle_payment_order(
                transaction_id=payment_order["transaction_id"],
                operation_id=f"moneta-pg-{suffix}",
            )
            duplicate_settlement = settle_payment_order(
                transaction_id=payment_order["transaction_id"],
                operation_id=f"moneta-pg-{suffix}",
            )
            self.assertFalse(first_settlement["already_paid"])
            self.assertTrue(duplicate_settlement["already_paid"])
            self.assertEqual(
                get_wallet_balance(account_id=account_id)["paid_checks"], 1
            )
            from backend.wallet import _connect
            with _connect() as db:
                payment_ledger_count = db.execute(
                    """SELECT COUNT(*) AS count FROM wallet_ledger
                       WHERE account_id = ? AND entry_type = 'payment_purchase'""",
                    (account_id,),
                ).fetchone()["count"]
                accounting_count = db.execute(
                    """SELECT COUNT(*) AS count FROM payment_accounting
                       WHERE transaction_id = ?""",
                    (payment_order["transaction_id"],),
                ).fetchone()["count"]
            self.assertEqual(payment_ledger_count, 1)
            self.assertEqual(accounting_count, 1)

            adjusted = adjust_user_wallet(
                email=email.upper(), bucket="paid_checks", delta=2,
                reason="PostgreSQL integration test",
            )
            self.assertEqual(adjusted["balance"]["paid_checks"], 2)

            code = f"PG{suffix[:20]}"
            create_promo_code(code=code, gift_checks=1, label="integration")
            redeemed = redeem_promo_code(account_id=account_id, code=code.lower())
            self.assertEqual(redeemed["balance"]["gift_checks"], 1)

            first_charge = consume_check(account_id=account_id, idempotency_key=f"job-{suffix}")
            duplicate_charge = consume_check(account_id=account_id, idempotency_key=f"job-{suffix}")
            self.assertFalse(first_charge["already_charged"])
            self.assertTrue(duplicate_charge["already_charged"])
            self.assertEqual(duplicate_charge["charged_from"], "gift")
            self.assertEqual(get_wallet_balance(account_id=account_id)["paid_checks"], 2)

            self.assertEqual(reserve_daily_short_check(account_id=account_id, daily_limit=3), 2)
            self.assertEqual(reserve_daily_short_check(account_id=account_id, daily_limit=3), 1)
            self.assertEqual(reserve_daily_short_check(account_id=account_id, daily_limit=3), 0)
            with self.assertRaises(ValueError):
                reserve_daily_short_check(account_id=account_id, daily_limit=3)
            release_daily_short_check(account_id=account_id)

            initialize_telegram_storage()
            telegram_user_id = int(suffix[:12], 16)
            self.assertEqual(
                _get_or_create_user(telegram_user_id, telegram_user_id),
                f"telegram:{telegram_user_id}",
            )
            _set_pending_action(telegram_user_id, "short")
            self.assertEqual(_get_pending_action(telegram_user_id), "short")
            self.assertTrue(_record_report_charge(
                charge_id=f"charge-{suffix}", order_id=f"order-{suffix}",
                account_id=account_id,
            ))

            overview = get_admin_overview()
            self.assertGreaterEqual(overview["users_total"], 1)
            self.assertGreaterEqual(overview["wallet_operations"], 2)

    def test_sqlite_remains_default_without_database_url(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "nested" / "test.sqlite3"
            with patch.dict(os.environ, {}, clear=True):
                connection = connect_database(path)
            self.assertIsInstance(connection, sqlite3.Connection)
            with connection:
                connection.execute("CREATE TABLE sample (id INTEGER PRIMARY KEY, value TEXT)")
                connection.execute("INSERT INTO sample(value) VALUES (?)", ("ok",))
                row = connection.execute("SELECT value FROM sample").fetchone()
                self.assertEqual(row["value"], "ok")
            self.assertTrue(path.exists())


if __name__ == "__main__":
    unittest.main()



class DatabaseHealthEndpointTests(unittest.TestCase):
    def test_health_endpoint_executes_query_and_reports_postgresql(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from backend import main as app_module

        class FakeDatabase:
            def __enter__(self):
                return self

            def __exit__(self, exc_type, exc_value, traceback):
                return False

            def execute(self, statement):
                self.statement = statement
                return self

            def fetchone(self):
                return {"connection_ok": 1}

        fake_db = FakeDatabase()
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://example.invalid/test"}):
            with patch.object(app_module, "initialize_auth_storage") as auth_init:
                with patch.object(app_module, "initialize_telegram_storage") as telegram_init:
                    with patch("backend.wallet._connect", return_value=fake_db):
                        response = TestClient(app_module.app).get("/health/database")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {
            "status": "healthy",
            "database": "postgresql",
            "query": "ok",
        })
        self.assertEqual(fake_db.statement, "SELECT 1 AS connection_ok")
        auth_init.assert_called_once()
        telegram_init.assert_called_once()

    def test_health_endpoint_returns_503_when_database_fails(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from backend import main as app_module

        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://example.invalid/test"}):
            with patch.object(app_module, "initialize_auth_storage", side_effect=RuntimeError("offline")):
                response = TestClient(app_module.app).get("/health/database")

        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json(), {"detail": "Database connection failed"})


    def test_health_endpoint_logs_stage_and_redacts_database_credentials(self):
        from fastapi.testclient import TestClient
        from unittest.mock import patch
        from backend import main as app_module

        failure = RuntimeError(
            "could not connect to postgresql://dbuser:topsecret@db.example/app "
            "password=anothersecret"
        )
        with patch.dict(os.environ, {"DATABASE_URL": "postgresql://hidden"}):
            with patch.object(app_module, "initialize_auth_storage", side_effect=failure):
                with self.assertLogs(level="ERROR") as captured:
                    response = TestClient(app_module.app).get("/health/database")

        self.assertEqual(response.status_code, 503)
        output = "\n".join(captured.output)
        self.assertIn("stage=auth_schema_initialization", output)
        self.assertIn("error_type=RuntimeError", output)
        self.assertNotIn("topsecret", output)
        self.assertNotIn("anothersecret", output)
        self.assertNotIn("dbuser", output)
