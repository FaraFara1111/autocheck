"""Database connection adapter for SQLite development and PostgreSQL production.

The adapter intentionally keeps the existing small DB-API surface used by the
wallet, auth, admin and Telegram modules. PostgreSQL is opt-in via DATABASE_URL;
without it, the existing SQLite behavior is unchanged.
"""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any


class _PostgresConnection:
    def __init__(self, connection: Any):
        self._connection = connection

    @staticmethod
    def _sql(statement: str) -> str:
        sql = statement.replace("BEGIN IMMEDIATE", "BEGIN")
        sql = re.sub(r"\\s+COLLATE\\s+NOCASE\\b", "", sql, flags=re.IGNORECASE)
        # Existing statements use qmark placeholders and do not contain SQL
        # question-mark operators. psycopg uses %s placeholders.
        return sql.replace("?", "%s")

    def execute(self, statement: str, parameters: Any = ()):
        return self._connection.execute(self._sql(statement), parameters)

    def executescript(self, script: str) -> None:
        # Schema scripts in this project contain ordinary DDL statements only.
        for statement in script.split(";"):
            statement = statement.strip()
            if statement:
                self.execute(statement)

    def commit(self) -> None:
        self._connection.commit()

    def rollback(self) -> None:
        self._connection.rollback()

    def close(self) -> None:
        self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc_value, traceback):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


def connect_database(sqlite_path: Path | str):
    """Return a connection for DATABASE_URL or the supplied SQLite file."""
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        path = Path(sqlite_path)
        path.parent.mkdir(parents=True, exist_ok=True)
        connection = sqlite3.connect(path, timeout=15, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
        return connection

    try:
        import psycopg
        from psycopg.rows import dict_row
    except ImportError as error:
        raise RuntimeError(
            "DATABASE_URL задан, но драйвер PostgreSQL psycopg не установлен"
        ) from error

    # DADA Cloud may provide postgres://; psycopg accepts postgresql://.
    normalized_url = database_url
    if normalized_url.startswith("postgres://"):
        normalized_url = "postgresql://" + normalized_url[len("postgres://"):]
    connection = psycopg.connect(
        normalized_url,
        row_factory=dict_row,
        autocommit=True,
        connect_timeout=10,
    )
    return _PostgresConnection(connection)
