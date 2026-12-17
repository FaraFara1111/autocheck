"""Persistent idempotency state for full-report purchases."""
from __future__ import annotations

import json
import re
import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

try:
    from .wallet import _connect, initialize_wallet_storage
    from .wallet_charges import _consume_check_in_transaction, _create_charge_storage
except ImportError:
    from wallet import _connect, initialize_wallet_storage
    from wallet_charges import _consume_check_in_transaction, _create_charge_storage

IDEMPOTENCY_KEY_PATTERN = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")
PROCESSING_LEASE = timedelta(minutes=15)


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
        db.execute("BEGIN IMMEDIATE")
        row = db.execute(
            """
            SELECT * FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
            """,
            (account_id, idempotency_key),
        ).fetchone()

        if row is None:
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
) -> None:
    """Release a claim when request throttling rejects work before it starts."""
    with _connect() as db:
        db.execute(
            """
            DELETE FROM full_report_requests
            WHERE account_id = ? AND idempotency_key = ?
              AND status = 'processing' AND owner_token = ?
            """,
            (account_id, idempotency_key, owner_token),
        )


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
            return {
                "status": "completed",
                "response": json.loads(row["response_json"]),
            }
        if row["status"] != "processing" or row["owner_token"] != owner_token:
            db.commit()
            return {"status": "lease_lost"}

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
