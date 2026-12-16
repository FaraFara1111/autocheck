"""Durable, SQLite-backed request throttling and provider spend budgets."""
from __future__ import annotations

import hashlib
import ipaddress
import os
import sqlite3
import time
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING

try:
    from .wallet import _connect
except ImportError:
    from wallet import _connect


class AbuseControlStorageError(Exception):
    """The durable abuse-control store is unavailable or misconfigured."""


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class ProviderBudgetExceeded(Exception):
    pass


def _ensure_storage(db) -> None:
    db.executescript(
        """
        CREATE TABLE IF NOT EXISTS request_rate_limits (
            action TEXT NOT NULL,
            client_hash TEXT NOT NULL,
            window_start INTEGER NOT NULL,
            request_count INTEGER NOT NULL,
            PRIMARY KEY (action, client_hash, window_start)
        );

        CREATE TABLE IF NOT EXISTS provider_spend_reservations (
            request_id TEXT PRIMARY KEY,
            spend_day TEXT NOT NULL,
            amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
            status TEXT NOT NULL CHECK (status IN ('reserved', 'settled')),
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_provider_spend_day
            ON provider_spend_reservations(spend_day);
        """
    )


def _database_call(callback):
    try:
        with _connect() as db:
            _ensure_storage(db)
            return callback(db)
    except (sqlite3.Error, OSError) as error:
        raise AbuseControlStorageError(
            "Хранилище ограничений временно недоступно"
        ) from error


def check_rate_limit(
    *,
    action: str,
    client_ip: str,
    limit: int,
    window_seconds: int,
    now: float | None = None,
) -> None:
    if limit < 1 or window_seconds < 1:
        raise ValueError("Rate-limit settings must be positive")
    current_time = int(time.time() if now is None else now)
    bucket = current_time // window_seconds
    window_start = bucket * window_seconds
    client_hash = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()

    def update(db) -> None:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM request_rate_limits WHERE window_start < ?",
            (window_start - 7 * 24 * 60 * 60,),
        )
        row = db.execute(
            """
            SELECT request_count FROM request_rate_limits
            WHERE action = ? AND client_hash = ? AND window_start = ?
            """,
            (action, client_hash, window_start),
        ).fetchone()
        if row is not None and row["request_count"] >= limit:
            db.rollback()
            raise RateLimitExceeded(window_start + window_seconds - current_time)
        if row is None:
            db.execute(
                """
                INSERT INTO request_rate_limits
                    (action, client_hash, window_start, request_count)
                VALUES (?, ?, ?, 1)
                """,
                (action, client_hash, window_start),
            )
        else:
            db.execute(
                """
                UPDATE request_rate_limits SET request_count = request_count + 1
                WHERE action = ? AND client_hash = ? AND window_start = ?
                """,
                (action, client_hash, window_start),
            )
        db.commit()

    _database_call(update)


def _money_to_minor(value: str, *, setting: str) -> int:
    try:
        amount = Decimal(value)
    except (InvalidOperation, TypeError) as error:
        raise AbuseControlStorageError(f"Некорректная настройка {setting}") from error
    if not amount.is_finite() or amount < 0 or amount > Decimal("92233720368547758.07"):
        raise AbuseControlStorageError(f"Некорректная настройка {setting}")
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_CEILING))


def configured_budget() -> tuple[int, int, int]:
    try:
        unit_cost = _money_to_minor(
            os.getenv("AUTOCHECK_SHORT_CHECK_COST_RUB", "2.10"),
            setting="AUTOCHECK_SHORT_CHECK_COST_RUB",
        )
        daily_cap = _money_to_minor(
            os.getenv("AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB", "100.00"),
            setting="AUTOCHECK_PROVIDER_DAILY_BUDGET_RUB",
        )
        total_cap = _money_to_minor(
            os.getenv("AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB", "1000.00"),
            setting="AUTOCHECK_PROVIDER_TOTAL_BUDGET_RUB",
        )
    except AbuseControlStorageError:
        raise
    if unit_cost <= 0 or daily_cap <= 0 or total_cap <= 0:
        raise AbuseControlStorageError("Настройки лимитов расходов должны быть больше нуля")
    return unit_cost, daily_cap, total_cap


