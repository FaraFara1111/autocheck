"""MONETA.Assistant / PayAnyWay protocol primitives.

This module deliberately contains no order persistence or wallet crediting.
Callers must create a durable pending order before building a payment URL, and
must atomically credit the wallet only after a verified Pay URL notification.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

ASSISTANT_URL = "https://www.payanyway.ru/assistant.htm"


class PayAnyWayError(ValueError):
    """Invalid PayAnyWay configuration, request, or notification."""


@dataclass(frozen=True)
class PayAnyWayConfig:
    merchant_id: str
    integrity_code: str
    test_mode: str = "1"

    @classmethod
    def from_env(cls) -> "PayAnyWayConfig":
        merchant_id = os.getenv("PAYANYWAY_MNT_ID", "").strip()
        integrity_code = os.getenv("PAYANYWAY_INTEGRITY_CODE", "").strip()
        test_mode = os.getenv("PAYANYWAY_TEST_MODE", "1").strip()
        if not merchant_id or not integrity_code:
            raise PayAnyWayError("PayAnyWay is not configured")
        if test_mode not in {"0", "1"}:
            raise PayAnyWayError("PAYANYWAY_TEST_MODE must be 0 or 1")
        if len(merchant_id) > 20 or len(integrity_code) > 512:
            raise PayAnyWayError("Invalid PayAnyWay configuration")
        return cls(merchant_id, integrity_code, test_mode)


def _amount(value: str | int | Decimal) -> str:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise PayAnyWayError("Invalid payment amount") from error
    if not amount.is_finite() or amount <= 0:
        raise PayAnyWayError("Payment amount must be positive")
    return f"{amount:.2f}"


def _md5(parts: list[str]) -> str:
    return hashlib.md5("".join(parts).encode("utf-8")).hexdigest()


def create_payment_url(
    *,
    config: PayAnyWayConfig,
    transaction_id: str,
    amount: str | int | Decimal,
    subscriber_id: str | None = None,
    description: str = "Полный отчёт AutoCheck",
    success_url: str | None = None,
    fail_url: str | None = None,
) -> str:
    """Create a payment URL for an already-persisted pending order."""
    transaction_id = str(transaction_id).strip()
    subscriber = str(subscriber_id).strip() if subscriber_id is not None else ""
    if not transaction_id or len(transaction_id) > 255:
        raise PayAnyWayError("Invalid transaction ID")
    if subscriber_id is not None and (not subscriber or len(subscriber) > 255):
        raise PayAnyWayError("Invalid subscriber ID")
    if not description or len(description) > 500:
        raise PayAnyWayError("Invalid payment description")

    formatted_amount = _amount(amount)
    signature_parts = [
        config.merchant_id,
        transaction_id,
        formatted_amount,
        "RUB",
    ]
    if subscriber:
        signature_parts.append(subscriber)
    signature_parts.extend([config.test_mode, config.integrity_code])
    signature = _md5(signature_parts)

    params = [
        ("MNT_ID", config.merchant_id),
        ("MNT_AMOUNT", formatted_amount),
        ("MNT_TRANSACTION_ID", transaction_id),
        ("MNT_CURRENCY_CODE", "RUB"),
        ("MNT_TEST_MODE", config.test_mode),
        ("MNT_DESCRIPTION", description),
        ("MNT_SIGNATURE", signature),
    ]
    if subscriber:
        params.append(("MNT_SUBSCRIBER_ID", subscriber))
    if success_url:
        params.append(("MNT_SUCCESS_URL", success_url))
    if fail_url:
        params.append(("MNT_FAIL_URL", fail_url))
    return f"{ASSISTANT_URL}?{urlencode(params)}"


def _notification_signature(
    payload: dict[str, str],
    config: PayAnyWayConfig,
    *,
    check: bool,
) -> str:
    fields = []
    if check:
        fields.append(payload.get("MNT_COMMAND", ""))
    fields.extend([
        payload.get("MNT_ID", ""),
        payload.get("MNT_TRANSACTION_ID", ""),
        payload.get("MNT_OPERATION_ID", ""),
        payload.get("MNT_AMOUNT", ""),
        payload.get("MNT_CURRENCY_CODE", ""),
    ])
    subscriber = payload.get("MNT_SUBSCRIBER_ID")
    if subscriber:
        fields.append(subscriber)
    fields.extend([
        payload.get("MNT_TEST_MODE", ""),
        config.integrity_code,
    ])
    return _md5(fields)


def verify_check_request(payload: dict[str, str], config: PayAnyWayConfig) -> bool:
    """Verify Check URL signature; the caller must additionally load its order."""
    if (
        payload.get("MNT_COMMAND") != "CHECK"
        or payload.get("MNT_ID") != config.merchant_id
        or payload.get("MNT_CURRENCY_CODE") != "RUB"
        or payload.get("MNT_TEST_MODE") != config.test_mode
    ):
        return False
    signature = str(payload.get("MNT_SIGNATURE", "")).lower()
    return bool(signature) and hmac.compare_digest(
        signature, _notification_signature(payload, config, check=True)
    )


def verify_pay_notification(
    *,
    payload: dict[str, str],
    config: PayAnyWayConfig,
    expected_transaction_id: str,
    expected_amount: str | int | Decimal,
) -> dict[str, str]:
    """Verify Pay URL callback against the pending order's ID and exact amount.

    The caller must atomically mark the order paid and credit the wallet.
    """
    if payload.get("MNT_ID") != config.merchant_id:
        raise PayAnyWayError("PayAnyWay merchant ID mismatch")
    if payload.get("MNT_TRANSACTION_ID") != str(expected_transaction_id):
        raise PayAnyWayError("PayAnyWay transaction ID mismatch")
    if payload.get("MNT_CURRENCY_CODE") != "RUB":
        raise PayAnyWayError("Unexpected payment currency")
    if payload.get("MNT_TEST_MODE") != config.test_mode:
        raise PayAnyWayError("Payment test mode does not match configuration")
    received_amount = _amount(payload.get("MNT_AMOUNT", ""))
    if Decimal(received_amount) != Decimal(_amount(expected_amount)):
        raise PayAnyWayError("Payment amount does not match the order")
    signature = str(payload.get("MNT_SIGNATURE", "")).lower()
    if not signature or not hmac.compare_digest(
        signature, _notification_signature(payload, config, check=False)
    ):
        raise PayAnyWayError("Invalid PayAnyWay notification signature")
    operation_id = str(payload.get("MNT_OPERATION_ID", "")).strip()
    if not operation_id:
        raise PayAnyWayError("Missing PayAnyWay operation ID")
    return {
        "transaction_id": str(expected_transaction_id),
        "operation_id": operation_id,
        "amount": received_amount,
        "currency": "RUB",
        "test_mode": config.test_mode,
    }


def response_signature(
    *,
    result_code: str,
    merchant_id: str,
    transaction_id: str,
    config: PayAnyWayConfig,
) -> str:
    """Signature used in XML acknowledgements for Check and Pay URL."""
    return _md5([
        str(result_code),
        str(merchant_id),
        str(transaction_id),
        config.integrity_code,
    ])
