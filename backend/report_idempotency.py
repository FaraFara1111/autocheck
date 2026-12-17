"""Persistent idempotency state for full-report purchases."""
from __future__ import annotations

import hashlib
import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    from .wallet import _connect, initialize_wallet_storage
    from .wallet_charges import _consume_check_in_transaction, _create_charge_storage, _settle_check_reservation_in_transaction, _release_check_reservation_in_transaction, _create_reservation_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage
    from wallet_charges import _consume_check_in_transaction, _create_charge_storage, _settle_check_reservation_in_transaction, _release_check_reservation_in_transaction, _create_reservation_storage

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
PROCESSING_LEASE = timedelta(minutes=15)
MAX_ACCOUNT_PURCHASE_RECORDS = 5_000
MAX_GLOBAL_PURCHASE_RECORDS = 100_000


class InsufficientWalletBalanceError(ValueError):
    """Raised when a new purchase slot is requested without available checks."""



def validate_idempotency_key(key: str | None) -> str:
    if key is None or not IDEMPOTENCY_KEY_PATTERN.fullmatch(key):
        raise ValueError("Требуется корректный заголовок Idempotency-Key длиной до 128 символов")
    return key


def _ensure_storage(db) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS full_report_requests (
            account_id TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            request_hash TEXT NOT NULL,
            status TEXT NOT NULL CHECK (status IN ('processing', 'completed', 'failed')),
            owner_token TEXT,
            lease_expires_at TEXT,
            response_json TEXT,
            error_status INTEGER,
            error_detail TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (account_id, idempotency_key)
        )
        """
    )
    db.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_report_completed_payload_updated
        ON full_report_requests(updated_at)
        WHERE status = 'completed' AND response_json IS NOT NULL
        """
    )

def _ensure_purchase_slot_storage(db) -> None:
    db.execute(
        """
        CREATE TABLE IF NOT EXISTS full_report_purchase_slots (
            account_id TEXT NOT NULL,
            request_hash TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            pending_refresh_key TEXT,
            updated_at TEXT NOT NULL,
            PRIMARY KEY (account_id, request_hash)
        )
        """
    )
    columns = {row["name"] for row in db.execute("PRAGMA table_info(full_report_purchase_slots)")}
    if "pending_refresh_key" not in columns:
        try:
            db.execute("ALTER TABLE full_report_purchase_slots ADD COLUMN pending_refresh_key TEXT")
        except Exception:
            # Multiple workers may initialize this migration simultaneously.
            # Ignore only the race where another worker added the column first.
            columns = {row["name"] for row in db.execute("PRAGMA table_info(full_report_purchase_slots)")}
            if "pending_refresh_key" not in columns:
                raise
    db.execute(
        """
        CREATE INDEX IF NOT EXISTS idx_full_report_purchase_slots_account_key
        ON full_report_purchase_slots(account_id, idempotency_key)
        """
    )


