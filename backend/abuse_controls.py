"""Durable, SQLite-backed request throttling and provider spend budgets."""
from __future__ import annotations

import hashlib
import ipaddress
import logging
import os
import sqlite3
import threading
import time
from contextlib import contextmanager
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation, ROUND_CEILING

try:
    from . import wallet
except ImportError:
    import wallet

logger = logging.getLogger(__name__)

_READY_DATABASES: set[str] = set()
_READY_LOCK = threading.Lock()


class AbuseControlStorageError(Exception):
    """The durable abuse-control store is unavailable or misconfigured."""


class RateLimitExceeded(Exception):
    def __init__(self, retry_after: int):
        self.retry_after = retry_after


class ProviderBudgetExceeded(Exception):
    pass


class ProviderRequestConflict(Exception):
    pass


class ProviderRequestInProgress(Exception):
    pass


def _ensure_storage(db) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS request_rate_limits (
            action TEXT NOT NULL,
            client_hash TEXT NOT NULL,
            window_start INTEGER NOT NULL,
            request_count INTEGER NOT NULL,
            PRIMARY KEY (action, client_hash, window_start)
        )
        """
    )
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS provider_spend_reservations (
            request_id TEXT PRIMARY KEY,
            spend_day TEXT NOT NULL,
            amount_minor INTEGER NOT NULL CHECK (amount_minor >= 0),
            status TEXT NOT NULL CHECK (status IN ('reserved', 'settled')),
            request_hash TEXT,
            response_json TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )
        """
    )
    columns = {
        row["name"]
        for row in db.execute("PRAGMA table_info(provider_spend_reservations)")
    }
    if "request_hash" not in columns:
        db.execute("ALTER TABLE provider_spend_reservations ADD COLUMN request_hash TEXT")
    if "response_json" not in columns:
        db.execute("ALTER TABLE provider_spend_reservations ADD COLUMN response_json TEXT")
    db.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_provider_spend_day
        ON provider_spend_reservations(spend_day)
        """
    )


def _control_connection(path: str | None = None):
    database_path = str(path or wallet.DB_PATH)
    if database_path != ":memory:":
        wallet.DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(database_path, timeout=1, isolation_level=None)
    db.row_factory = sqlite3.Row
    db.execute("PRAGMA busy_timeout = 1000")
    return db


@contextmanager
def _opened_control_connection(path: str | None = None):
    db = _control_connection(path)
    try:
        yield db
    finally:
        db.close()


def _database_call(callback):
    try:
        database_path = str(wallet.DB_PATH)
        with _opened_control_connection(database_path) as db:
            if database_path not in _READY_DATABASES:
                with _READY_LOCK:
                    if database_path not in _READY_DATABASES:
                        # Serialize schema inspection and ALTER TABLE across workers.
                        db.execute("BEGIN IMMEDIATE")
                        try:
                            _ensure_storage(db)
                            db.commit()
                        except Exception:
                            db.rollback()
                            raise
                        _READY_DATABASES.add(database_path)
            return callback(db)
    except (sqlite3.Error, OSError) as error:
        raise AbuseControlStorageError(
            "Хранилище ограничений временно недоступно"
        ) from error


def check_rate_limit_available(
    *,
    action: str,
    client_ip: str,
    limit: int,
    window_seconds: int,
    now: float | None = None,
) -> None:
    """Read-only fast rejection; does not consume a request slot."""
    if limit < 1 or window_seconds < 1:
        raise ValueError("Rate-limit settings must be positive")
    current_time = int(time.time() if now is None else now)
    window_start = (current_time // window_seconds) * window_seconds
    client_hash = hashlib.sha256(client_ip.encode("utf-8")).hexdigest()

    def check(db) -> None:
        row = db.execute(
            """
            SELECT request_count FROM request_rate_limits
            WHERE action = ? AND client_hash = ? AND window_start = ?
            """,
            (action, client_hash, window_start),
        ).fetchone()
        if row is not None and row["request_count"] >= limit:
            raise RateLimitExceeded(window_start + window_seconds - current_time)

    _database_call(check)


def ensure_request_not_in_progress(*, request_id: str, request_hash: str) -> None:
    """Reject a known in-flight/indeterminate operation before new-request limits."""
    def check(db) -> None:
        row = db.execute(
            """
            SELECT request_hash, response_json FROM provider_spend_reservations
            WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if row is None:
            return
        if row["request_hash"] != request_hash:
            raise ProviderRequestConflict
        if not row["response_json"]:
            raise ProviderRequestInProgress

    _database_call(check)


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
        row = db.execute(
            """
            SELECT request_count FROM request_rate_limits
            WHERE action = ? AND client_hash = ? AND window_start = ?
            """,
            (action, client_hash, window_start),
        ).fetchone()
        if row is not None and row["request_count"] >= limit:
            raise RateLimitExceeded(window_start + window_seconds - current_time)

        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT request_count FROM request_rate_limits
            WHERE action = ? AND client_hash = ? AND window_start = ?
            """,
            (action, client_hash, window_start),
        ).fetchone()
        if row is not None and row["request_count"] >= limit:
            raise RateLimitExceeded(window_start + window_seconds - current_time)
        db.execute(
            "DELETE FROM request_rate_limits WHERE window_start < ?",
            (window_start - 7 * 24 * 60 * 60,),
        )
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
        if window_start % (24 * 60 * 60) < window_seconds:
            db.execute(
                "DELETE FROM request_rate_limits WHERE window_start < ?",
                (window_start - 7 * 24 * 60 * 60,),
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


def ensure_provider_budget_available(
    *,
    amount_minor: int,
    daily_cap_minor: int,
    total_cap_minor: int,
    now: datetime | None = None,
) -> None:
    """Reject exhausted budgets with a read-only check before rate-limit writes."""
    _reconcile_sidecar_results()
    if min(amount_minor, daily_cap_minor, total_cap_minor) <= 0:
        raise ValueError("Provider spend settings must be positive")
    current = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    day = current.date().isoformat()

    def check(db) -> None:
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
            raise ProviderBudgetExceeded

    _database_call(check)


def reserve_provider_spend(
    *,
    request_id: str,
    amount_minor: int,
    daily_cap_minor: int,
    total_cap_minor: int,
    request_hash: str | None = None,
    now: datetime | None = None,
) -> dict[str, object]:
    """Atomically reserve budget; reservations count as spend until safely settled."""
    _reconcile_sidecar_results()
    if min(amount_minor, daily_cap_minor, total_cap_minor) <= 0:
        raise ValueError("Provider spend settings must be positive")
    current = now or datetime.now(timezone.utc)
    current = current.astimezone(timezone.utc)
    day = current.date().isoformat()
    timestamp = current.isoformat()

    def reserve(db) -> None:
        previous = db.execute(
            """
            SELECT request_hash, response_json FROM provider_spend_reservations
            WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if previous is not None:
            if request_hash is not None and previous["request_hash"] != request_hash:
                raise ProviderRequestConflict
            if previous["response_json"]:
                return {"status": "completed", "response": _decode_json(previous["response_json"])}
            raise ProviderRequestInProgress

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
            raise ProviderBudgetExceeded

        db.execute("BEGIN IMMEDIATE")
        previous = db.execute(
            """
            SELECT request_hash, response_json FROM provider_spend_reservations
            WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if previous is not None:
            db.rollback()
            if request_hash is not None and previous["request_hash"] != request_hash:
                raise ProviderRequestConflict
            if previous["response_json"]:
                return {"status": "completed", "response": _decode_json(previous["response_json"])}
            raise ProviderRequestInProgress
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
                (request_id, spend_day, amount_minor, status, request_hash, created_at, updated_at)
            VALUES (?, ?, ?, 'reserved', ?, ?, ?)
            """,
            (request_id, day, amount_minor, request_hash, timestamp, timestamp),
        )
        db.commit()
        return {"status": "reserved"}

    return _database_call(reserve)


