"""One-time, fail-closed migration from AutoCheck SQLite to PostgreSQL.

Run only after taking a SQLite backup and provisioning an EMPTY PostgreSQL DB:
  DATABASE_URL=... python -m backend.migrate_sqlite_to_postgres --sqlite-path ...
The script never changes AUTOCHECK_DATABASE_BACKEND and never deletes SQLite.
"""
from __future__ import annotations

import argparse
import os
import sqlite3
from collections import defaultdict
from pathlib import Path

import psycopg
from psycopg import sql

from .database import _postgres_sql


def _quote_sqlite_identifier(value: str) -> str:
    return '"' + value.replace('"', '""') + '"'


def _ordered_tables(source: sqlite3.Connection) -> list[str]:
    names = [
        row["name"]
        for row in source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' "
            "AND name NOT LIKE 'sqlite_%' ORDER BY name"
        )
    ]
    dependencies: dict[str, set[str]] = defaultdict(set)
    for name in names:
        for fk in source.execute(f"PRAGMA foreign_key_list({_quote_sqlite_identifier(name)})"):
            parent = fk["table"]
            if parent in names and parent != name:
                dependencies[name].add(parent)
    ordered: list[str] = []
    remaining = set(names)
    while remaining:
        ready = sorted(name for name in remaining if not (dependencies[name] & remaining))
        if not ready:
            raise RuntimeError("Foreign-key cycle detected; refusing automatic migration")
        ordered.extend(ready)
        remaining.difference_update(ready)
    return ordered


def migrate(sqlite_path: Path, database_url: str) -> dict[str, int]:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite source database not found: {sqlite_path}")
    source = sqlite3.connect(sqlite_path)
    source.row_factory = sqlite3.Row
    integrity = source.execute("PRAGMA integrity_check").fetchone()[0]
    if integrity != "ok":
        source.close()
        raise RuntimeError(f"SQLite integrity check failed: {integrity}")
    foreign_key_errors = source.execute("PRAGMA foreign_key_check").fetchall()
    if foreign_key_errors:
        source.close()
        raise RuntimeError("SQLite foreign-key check failed; refusing migration")
    target = psycopg.connect(database_url, autocommit=True)
    try:
        existing = target.execute(
            "SELECT table_name FROM information_schema.tables "
            "WHERE table_schema = current_schema() AND table_type = 'BASE TABLE'"
        ).fetchall()
        if existing:
            raise RuntimeError(
                "Target PostgreSQL schema is not empty. Refusing to overwrite existing data."
            )

        tables = _ordered_tables(source)
        ddl_by_table = {}
        for name in tables:
            row = source.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                (name,),
            ).fetchone()
            if row is None or not row["sql"]:
                raise RuntimeError(f"Missing CREATE TABLE statement for {name}")
            ddl_by_table[name] = _postgres_sql(row["sql"])

        with target.transaction():
            for name in tables:
                target.execute(ddl_by_table[name])

            counts: dict[str, int] = {}
            for name in tables:
                quoted = _quote_sqlite_identifier(name)
                columns = [
                    row["name"]
                    for row in source.execute(f"PRAGMA table_info({quoted})")
                ]
                if not columns:
                    raise RuntimeError(f"No columns found for {name}")
                column_sql = sql.SQL(", ").join(sql.Identifier(c) for c in columns)
                placeholders = sql.SQL(", ").join(sql.Placeholder() for _ in columns)
                insert = sql.SQL("INSERT INTO {} ({}) VALUES ({})").format(
                    sql.Identifier(name), column_sql, placeholders
                )
                rows = source.execute(f"SELECT * FROM {quoted}").fetchall()
                if rows:
                    target.cursor().executemany(insert, [tuple(row) for row in rows])
                counts[name] = len(rows)

            # Recreate user-defined indexes after all data has been copied.
            indexes = source.execute(
                "SELECT sql FROM sqlite_master WHERE type='index' "
                "AND sql IS NOT NULL ORDER BY name"
            ).fetchall()
            for row in indexes:
                target.execute(_postgres_sql(row["sql"]))

            # Advance BIGSERIAL sequences to the highest copied primary-key value.
            for name in tables:
                columns = source.execute(
                    f"PRAGMA table_info({_quote_sqlite_identifier(name)})"
                ).fetchall()
                serial_columns = [
                    row["name"] for row in columns
                    if row["pk"] and "INT" in str(row["type"]).upper()
                    and source.execute(
                        "SELECT sql FROM sqlite_master WHERE type='table' AND name=?",
                        (name,),
                    ).fetchone()["sql"].upper().find("AUTOINCREMENT") >= 0
                ]
                for column in serial_columns:
                    sequence = target.execute(
                        "SELECT pg_get_serial_sequence(%s, %s)",
                        (name, column),
                    ).fetchone()[0]
                    if sequence:
                        maximum = target.execute(
                            sql.SQL("SELECT MAX({}) FROM {}").format(
                                sql.Identifier(column), sql.Identifier(name)
                            )
                        ).fetchone()[0]
                        if maximum is not None:
                            target.execute(
                                "SELECT setval(%s::regclass, %s, true)",
                                (sequence, maximum),
                            )

            for name, expected in counts.items():
                actual = target.execute(
                    sql.SQL("SELECT COUNT(*) FROM {}").format(sql.Identifier(name))
                ).fetchone()[0]
                if actual != expected:
                    raise RuntimeError(
                        f"Row-count mismatch for {name}: SQLite={expected}, PostgreSQL={actual}"
                    )
        return counts
    finally:
        source.close()
        target.close()


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sqlite-path", required=True, type=Path)
    args = parser.parse_args()
    database_url = os.getenv("DATABASE_URL", "").strip()
    if not database_url:
        raise SystemExit("DATABASE_URL must point to a new, empty PostgreSQL database")
    counts = migrate(args.sqlite_path, database_url)
    print("Migration complete. Verified rows:")
    for name, count in sorted(counts.items()):
        print(f"  {name}: {count}")


if __name__ == "__main__":
    main()
