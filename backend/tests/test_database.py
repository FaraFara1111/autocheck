import os
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from backend.database import _PostgresConnection, connect_database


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