def _decode_json(payload: str) -> dict:
    import json
    return json.loads(payload)


def settle_provider_spend(
    *,
    request_id: str,
    request_hash: str | None = None,
    actual_amount_minor: int | None,
    response: dict | None = None,
) -> dict[str, object] | None:
    """Settle spend and persist its result atomically, falling back to a sidecar journal."""
    if actual_amount_minor is not None and actual_amount_minor < 0:
        actual_amount_minor = None
    timestamp = datetime.now(timezone.utc).isoformat()

    def settle(db) -> dict[str, object] | None:
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT amount_minor, response_json FROM provider_spend_reservations
            WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if row is None:
            db.rollback()
            raise AbuseControlStorageError("Резерв расхода не найден")
        if row["response_json"]:
            db.commit()
            return {"status": "completed", "response": _decode_json(row["response_json"])}
        amount = max(row["amount_minor"], actual_amount_minor or 0)
        db.execute(
            """
            UPDATE provider_spend_reservations
            SET amount_minor = ?, status = 'settled',
                response_json = COALESCE(?, response_json), updated_at = ?
            WHERE request_id = ?
            """,
            (
                amount,
                _encode_json(response) if response is not None else None,
                timestamp,
                request_id,
            ),
        )
        db.commit()
        return {"status": "completed", "response": response} if response is not None else None

    if response is None:
        _database_call(settle)
        return None

    try:
        result = _database_call(settle)
    except AbuseControlStorageError:
        if request_hash is None:
            raise
        logger.warning(
            "provider_result_sidecar_fallback request_id=%s",
            request_id,
        )
        _save_sidecar_result(
            request_id=request_id,
            request_hash=request_hash,
            response=response,
            actual_amount_minor=actual_amount_minor,
        )
        return {"status": "completed", "response": response, "budget_settled": False}
    return result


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


