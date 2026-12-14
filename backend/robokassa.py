"""Robokassa payment primitives.

This module only builds signed payment URLs and verifies ResultURL callbacks.
It deliberately does not create orders, mark them paid, or launch paid providers.
Those operations must be coordinated by the order service after durable storage
and idempotency checks are in place.
"""
from __future__ import annotations

import hashlib
import hmac
import os
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Mapping
from urllib.parse import urlencode


PAYMENT_URL = "https://auth.robokassa.ru/Merchant/Index.aspx"
TEST_PAYMENT_URL = "https://auth.robokassa.ru/Merchant/Index.aspx"
SUPPORTED_HASHES = {"md5", "sha1", "sha256", "sha384", "sha512"}


class RobokassaError(ValueError):
    """Invalid payment configuration or callback."""


@dataclass(frozen=True)
class RobokassaConfig:
    merchant_login: str
    password1: str
    password2: str
    hash_method: str = "md5"
    test_mode: bool = True

    @classmethod
    def from_env(cls) -> "RobokassaConfig":
        login = os.getenv("ROBOKASSA_MERCHANT_LOGIN", "").strip()
        password1 = os.getenv("ROBOKASSA_PASSWORD1", "").strip()
        password2 = os.getenv("ROBOKASSA_PASSWORD2", "").strip()
        method = os.getenv("ROBOKASSA_HASH_METHOD", "md5").strip().lower()
        test_mode = os.getenv("ROBOKASSA_TEST_MODE", "true").strip().lower() in {
            "1", "true", "yes", "on"
        }
        if not login or not password1 or not password2:
            raise RobokassaError("Robokassa is not configured")
        if method not in SUPPORTED_HASHES:
            raise RobokassaError("Unsupported Robokassa hash method")
        return cls(login, password1, password2, method, test_mode)


def _digest(value: str, method: str) -> str:
    algorithm = method.lower()
    if algorithm not in SUPPORTED_HASHES:
        raise RobokassaError("Unsupported Robokassa hash method")
    return hashlib.new(algorithm, value.encode("utf-8")).hexdigest()


def _shp_items(params: Mapping[str, str] | None) -> list[tuple[str, str]]:
    items = []
    for key, value in (params or {}).items():
        if not key.startswith("Shp_"):
            raise RobokassaError("Custom Robokassa parameters must start with Shp_")
        items.append((key, str(value)))
    return sorted(items, key=lambda item: item[0])


def _amount(value: str | int | Decimal) -> str:
    try:
        amount = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise RobokassaError("Invalid payment amount") from error
    if not amount.is_finite() or amount <= 0:
        raise RobokassaError("Payment amount must be positive")
    # Keep a stable two-decimal amount in the payment request and order record.
    return f"{amount:.2f}"


def create_payment_url(
    *,
    config: RobokassaConfig,
    invoice_id: int,
    amount: str | int | Decimal,
    description: str,
    custom_params: Mapping[str, str] | None = None,
    email: str | None = None,
) -> str:
    """Build a payment URL. Caller must persist the matching order first."""
    if not isinstance(invoice_id, int) or isinstance(invoice_id, bool) or invoice_id < 1:
        raise RobokassaError("Invoice ID must be a positive integer")
    if not description or len(description) > 100:
        raise RobokassaError("Description must contain 1 to 100 characters")

    out_sum = _amount(amount)
    shp = _shp_items(custom_params)
    signature_parts = [config.merchant_login, out_sum, str(invoice_id), config.password1]
    signature_parts.extend(f"{key}={value}" for key, value in shp)
    signature = _digest(":".join(signature_parts), config.hash_method)

    params: list[tuple[str, str]] = [
        ("MerchantLogin", config.merchant_login),
        ("OutSum", out_sum),
        ("InvId", str(invoice_id)),
        ("Description", description),
        ("SignatureValue", signature),
        ("Culture", "ru"),
    ]
    if email:
        params.append(("Email", email))
    if config.test_mode:
        params.append(("IsTest", "1"))
    params.extend(shp)
    return f"{TEST_PAYMENT_URL if config.test_mode else PAYMENT_URL}?{urlencode(params)}"


def verify_result_callback(
    *,
    config: RobokassaConfig,
    payload: Mapping[str, str],
    expected_invoice_id: int,
    expected_amount: str | int | Decimal,
) -> dict[str, str | Decimal | int | None]:
    """Verify a classic ResultURL notification and return normalized accounting data.

    The caller must still atomically transition the matching local order from
    pending to paid. Never trust the callback's invoice/amount without comparing
    them with the persisted order.
    """
    try:
        invoice_id = int(str(payload.get("InvId", "")))
    except (TypeError, ValueError) as error:
        raise RobokassaError("Invalid invoice ID in ResultURL") from error
    if invoice_id != expected_invoice_id:
        raise RobokassaError("Invoice ID does not match the order")

    raw_out_sum = str(payload.get("OutSum", "")).strip()
    received_sum = _amount(raw_out_sum)
    expected_sum = _amount(expected_amount)
    if Decimal(received_sum) != Decimal(expected_sum):
        raise RobokassaError("Payment amount does not match the order")

    signature = str(payload.get("SignatureValue", "")).strip().lower()
    if not signature:
        raise RobokassaError("Missing ResultURL signature")

    shp = _shp_items({key: str(value) for key, value in payload.items() if key.startswith("Shp_")})
    # Robokassa signs the exact OutSum representation sent in the callback;
    # do not normalize 180.000000 to 180.00 before signature verification.
    signature_parts = [raw_out_sum, str(invoice_id), config.password2]
    signature_parts.extend(f"{key}={value}" for key, value in shp)
    expected_signature = _digest(":".join(signature_parts), config.hash_method)
    if not hmac.compare_digest(signature, expected_signature.lower()):
        raise RobokassaError("Invalid ResultURL signature")

    fee_value = payload.get("Fee")
    fee: Decimal | None = None
    if fee_value not in (None, ""):
        try:
            fee = Decimal(str(fee_value))
        except InvalidOperation as error:
            raise RobokassaError("Invalid Robokassa Fee value") from error
        if not fee.is_finite() or fee < 0:
            raise RobokassaError("Invalid Robokassa Fee value")

    return {
        "invoice_id": invoice_id,
        "amount": Decimal(received_sum),
        "fee": fee,
        "payment_method": str(payload.get("PaymentMethod") or "") or None,
        "currency": str(payload.get("IncCurrLabel") or "") or None,
    }