def report_request_hash(*, vin: str | None, plate: str | None) -> str:
    """Return the canonical request fingerprint shared by key preparation and execution."""
    # Match the canonical values accepted by CarRequest: trim and uppercase,
    # and treat an empty optional plate/VIN exactly like a missing value.
    normalized_vin = vin.strip().upper() if isinstance(vin, str) and vin.strip() else None
    normalized_plate = re.sub(r"[\s-]", "", plate.strip().upper()) if isinstance(plate, str) and plate.strip() else None
    # ApiPoint prioritizes VIN and ignores plate when VIN is present; these
    # equivalent inputs must resolve to one purchase slot.
    if normalized_vin:
        normalized_plate = None
    payload = json.dumps(
        {"vin": normalized_vin, "plate": normalized_plate},
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def prepare_report_idempotency_key(
    *,
    account_id: str,
    request_hash: str,
    force_refresh: bool = False,
) -> str:
    """Return the safe replay key, or rotate it for an explicit fresh purchase.

    A completed purchase remains replayable until the user explicitly requests
    a refresh. Once its payload expires, a new key is issued automatically;
    the old completed row remains as a non-billable audit/idempotency tombstone.
    """
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный идентификатор аккаунта")
    initialize_wallet_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        _ensure_storage(db)
        _ensure_purchase_slot_storage(db)
        db.execute("BEGIN IMMEDIATE")
        # Reclaim abandoned preparation slots and old failed attempts. Completed
        # request rows are retained as non-billable tombstones even when their
        # active vehicle slot is rotated for an explicit refresh.
        retention_cutoff = (datetime.now(timezone.utc) - timedelta(days=90)).isoformat()
        # Expire bulky payloads before resolving the active slot. This lets the
        # first request after the retention window receive a fresh key directly,
        # rather than failing once with HTTP 410 before a later retry can rotate.
        db.execute(
            """
            UPDATE full_report_requests
            SET response_json = NULL, updated_at = ?
            WHERE status = 'completed' AND response_json IS NOT NULL
              AND updated_at < ?
            """,
            (now, retention_cutoff),
        )
        db.execute(
            """
            DELETE FROM full_report_purchase_slots
            WHERE updated_at < ?
              AND NOT EXISTS (
                  SELECT 1 FROM full_report_requests r
                  WHERE r.account_id = full_report_purchase_slots.account_id
                    AND r.idempotency_key = full_report_purchase_slots.idempotency_key
                    AND r.status IN ('processing', 'completed')
              )
            """,
            (retention_cutoff,),
        )
        db.execute(
            """
            DELETE FROM full_report_requests
            WHERE status = 'failed' AND updated_at < ?
              AND NOT EXISTS (
                  SELECT 1 FROM full_report_purchase_slots s
                  WHERE s.account_id = full_report_requests.account_id
                    AND s.idempotency_key = full_report_requests.idempotency_key
              )
            """,
            (retention_cutoff,),
        )
        row = db.execute(
            """
            SELECT idempotency_key, pending_refresh_key FROM full_report_purchase_slots
            WHERE account_id = ? AND request_hash = ?
            """,
            (account_id, request_hash),
        ).fetchone()
        if row is not None:
            existing_key = row["idempotency_key"]
            pending_refresh_key = row["pending_refresh_key"]
            if pending_refresh_key:
                pending_request = db.execute(
                    """
                    SELECT status FROM full_report_requests
                    WHERE account_id = ? AND idempotency_key = ?
                    """,
                    (account_id, pending_refresh_key),
                ).fetchone()
                pending_status = pending_request["status"] if pending_request else None
                if pending_status == "completed":
                    # A completed pending request should become the active
                    # replay target; completion normally performs this atomically.
                    db.execute(
                        """
                        UPDATE full_report_purchase_slots
                        SET idempotency_key = ?, pending_refresh_key = NULL, updated_at = ?
                        WHERE account_id = ? AND request_hash = ? AND pending_refresh_key = ?
                        """,
                        (pending_refresh_key, now, account_id, request_hash, pending_refresh_key),
                    )
                    db.commit()
                    return pending_refresh_key
                if pending_status == "failed":
                    # A failed refresh never replaces the previous paid report.
                    db.execute(
                        """
                        UPDATE full_report_purchase_slots
                        SET pending_refresh_key = NULL, updated_at = ?
                        WHERE account_id = ? AND request_hash = ? AND pending_refresh_key = ?
                        """,
                        (now, account_id, request_hash, pending_refresh_key),
                    )
                    pending_refresh_key = None
                elif force_refresh:
                    # Reuse a prepared/in-flight refresh. Ordinary prepares
                    # continue replaying the old paid report.
                    db.commit()
                    return pending_refresh_key
            previous_request = db.execute(
                """
                SELECT status, response_json FROM full_report_requests
                WHERE account_id = ? AND idempotency_key = ?
                """,
                (account_id, existing_key),
            ).fetchone()
            if previous_request is None or previous_request["status"] not in {"failed", "completed"}:
                # Missing/processing requests must keep their key: rotating
                # here could create a second provider call while one is active.
                db.commit()
                return existing_key
            rotate_completed = (
                previous_request["status"] == "completed"
                and (force_refresh or previous_request["response_json"] is None)
            )
            if previous_request["status"] == "completed" and not rotate_completed:
                db.commit()
                return existing_key
            if (
                previous_request["status"] == "completed"
                and previous_request["response_json"] is None
                and pending_refresh_key
            ):
                # If the old payload has expired, a previously confirmed
                # pending refresh is now the only usable result path.
                db.commit()
                return pending_refresh_key

            # A fresh billable purchase requires an available check. Check this
            # before changing the active slot, so a 402 never strands the user.
            balance = db.execute(
                """
                SELECT COALESCE(paid_checks, 0) + COALESCE(gift_checks, 0) AS total_checks
                FROM wallets WHERE account_id = ?
                """,
                (account_id,),
            ).fetchone()
            if balance is None or balance["total_checks"] < 1:
                db.rollback()
                raise InsufficientWalletBalanceError(
                    "Недостаточно проверок на балансе для подготовки полного отчёта"
                )
            replacement_key = uuid.uuid4().hex
            if force_refresh and previous_request["status"] == "completed":
                # Keep the paid report as the active replay target until the
                # caller actually claims the new key. This prevents a normal
                # concurrent prepare from accidentally starting the refresh.
                db.execute(
                    """
                    UPDATE full_report_purchase_slots
                    SET pending_refresh_key = ?, updated_at = ?
                    WHERE account_id = ? AND request_hash = ? AND idempotency_key = ?
                    """,
                    (replacement_key, now, account_id, request_hash, existing_key),
                )
            else:
                db.execute(
                    """
                    UPDATE full_report_purchase_slots
                    SET idempotency_key = ?, pending_refresh_key = NULL, updated_at = ?
                    WHERE account_id = ? AND request_hash = ? AND idempotency_key = ?
                    """,
                    (replacement_key, now, account_id, request_hash, existing_key),
                )
            db.commit()
            return replacement_key

        # Do not let accounts without checks create durable purchase slots.
        # Existing slots are returned above even at zero balance so a
        # previously paid report can always be replayed safely.
        balance = db.execute(
            """
            SELECT COALESCE(paid_checks, 0) + COALESCE(gift_checks, 0) AS total_checks
            FROM wallets WHERE account_id = ?
            """,
            (account_id,),
        ).fetchone()
        if balance is None or balance["total_checks"] < 1:
            db.rollback()
            raise InsufficientWalletBalanceError(
                "Недостаточно проверок на балансе для подготовки полного отчёта"
            )

        account_slots = db.execute(
            "SELECT COUNT(*) AS count FROM full_report_purchase_slots WHERE account_id = ?",
            (account_id,),
        ).fetchone()["count"]
        total_slots = db.execute(
            "SELECT COUNT(*) AS count FROM full_report_purchase_slots"
        ).fetchone()["count"]
        if account_slots >= MAX_ACCOUNT_PURCHASE_RECORDS or total_slots >= MAX_GLOBAL_PURCHASE_RECORDS:
            db.commit()
            raise RuntimeError("Достигнут лимит хранения ключей покупок; требуется обслуживание")
        key = uuid.uuid4().hex
        db.execute(
            """
            INSERT INTO full_report_purchase_slots
                (account_id, request_hash, idempotency_key, updated_at)
            VALUES (?, ?, ?, ?)
            """,
            (account_id, request_hash, key, now),
        )
        db.commit()
        return key


def acknowledge_report_idempotency_key(
    *,
    account_id: str,
    request_hash: str,
    idempotency_key: str,
) -> bool:
    """Acknowledge terminal requests; keep successful keys for safe replay.

    Failed requests may release their slot because they never debit the wallet.
    Successful requests retain their key so a lost acknowledgement cannot turn
    a retry from another tab into a second purchase.
    """
    initialize_wallet_storage()
    with _connect() as db:
        _ensure_storage(db)
        _ensure_purchase_slot_storage(db)
        db.execute("BEGIN IMMEDIATE")
        request = db.execute(
            """
            SELECT status FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()
        if request is None or request["status"] not in {"completed", "failed"}:
            db.commit()
            return False
        if request["status"] == "completed":
            # Keep successful purchases bound to the same key. If the ack
            # response is lost, another tab/retry must replay this report,
            # never create a fresh billable purchase implicitly.
            db.commit()
            return True
        cursor = db.execute(
            """
            DELETE FROM full_report_purchase_slots
            WHERE account_id = ? AND request_hash = ? AND idempotency_key = ?
            """,
            (account_id, request_hash, idempotency_key),
        )
        db.commit()
        return cursor.rowcount == 1


def claim_report_request(
    *,
    account_id: str,
    idempotency_key: str,
    request_hash: str,
) -> dict[str, Any]:
    """Claim a report request or return its persisted state/result."""
    validate_idempotency_key(idempotency_key)
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный идентификатор аккаунта")

    initialize_wallet_storage()
    now_dt = datetime.now(timezone.utc)
    now = now_dt.isoformat()
    owner_token = uuid.uuid4().hex

    with _connect() as db:
        _ensure_storage(db)
        _ensure_purchase_slot_storage(db)
        db.execute("BEGIN IMMEDIATE")
        _create_reservation_storage(db)
        # Recover holds left behind by a worker that died after reserving a
        # check. An expired lease means a retry is already allowed to take
        # ownership; under this write lock no live owner can still complete
        # the old request. Refund and terminalize atomically, exactly once.
        expired_holds = db.execute(
            """
            SELECT r.account_id, r.idempotency_key
            FROM full_report_requests AS r
            WHERE r.status = 'processing'
              AND r.lease_expires_at IS NOT NULL
              AND r.lease_expires_at <= ?
              AND EXISTS (
                  SELECT 1 FROM wallet_check_reservations AS h
                  WHERE h.account_id = r.account_id
                    AND h.idempotency_key = r.idempotency_key
              )
            """,
            (now,),
        ).fetchall()
        for expired in expired_holds:
            _release_check_reservation_in_transaction(
                db,
                account_id=expired["account_id"],
                idempotency_key=expired["idempotency_key"],
                now=now,
            )
            db.execute(
                """
                UPDATE full_report_requests
                SET status = 'failed', owner_token = NULL, lease_expires_at = NULL,
                    error_status = 503,
                    error_detail = 'Обработка прервалась. Проверка возвращена на баланс; повторите покупку.',
                    updated_at = ?
                WHERE account_id = ? AND idempotency_key = ?
                  AND status = 'processing' AND lease_expires_at <= ?
                """,
                (now, expired["account_id"], expired["idempotency_key"], now),
            )
        # Keep the idempotency tombstone indefinitely, but discard bulky
        # report payloads after 90 days. An expired key must never be treated
        # as a new purchase because that could charge the customer twice.
        payload_cutoff = (now_dt - timedelta(days=90)).isoformat()
        db.execute(
            """
            UPDATE full_report_requests
            SET response_json = NULL, updated_at = ?
            WHERE status = 'completed' AND response_json IS NOT NULL
              AND updated_at < ?
            """,
            (now, payload_cutoff),
        )
        row = db.execute(
            """
            SELECT * FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()

        if row is None:
            account_requests = db.execute(
                "SELECT COUNT(*) AS count FROM full_report_requests WHERE account_id = ?",
                (account_id,),
            ).fetchone()["count"]
            total_requests = db.execute(
                "SELECT COUNT(*) AS count FROM full_report_requests"
            ).fetchone()["count"]
            if account_requests >= MAX_ACCOUNT_PURCHASE_RECORDS or total_requests >= MAX_GLOBAL_PURCHASE_RECORDS:
                db.commit()
                return {"status": "quota_exceeded"}
            db.execute(
                """
                INSERT INTO full_report_requests
                    (account_id, idempotency_key, request_hash, status,
                     owner_token, lease_expires_at, created_at, updated_at)
                VALUES (?, ?, ?, 'processing', ?, ?, ?, ?)
                """,
                (
                    account_id,
                    idempotency_key,
                    request_hash,
                    owner_token,
                    (now_dt + PROCESSING_LEASE).isoformat(),
                    now,
                    now,
                ),
            )
            db.commit()
            return {"status": "claimed", "owner_token": owner_token}

        if row["request_hash"] != request_hash:
            db.commit()
            return {"status": "key_conflict"}

        if row["status"] == "completed":
            db.commit()
            if row["response_json"] is None:
                return {"status": "expired"}
            return {
                "status": "completed",
                "response": json.loads(row["response_json"]),
            }

        if row["status"] == "failed":
            db.commit()
            return {
                "status": "failed",
                "error_status": row["error_status"],
                "error_detail": row["error_detail"],
            }

        lease_expires_at = datetime.fromisoformat(row["lease_expires_at"])
        if lease_expires_at > now_dt:
            db.commit()
            return {"status": "in_progress"}

        db.execute(
            """
            UPDATE full_report_requests
            SET owner_token = ?, lease_expires_at = ?, updated_at = ?
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (
                owner_token,
                (now_dt + PROCESSING_LEASE).isoformat(),
                now,
                account_id,
                idempotency_key,
            ),
        )
        db.commit()
    return {"status": "claimed", "owner_token": owner_token}


def release_report_request(
    *,
    account_id: str,
    idempotency_key: str,
    owner_token: str,
) -> dict[str, Any]:
    """Release an owned claim, or return the state won by a concurrent worker."""
    with _connect() as db:
        _ensure_storage(db)
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            DELETE FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
              AND status = 'processing' AND owner_token = ?
            """,
            (account_id, idempotency_key, owner_token),
        )
        if cursor.rowcount == 1:
            db.commit()
            return {"status": "released"}

        row = db.execute(
            """
            SELECT status, response_json, error_status, error_detail
            FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()
        db.commit()
        if row is None:
            return {"status": "missing"}
        if row["status"] == "completed":
            if row["response_json"] is None:
                return {"status": "expired"}
            return {"status": "completed", "response": json.loads(row["response_json"])}
        if row["status"] == "failed":
            return {
                "status": "failed",
                "error_status": row["error_status"],
                "error_detail": row["error_detail"],
            }
        return {"status": row["status"]}


def complete_report_request(
    *,
    account_id: str,
    idempotency_key: str,
    owner_token: str,
    response: dict[str, Any],
) -> dict[str, Any]:
    """Atomically debit the wallet and persist the successful response."""
    response_json = json.dumps(
        response,
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    initialize_wallet_storage()
    now = datetime.now(timezone.utc).isoformat()

    with _connect() as db:
        _ensure_storage(db)
        _ensure_purchase_slot_storage(db)
        _create_charge_storage(db)
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT status, owner_token, response_json
            FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()
        if row is None:
            db.rollback()
            return {"status": "missing"}
        if row["status"] == "completed":
            db.commit()
            if row["response_json"] is None:
                return {"status": "expired"}
            return {
                "status": "completed",
                "response": json.loads(row["response_json"]),
            }
        if row["status"] != "processing" or row["owner_token"] != owner_token:
            db.commit()
            return {"status": "lease_lost"}

        charge = _settle_check_reservation_in_transaction(
            db,
            account_id=account_id,
            idempotency_key=idempotency_key,
            now=now,
        )
        if charge is None:
            # Backward-compatible path for direct/internal callers that have
            # not created a reservation. The HTTP purchase route always does.
            charge = _consume_check_in_transaction(
                db,
                account_id=account_id,
                idempotency_key=idempotency_key,
                now=now,
            )
        response["wallet"] = charge["balance"]
        response_json = json.dumps(
            response,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
        db.execute(
            """
            UPDATE full_report_requests
            SET status = 'completed', owner_token = NULL, lease_expires_at = NULL,
                response_json = ?, updated_at = ?
            WHERE account_id = ? AND idempotency_key = ? AND owner_token = ?
            """,
            (response_json, now, account_id, idempotency_key, owner_token),
        )
        # Promote a pending refresh only after the provider result is valid and
        # the wallet debit plus completed response have committed together.
        db.execute(
            """
            UPDATE full_report_purchase_slots
            SET idempotency_key = ?, pending_refresh_key = NULL, updated_at = ?
            WHERE account_id = ? AND pending_refresh_key = ?
            """,
            (idempotency_key, now, account_id, idempotency_key),
        )
        db.commit()
    return {"status": "completed", "response": response}


def fail_report_request(
    *,
    account_id: str,
    idempotency_key: str,
    owner_token: str,
    error_status: int,
    error_detail: str,
) -> dict[str, Any]:
    """Persist a terminal failure without changing the wallet."""
    initialize_wallet_storage()
    now = datetime.now(timezone.utc).isoformat()
    with _connect() as db:
        _ensure_storage(db)
        db.execute("BEGIN IMMEDIATE")
        cursor = db.execute(
            """
            UPDATE full_report_requests
            SET status = 'failed', owner_token = NULL, lease_expires_at = NULL,
                error_status = ?, error_detail = ?, updated_at = ?
            WHERE account_id = ? AND idempotency_key = ?
              AND status = 'processing' AND owner_token = ?
            """,
            (
                error_status,
                error_detail,
                now,
                account_id,
                idempotency_key,
                owner_token,
            ),
        )
        if cursor.rowcount == 1:
            _release_check_reservation_in_transaction(
                db,
                account_id=account_id,
                idempotency_key=idempotency_key,
                now=now,
            )
            db.commit()
            return {"status": "failed"}

        # The lease may have moved to another worker. Never report a terminal
        # failure unless this owner actually stored it.
        row = db.execute(
            """
            SELECT status, response_json, error_status, error_detail
            FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()
        db.commit()
    if row is None:
        return {"status": "missing"}
    if row["status"] == "completed":
        return {"status": "completed", "response": json.loads(row["response_json"])}
    if row["status"] == "failed":
        return {
            "status": "failed",
            "error_status": row["error_status"],
            "error_detail": row["error_detail"],
            "persisted_by_other_owner": True,
        }
    return {"status": row["status"]}