def reserve_provider_spend(
    *,
    request_id: str,
    amount_minor: int,
    daily_cap_minor: int,
    total_cap_minor: int,
    now: datetime | None = None,
) -> None:
    """Atomically reserve budget; reservations count as spend until safely settled."""
    if min(amount_minor, daily_cap_minor, total_cap_minor) <= 0:
        raise ValueError("Provider spend settings must be positive")
    current = now or datetime.now(timezone.utc)
    current = current.astimezone(timezone.utc)
    day = current.date().isoformat()
    timestamp = current.isoformat()

    def reserve(db) -> None:
        db.execute("BEGIN IMMEDIATE")
        daily = db.execute(
            """
            SELECT COALESCE(SUM(amount_minor), 0) AS total
            FROM provider_spend_reservations WHERE spend_day = ?
            """,
            (day,),
        ).fetchone()["total"]
        lifetime = db.execute(
            "SELECT COALESCE(SUM(amount_minor), 0) AS total FROM provider_spend_reservations"
        ).fetchone()["total"]
        if daily + amount_minor > daily_cap_minor or lifetime + amount_minor > total_cap_minor:
            db.rollback()
            raise ProviderBudgetExceeded
        db.execute(
            """
            INSERT INTO provider_spend_reservations
                (request_id, spend_day, amount_minor, status, created_at, updated_at)
            VALUES (?, ?, ?, 'reserved', ?, ?)
            """,
            (request_id, day, amount_minor, timestamp, timestamp),
        )
        db.commit()

    _database_call(reserve)


def settle_provider_spend(*, request_id: str, actual_amount_minor: int | None) -> None:
    """Settle a reservation, never decreasing it below its conservative estimate."""
    if actual_amount_minor is not None and actual_amount_minor < 0:
        actual_amount_minor = None
    timestamp = datetime.now(timezone.utc).isoformat()

    def settle(db) -> None:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT amount_minor FROM provider_spend_reservations
            WHERE request_id = ? AND status = 'reserved'
            """,
            (request_id,),
        ).fetchone()
        if row is not None:
            amount = max(row["amount_minor"], actual_amount_minor or 0)
            db.execute(
                """
                UPDATE provider_spend_reservations
                SET amount_minor = ?, status = 'settled', updated_at = ?
                WHERE request_id = ? AND status = 'reserved'
                """,
                (amount, timestamp, request_id),
            )
        db.commit()

    _database_call(settle)


def release_provider_spend(*, request_id: str) -> None:
    """Release a reservation only when no provider request was made."""
    def release(db) -> None:
        db.execute("BEGIN IMMEDIATE")
        db.execute(
            "DELETE FROM provider_spend_reservations WHERE request_id = ? AND status = 'reserved'",
            (request_id,),
        )
        db.commit()

    _database_call(release)


def provider_price_to_minor(price: object) -> int | None:
    if price is None or isinstance(price, bool):
        return None
    try:
        amount = Decimal(str(price))
    except (InvalidOperation, ValueError):
        return None
    if not amount.is_finite() or amount < 0 or amount > Decimal("92233720368547758.07"):
        return None
    return int((amount * 100).quantize(Decimal("1"), rounding=ROUND_CEILING))


def client_address(request, *, trusted_proxies: str | None = None) -> str:
    """Resolve the client IP; only consult forwarding headers from trusted peers."""
    raw_remote = request.client.host if request.client else ""
    try:
        remote = ipaddress.ip_address(raw_remote)
    except ValueError:
        return "unknown"

    configured = (
        os.getenv("AUTOCHECK_TRUSTED_PROXIES", "")
        if trusted_proxies is None
        else trusted_proxies
    )
    try:
        networks = [
            ipaddress.ip_network(entry.strip(), strict=False)
            for entry in configured.split(",")
            if entry.strip()
        ]
    except ValueError as error:
        raise AbuseControlStorageError("Некорректная настройка AUTOCHECK_TRUSTED_PROXIES") from error

    def is_trusted(address) -> bool:
        return any(address.version == network.version and address in network for network in networks)

    if not is_trusted(remote):
        return str(remote)

    forwarded = request.headers.get("x-forwarded-for", "")
    if not forwarded:
        return str(remote)
    try:
        chain = [ipaddress.ip_address(item.strip()) for item in forwarded.split(",")]
    except ValueError:
        return str(remote)

    chain.append(remote)
    while len(chain) > 1 and is_trusted(chain[-1]):
        chain.pop()
    return str(chain[-1])


def client_network_key(address: str) -> str:
    """Group IPv6 clients by /64 while retaining individual IPv4 addresses."""
    if address == "unknown":
        return "unknown"
    parsed = ipaddress.ip_address(address)
    prefix = 64 if parsed.version == 6 else parsed.max_prefixlen
    return str(ipaddress.ip_network(f"{parsed}/{prefix}", strict=False))
