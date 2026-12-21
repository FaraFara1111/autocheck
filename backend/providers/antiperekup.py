"""Antiperekup B2B adapter for full PDF vehicle reports.

The API key is read only from ANTIPEREKUP_API_KEY and must remain server-side.
"""
from __future__ import annotations

import json
import logging
import os
import re
import time
import uuid
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .base import ProviderError, ProviderNotConfigured, VehicleReportProvider

logger = logging.getLogger(__name__)

API_BASE = "https://antiperekup-app.ru/api/b2b"
API_HOST = "antiperekup-app.ru"
VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
PLATE_TRANSLATION = str.maketrans({
    "A": "А", "B": "В", "E": "Е", "K": "К", "M": "М",
    "H": "Н", "O": "О", "P": "Р", "C": "С", "T": "Т",
    "Y": "У", "X": "Х",
})


class AntiperekupProvider(VehicleReportProvider):
    name = "antiperekup"

    def __init__(self) -> None:
        self.api_key = os.getenv("ANTIPEREKUP_API_KEY", "").strip()
        self.timeout = max(5, int(os.getenv("ANTIPEREKUP_HTTP_TIMEOUT_SECONDS", "60")))
        self.report_timeout = max(120, int(os.getenv("ANTIPEREKUP_REPORT_TIMEOUT_SECONDS", "600")))
        self.poll_interval = max(5, int(os.getenv("ANTIPEREKUP_REPORT_POLL_SECONDS", "15")))

    def status(self) -> dict[str, Any]:
        configured = bool(self.api_key)
        return {
            "provider": self.name,
            "configured": configured,
            "ready": configured,
            "message": (
                "Ключ Антиперекупа задан; полный PDF-отчёт доступен"
                if configured
                else "Не задан серверный параметр ANTIPEREKUP_API_KEY"
            ),
        }

    def _request(self, method: str, path: str, payload: dict[str, Any] | None = None) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderNotConfigured(
                "Антиперекуп не настроен: на сервере отсутствует ANTIPEREKUP_API_KEY"
            )
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8") if payload is not None else None
        request = Request(
            f"{API_BASE}{path}",
            data=body,
            headers={
                "X-Api-Key": self.api_key,
                "Accept": "application/json",
                **({"Content-Type": "application/json"} if body is not None else {}),
            },
            method=method,
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as error:
            try:
                error_payload = json.loads(error.read().decode("utf-8"))
                detail = error_payload.get("error", {}).get("message") or error_payload.get("error", {}).get("code")
            except Exception:
                detail = None
            raise ProviderError(f"Антиперекуп вернул HTTP {error.code}" + (f": {detail}" if detail else "")) from error
        except (URLError, TimeoutError, OSError) as error:
            raise ProviderError("Не удалось связаться с API Антиперекуп") from error

        try:
            envelope = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ProviderError("Антиперекуп вернул некорректный JSON") from error
        if not isinstance(envelope, dict) or envelope.get("ok") is not True:
            error = envelope.get("error", {}) if isinstance(envelope, dict) else {}
            code = error.get("code") if isinstance(error, dict) else None
            message = error.get("message") if isinstance(error, dict) else None
            raise ProviderError(
                f"Антиперекуп: {message or code or 'неожиданный формат ответа'}"
            )
        data = envelope.get("data")
        if not isinstance(data, dict):
            raise ProviderError("Антиперекуп вернул пустой ответ")
        return data

    @staticmethod
    def _normalize_plate(value: str | None) -> str:
        return (value or "").replace(" ", "").replace("-", "").upper().translate(PLATE_TRANSLATION)

    def _create_request(self, method: str, **query: str) -> dict[str, Any]:
        # Reuse the same idempotency key if a network timeout requires a retry.
        client_request_id = f"autocheck-{uuid.uuid4().hex}"
        payload = {"method": method, **query, "client_request_id": client_request_id}
        try:
            return self._request("POST", "/v1/requests", payload)
        except ProviderError as error:
            # Do not blindly retry provider business errors (e.g. insufficient funds).
            if "Не удалось связаться" not in str(error):
                raise
            return self._request("POST", "/v1/requests", payload)

    def _wait_for_result(self, created: dict[str, Any], *, report: bool) -> dict[str, Any]:
        request_id = created.get("id")
        if not isinstance(request_id, str) or not request_id:
            raise ProviderError("Антиперекуп не вернул идентификатор запроса")
        if created.get("status") == "done":
            return created

        deadline = time.monotonic() + (self.report_timeout if report else 90)
        interval = self.poll_interval if report else 4
        latest = created
        consecutive_poll_errors = 0
        while time.monotonic() < deadline:
            time.sleep(interval)
            try:
                latest = self._request("GET", f"/v1/requests/{request_id}")
            except ProviderError as error:
                # The POST may already have created and billed the provider request.
                # A temporary network failure while polling must not immediately turn
                # a valid request into a failed AutoCheck response. GET is safe to retry.
                if "Не удалось связаться с API Антиперекуп" not in str(error):
                    raise
                consecutive_poll_errors += 1
                logger.warning(
                    "antiperekup_poll_transport_error request_id=%s consecutive_failures=%s",
                    request_id,
                    consecutive_poll_errors,
                )
                if consecutive_poll_errors >= 5:
                    raise ProviderError(
                        "Запрос принят Антиперекупом, но временно не удаётся получить его статус. "
                        "Попробуйте открыть отчёт позже или обратитесь в поддержку."
                    ) from error
                continue

            consecutive_poll_errors = 0
            state = latest.get("status")
            if state == "done":
                return latest
            if state == "error":
                error = latest.get("error") or {}
                message = error.get("message") if isinstance(error, dict) else None
                code = error.get("code") if isinstance(error, dict) else None
                raise ProviderError(f"Антиперекуп не сформировал отчёт: {message or code or 'ошибка источника'}")
            if state not in {"queued", "processing"}:
                raise ProviderError(f"Антиперекуп вернул неизвестный статус запроса: {state}")
        raise ProviderError(
            "Антиперекуп формирует отчёт дольше ожидаемого. Деньги за незавершённый PDF должны быть возвращены поставщиком."
        )

    def _resolve_plate(self, plate: str) -> tuple[str | None, str | None, float]:
        created = self._create_request("vin_by_plate", plate=plate)
        completed = self._wait_for_result(created, report=False)
        result = completed.get("result")
        if not isinstance(result, dict) or result.get("found") is not True:
            raise ProviderError("Антиперекуп не смог определить VIN или номер кузова по госномеру")
        lookup_price = completed.get("price", created.get("price", 0))
        try:
            lookup_price = float(lookup_price or 0)
        except (TypeError, ValueError):
            lookup_price = 0.0
        vin = result.get("vin")
        body_number = result.get("body_number") or result.get("chassis_number")
        if isinstance(vin, str) and VIN_PATTERN.fullmatch(vin.upper()):
            return vin.upper(), None, lookup_price
        if isinstance(body_number, str) and body_number.strip():
            return None, body_number.strip(), lookup_price
        raise ProviderError("По госномеру не найден VIN или номер кузова")

    def get_report(self, *, vin: str | None = None, plate: str | None = None) -> dict[str, Any]:
        normalized_vin = (vin or "").strip().upper()
        normalized_plate = self._normalize_plate(plate)
        body_number: str | None = None
        vin_lookup_price = 0.0

        if normalized_vin and not VIN_PATTERN.fullmatch(normalized_vin):
            raise ValueError("Некорректный VIN")
        if not normalized_vin:
            if not normalized_plate:
                raise ValueError("Укажите VIN или российский госномер")
            normalized_vin, body_number, vin_lookup_price = self._resolve_plate(normalized_plate)

        query: dict[str, str] = {"vin": normalized_vin} if normalized_vin else {"body_number": body_number or ""}
        created = self._create_request("report", **query)
        completed = self._wait_for_result(created, report=True)
        result = completed.get("result")
        if not isinstance(result, dict):
            raise ProviderError("Антиперекуп завершил запрос без данных полного отчёта")

        pdf_url = result.get("pdf_url")
        if not isinstance(pdf_url, str) or not pdf_url.startswith("https://"):
            raise ProviderError("Антиперекуп не вернул ссылку на PDF отчёт")
        # Only allow the official provider host; do not return arbitrary upstream URLs to clients.
        from urllib.parse import urlparse
        parsed = urlparse(pdf_url)
        if parsed.hostname != API_HOST:
            raise ProviderError("Антиперекуп вернул недопустимый адрес PDF")

        make_model = result.get("make_model")
        make = model = None
        if isinstance(make_model, str) and make_model.strip():
            parts = make_model.strip().split(maxsplit=1)
            make = parts[0]
            model = parts[1] if len(parts) > 1 else None

        return {
            "provider": self.name,
            "vin": result.get("vin") or normalized_vin,
            "plate": normalized_plate or None,
            "price": float(completed.get("price", created.get("price", 0)) or 0) + vin_lookup_price,
            "request_id": completed.get("id") or created.get("id"),
            "pdf_url": pdf_url,
            "pdf_url_expires_at": result.get("pdf_url_expires_at"),
            "pdf_available_until": result.get("pdf_available_until"),
            "vehicle": {
                "make": make,
                "model": model,
                "year": result.get("year"),
                "color": result.get("color"),
                "vin": result.get("vin") or normalized_vin,
                "body_number": result.get("body_number") or body_number,
                "plate": normalized_plate or None,
            },
        }