def _encode_json(response: dict) -> str:
    import json
    return json.dumps(response, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def _sidecar_path() -> str:
    path = wallet.DB_PATH
    return str(path.with_name(path.name + ".provider-results.sqlite3"))


def _save_sidecar_result(
    *,
    request_id: str,
    request_hash: str,
    response: dict,
    actual_amount_minor: int | None,
) -> None:
    try:
        with _opened_control_connection(_sidecar_path()) as db:
            db.execute(
                """
                CREATE TABLE IF NOT EXISTS provider_results (
                    request_id TEXT PRIMARY KEY,
                    request_hash TEXT NOT NULL,
                    response_json TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    actual_amount_minor INTEGER
                )
                """
            )
            columns = {
                row["name"] for row in db.execute("PRAGMA table_info(provider_results)")
            }
            if "request_hash" not in columns:
                db.execute(
                    "ALTER TABLE provider_results ADD COLUMN request_hash TEXT NOT NULL DEFAULT ''"
                )
            if "actual_amount_minor" not in columns:
                db.execute(
                    "ALTER TABLE provider_results ADD COLUMN actual_amount_minor INTEGER"
                )
            db.execute(
                """
                INSERT INTO provider_results
                    (request_id, request_hash, response_json, created_at, actual_amount_minor)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(request_id) DO UPDATE SET
                    request_hash = excluded.request_hash,
                    response_json = excluded.response_json,
                    actual_amount_minor = excluded.actual_amount_minor
                """,
                (
                    request_id,
                    request_hash,
                    _encode_json(response),
                    datetime.now(timezone.utc).isoformat(),
                    actual_amount_minor,
                ),
            )
    except (sqlite3.Error, OSError) as error:
        raise AbuseControlStorageError(
            "Не удалось сохранить результат проверки для безопасного повтора"
        ) from error


def _reconcile_sidecar_results() -> None:
    """Transfer fallback receipts and their actual provider cost into the primary ledger."""
    sidecar_path = _sidecar_path()
    if not os.path.exists(sidecar_path):
        return
    try:
        with _opened_control_connection(sidecar_path) as sidecar:
            sidecar.execute("BEGIN IMMEDIATE")
            try:
                sidecar.execute(
                    """
                    CREATE TABLE IF NOT EXISTS provider_results (
                        request_id TEXT PRIMARY KEY,
                        request_hash TEXT NOT NULL,
                        response_json TEXT NOT NULL,
                        created_at TEXT NOT NULL,
                        actual_amount_minor INTEGER
                    )
                    """
                )
                columns = {
                    row["name"] for row in sidecar.execute("PRAGMA table_info(provider_results)")
                }
                if "actual_amount_minor" not in columns:
                    sidecar.execute(
                        "ALTER TABLE provider_results ADD COLUMN actual_amount_minor INTEGER"
                    )
                receipts = sidecar.execute(
                    "SELECT request_id, request_hash, response_json, actual_amount_minor FROM provider_results"
                ).fetchall()
                if not receipts:
                    sidecar.commit()
                    return

                def apply_receipts(primary) -> None:
                    primary.execute("BEGIN IMMEDIATE")
                    for receipt in receipts:
                        row = primary.execute(
                            "SELECT request_hash, amount_minor FROM provider_spend_reservations WHERE request_id = ?",
                            (receipt["request_id"],),
                        ).fetchone()
                        if row is None or row["request_hash"] != receipt["request_hash"]:
                            raise AbuseControlStorageError("Не удалось сверить резерв бокового журнала")
                        actual = receipt["actual_amount_minor"] or 0
                        amount = max(row["amount_minor"], actual)
                        primary.execute(
                            """
                            UPDATE provider_spend_reservations
                            SET amount_minor = ?, status = 'settled',
                                response_json = COALESCE(response_json, ?), updated_at = ?
                            WHERE request_id = ?
                            """,
                            (amount, receipt["response_json"], datetime.now(timezone.utc).isoformat(), receipt["request_id"]),
                        )
                    primary.commit()

                _database_call(apply_receipts)
                sidecar.executemany(
                    "DELETE FROM provider_results WHERE request_id = ?",
                    [(receipt["request_id"],) for receipt in receipts],
                )
                sidecar.commit()
            except Exception:
                sidecar.rollback()
                raise
    except (sqlite3.Error, OSError) as error:
        raise AbuseControlStorageError("Не удалось сверить боковой журнал расходов") from error


def get_provider_result(*, request_id: str, request_hash: str) -> dict | None:
    try:
        _reconcile_sidecar_results()
    except AbuseControlStorageError:
        # A saved sidecar result remains replayable while the primary DB is down.
        pass

    def read_primary(db):
        row = db.execute(
            """
            SELECT request_hash, response_json FROM provider_spend_reservations
            WHERE request_id = ?
            """,
            (request_id,),
        ).fetchone()
        if row is None:
            return None
        if row["request_hash"] != request_hash:
            raise ProviderRequestConflict
        if row["response_json"]:
            return _decode_json(row["response_json"])
        return None

    try:
        result = _database_call(read_primary)
        if result is not None:
            return result
    except AbuseControlStorageError:
        result = None

    sidecar_path = _sidecar_path()
    if not os.path.exists(sidecar_path):
        return None

    try:
        with _opened_control_connection(sidecar_path) as db:
            try:
                row = db.execute(
                    "SELECT request_hash, response_json FROM provider_results WHERE request_id = ?",
                    (request_id,),
                ).fetchone()
            except sqlite3.Error:
                return None
            if row is None:
                return None
            if row["request_hash"] != request_hash:
                raise ProviderRequestConflict
            return _decode_json(row["response_json"])
    except sqlite3.Error:
        return None
