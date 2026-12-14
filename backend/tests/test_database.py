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
