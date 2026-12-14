"""Database connection adapter for SQLite development and PostgreSQL production."""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path
from typing import Any


class _ClosingSQLiteConnection(sqlite3.Connection):
    def __exit__(self, exc_type, exc_value, traceback):
        try:
            return super().__exit__(exc_type, exc_value, traceback)
        finally:
            self.close()


class _PostgresConnection:
    def __init__(self, connection: Any):
        self._connection = connection

    @staticmethod
    def _sql(statement: str) -> str:
        sql = statement.replace("BEGIN IMMEDIATE", "BEGIN")
        sql = re.sub(
            r"INTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT",
            "BIGSERIAL PRIMARY KEY",
            sql,
            flags=re.IGNORECASE,
        )
        sql = re.sub(r"\s+COLLATE\s+NOCASE\b", "", sql, flags=re.IGNORECASE)
        return sql.replace("?", "%s")

    def execute(self, statement: str, parameters: Any = ()):
        # SQLite's BEGIN IMMEDIATE serializes wallet mutations before reading balances.
        # PostgreSQL has no equivalent; use a transaction-scoped advisory lock so
        # existing read/modify/write flows keep their atomic behavior across workers.
        if statement.strip().upper() == "BEGIN IMMEDIATE":
            self._connection.execute("BEGIN")
            self._connection.execute("SELECT pg_advisory_xact_lock(71420261214)")
            return self._connection.execute("SELECT 1")
        return self._connection.execute(self._sql(statement), parameters)

    def executescript(self, script: str) -> None:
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
        connection = sqlite3.connect(
            path,
            timeout=15,
            isolation_level=None,
            factory=_ClosingSQLiteConnection,
        )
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
