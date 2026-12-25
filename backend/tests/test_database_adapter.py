import os
import unittest
from unittest.mock import patch

from backend import database


class DatabaseAdapterUnitTests(unittest.TestCase):
    def test_sqlite_ddl_translation_is_postgres_compatible(self):
        statement = (
            "CREATE TABLE sample (id INTEGER PRIMARY KEY AUTOINCREMENT, "
            "email TEXT NOT NULL UNIQUE COLLATE NOCASE, amount INTEGER)"
        )
        translated = database._postgres_sql(statement)
        self.assertIn("id BIGSERIAL PRIMARY KEY", translated)
        self.assertNotIn("COLLATE NOCASE", translated)

    def test_question_placeholders_are_translated(self):
        self.assertEqual(
            database._postgres_sql("SELECT * FROM wallets WHERE account_id = ? AND paid_checks > ?"),
            "SELECT * FROM wallets WHERE account_id = %s AND paid_checks > %s",
        )

    def test_sqlite_remains_default_without_explicit_opt_in(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertEqual(database.configured_backend(), "sqlite")

    def test_postgres_requires_database_url(self):
        with patch.dict(os.environ, {"AUTOCHECK_DATABASE_BACKEND": "postgres"}, clear=True):
            with self.assertRaises(RuntimeError):
                database.configured_backend()


if __name__ == "__main__":
    unittest.main()
