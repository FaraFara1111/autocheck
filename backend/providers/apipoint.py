"""ApiPoint adapter scaffold.

The exact endpoint, authentication header, request payload and response schema
must be taken from ApiPoint's official partner documentation. They are
intentionally not guessed here. This prevents accidental calls to a made-up
endpoint and protects the project from silently misreading report fields.
"""
from __future__ import annotations

import os
from typing import Any

from .base import ProviderNotConfigured, VehicleReportProvider


class ApiPointProvider(VehicleReportProvider):
    name = "apipoint"

    def __init__(self) -> None:
        self.api_key = os.getenv("APIPOINT_API_KEY", "").strip()
        self.report_url = os.getenv("APIPOINT_REPORT_URL", "").strip()

    def status(self) -> dict[str, Any]:
        # A key alone is not enough: the endpoint and API contract must also
        # be confirmed from the supplier's current documentation.
        configured = bool(self.api_key and self.report_url)
        return {
            "provider": self.name,
            "configured": configured,
            "ready": False,
            "message": (
                "Ожидается подтверждение API-контракта ApiPoint"
                if configured
                else "Ожидаются API-ключ и адрес метода полного отчёта"
            ),
        }

    def get_report(
        self,
        *,
        vin: str | None = None,
        plate: str | None = None,
    ) -> dict[str, Any]:
        if not self.api_key or not self.report_url:
            raise ProviderNotConfigured(
                "ApiPoint ещё не настроен: отсутствуют серверные параметры"
            )

        # Do not implement an HTTP request until the supplier confirms:
        # URL, HTTP method, auth format, input fields, response schema,
        # timeout/retry rules, billing semantics and error codes.
        raise ProviderNotConfigured(
            "ApiPoint credentials are present, but its API contract has not "
            "yet been verified and implemented"
        )
