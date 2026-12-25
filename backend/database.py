"""Small DB-API compatibility layer for SQLite development and PostgreSQL production.

Set AUTOCHECK_DATABASE_BACKEND=postgres and DATABASE_URL together only after
running the one-time SQLite-to-PostgreSQL migration and verifying row counts.
SQLite remains the default for local development and existing installations.
"""
from __future__ import annotations

import re
import sqlite3
from pathlib import Path
from typing import Any

try:
    import psycopg
    from psycopg.rows import dict_row
    from psycopg.pq import TransactionStatus
except ImportError:  # SQLite-only local environments may omit the PG driver.
    psycopg = None
    dict_row = None
    TransactionStatus = None

DATABASE_ERRORS: tuple[type[BaseException], ...] = (sqlite3.Error, OSError)
if psycopg is not None:
    DATABASE_ERRORS = (sqlite3.Error, psycopg.Error, OSError)


def configured_backend() -> str:
    import os
    backend = os.getenv("AUTOCHECK_DATABASE_BACKEND", "sqlite").strip().lower()
    if backend not in {"sqlite", "postgres"}:
        raise RuntimeError("AUTOCHECK_DATABASE_BACKEND must be sqlite or postgres")
    if backend == "postgres" and not os.getenv("DATABASE_URL", "").strip():
        raise RuntimeError("DATABASE_URL is required for PostgreSQL backend")
    if backend == "postgres" and psycopg is None:
        raise RuntimeError("Install psycopg[binary] to use PostgreSQL")
    return backend


def _postgres_sql(sql: str) -> str:
    sql = re.sub(r"\bINTEGER\s+PRIMARY\s+KEY\s+AUTOINCREMENT\b", "BIGSERIAL PRIMARY KEY", sql, flags=re.I)
    sql = re.sub(r"\s+COLLATE\s+NOCASE\b", "", sql, flags=re.I)
    sql = re.sub(r"\?", "%s", sql)
    return sql


class PostgresConnection:
    """Expose the subset of sqlite3.Connection used by this backend."""

    def __init__(self, dsn: str):
        self._connection = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)

    def execute(self, sql: str, parameters: tuple[Any, ...] | list[Any] = ()):
        pragma = re.fullmatch(r"\s*PRAGMA\s+table_info\((\w+)\)\s*;?\s*", sql, flags=re.I)
        if pragma:
            return self._connection.execute(
                "SELECT column_name AS name FROM information_schema.columns "
                "WHERE table_schema = current_schema() AND table_name = %s ORDER BY ordinal_position",
                (pragma.group(1),),
            )
        if re.match(r"\s*PRAGMA\s+(foreign_keys|journal_mode|busy_timeout)", sql, flags=re.I):
            return self._connection.execute("SELECT 1")
        if re.match(r"\s*BEGIN\s+IMMEDIATE\s*;?\s*$", sql, flags=re.I):
            self._connection.execute("BEGIN")
            # SQLite's BEGIN IMMEDIATE serializes writers before their reads.
            # A transaction-scoped advisory lock preserves that safety property.
            self._connection.execute("SELECT pg_advisory_xact_lock(724193850112)")
            return self._connection.execute("SELECT 1")
        return self._connection.execute(_postgres_sql(sql), tuple(parameters))

    def executescript(self, script: str) -> None:
        for statement in script.split(";"):
            if statement.strip():
                self.execute(statement)

    def commit(self) -> None:
        if self._connection.info.transaction_status != TransactionStatus.IDLE:
            self._connection.execute("COMMIT")

    def rollback(self) -> None:
        if self._connection.info.transaction_status != TransactionStatus.IDLE:
            self._connection.execute("ROLLBACK")

    def close(self) -> None:
        self._connection.close()

    def __enter__(self):
        return self

    def __exit__(self, exc_type, exc, traceback):
        try:
            if exc_type is None:
                self.commit()
            else:
                self.rollback()
        finally:
            self.close()
        return False


def connect(*, sqlite_path: str | Path, timeout: int = 15, configure_sqlite: bool = True):
    backend = configured_backend()
    if backend == "postgres":
        return PostgresConnection(__import__("os").environ["DATABASE_URL"].strip())
    path = Path(sqlite_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    connection = sqlite3.connect(path, timeout=timeout, isolation_level=None)
    connection.row_factory = sqlite3.Row
    if configure_sqlite:
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA journal_mode = WAL")
    else:
        connection.execute("PRAGMA busy_timeout = 1000")
    return connection


def table_columns(db, table_name: str) -> set[str]:
    return {row["name"] for row in db.execute(f"PRAGMA table_info({table_name})")}
