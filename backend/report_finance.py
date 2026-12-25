"""Idempotent financial allocation for successful AutoCheck full-report payments.

This module records the agreed 180 RUB gross payment split:
50 RUB provider cost allocation (AntiPerekup) and 130 RUB AutoCheck gross
remainder before payment-processing fees. It does not initiate a bank transfer
or settle the supplier invoice; it is internal accounting only.
"""
from __future__ import annotations

from datetime import datetime, timezone

try:
    from .wallet import _connect
except ImportError:
    from wallet import _connect


FULL_REPORT_PRICE_RUB = 180
ANTIPEREKUP_ALLOCATION_RUB = 50


def initialize_report_finance_storage() -> None:
    """Create the payment allocation ledger on the configured database."""
    with _connect() as db:
        db.execute(
            """
            CREATE TABLE IF NOT EXISTS report_payment_allocations (
                payment_id TEXT PRIMARY KEY,
                account_id TEXT NOT NULL,
                gross_rub INTEGER NOT NULL CHECK (gross_rub > 0),
                antiperekup_rub INTEGER NOT NULL CHECK (antiperekup_rub >= 0),
                autocheck_gross_rub INTEGER NOT NULL CHECK (autocheck_gross_rub >= 0),
                currency TEXT NOT NULL DEFAULT 'RUB',
                created_at TEXT NOT NULL
            )
            """
        )


def record_full_report_payment(*, payment_id: str, account_id: str,
                               gross_rub: int = FULL_REPORT_PRICE_RUB) -> dict:
    """Record a confirmed payment once; return whether a new row was inserted.

    Call only after verifying the provider notification and matching its amount
    and order ID to a locally created pending order.
    """
    payment_id = str(payment_id).strip()
    account_id = str(account_id).strip()
    if not payment_id or len(payment_id) > 200:
        raise ValueError("Некорректный идентификатор платежа")
    if not account_id or len(account_id) > 128:
        raise ValueError("Некорректный идентификатор аккаунта")
    if gross_rub != FULL_REPORT_PRICE_RUB:
        raise ValueError("Неверная сумма оплаты полного отчёта")

    provider_rub = ANTIPEREKUP_ALLOCATION_RUB
    autocheck_rub = gross_rub - provider_rub
    if autocheck_rub < 0:
        raise ValueError("Распределение платежа превышает сумму оплаты")

    initialize_report_finance_storage()
    with _connect() as db:
        result = db.execute(
            """
            INSERT INTO report_payment_allocations
                (payment_id, account_id, gross_rub, antiperekup_rub,
                 autocheck_gross_rub, currency, created_at)
            VALUES (?, ?, ?, ?, ?, 'RUB', ?)
            ON CONFLICT(payment_id) DO NOTHING
            """,
            (payment_id, account_id, gross_rub, provider_rub, autocheck_rub,
             datetime.now(timezone.utc).isoformat()),
        )
        inserted = result.rowcount == 1
        row = db.execute(
            """
            SELECT payment_id, account_id, gross_rub, antiperekup_rub,
                   autocheck_gross_rub, currency, created_at
            FROM report_payment_allocations WHERE payment_id = ?
            """,
            (payment_id,),
        ).fetchone()
        if row is None:
            raise RuntimeError("Не удалось сохранить распределение платежа")
        allocation = dict(row)

    if allocation["account_id"] != account_id or allocation["gross_rub"] != gross_rub:
        raise ValueError("Идентификатор платежа уже связан с другими данными")
    return {"inserted": inserted, "allocation": allocation}


def get_report_finance_totals() -> dict:
    """Return gross allocations; these are not net profit or actual transfers."""
    initialize_report_finance_storage()
    with _connect() as db:
        row = db.execute(
            """
            SELECT COUNT(*) AS payments,
                   COALESCE(SUM(gross_rub), 0) AS gross_rub,
                   COALESCE(SUM(antiperekup_rub), 0) AS antiperekup_rub,
                   COALESCE(SUM(autocheck_gross_rub), 0) AS autocheck_gross_rub
            FROM report_payment_allocations
            """
        ).fetchone()
    return dict(row)
