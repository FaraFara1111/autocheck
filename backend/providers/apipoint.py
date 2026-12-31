"""ApiPoint adapter using the documented fullapi JSON aggregate.

The API token is read only from APIPOINT_API_KEY. Never commit credentials.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.parse import urlparse
from urllib.request import Request, urlopen

from .base import ProviderNotConfigured, ProviderError, VehicleReportProvider

API_URL = "https://apipoint.ru/api/call"
VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
PLATE_PATTERN = re.compile(r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$")
PLATE_TRANSLATION = str.maketrans({
    "A": "А", "B": "В", "E": "Е", "K": "К", "M": "М",
    "H": "Н", "O": "О", "P": "Р", "C": "С", "T": "Т",
    "Y": "У", "X": "Х",
})


class ApiPointProvider(VehicleReportProvider):
    name = "apipoint"

    def __init__(self) -> None:
        self.api_key = os.getenv("APIPOINT_API_KEY", "").strip()
        self.timeout = max(5, int(os.getenv("APIPOINT_TIMEOUT_SECONDS", "30")))

    def status(self) -> dict[str, Any]:
        configured = bool(self.api_key)
        return {
            "provider": self.name,
            "configured": configured,
            "ready": configured,
            "message": (
                "Ключ ApiPoint задан; запросы можно выполнять"
                if configured
                else "Не задан серверный параметр APIPOINT_API_KEY"
            ),
        }

    def _call(self, payload: dict[str, Any]) -> dict[str, Any]:
        if not self.api_key:
            raise ProviderNotConfigured("ApiPoint не настроен: на сервере отсутствует APIPOINT_API_KEY")
        request = Request(
            API_URL,
            data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
            headers={
                "Authorization": f"Bearer {self.api_key}",
                "Content-Type": "application/json",
                "Accept": "application/json",
            },
            method="POST",
        )
        try:
            with urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except HTTPError as error:
            raise ProviderError(f"ApiPoint вернул HTTP {error.code}") from error
        except (URLError, TimeoutError) as error:
            raise ProviderError("Не удалось связаться с ApiPoint") from error
        try:
            data = json.loads(raw)
        except json.JSONDecodeError as error:
            raise ProviderError("ApiPoint вернул некорректный JSON") from error
        if not isinstance(data, dict):
            raise ProviderError("ApiPoint вернул неожиданный формат ответа")
        if data.get("status") not in (None, 200, "200"):
            raise ProviderError(
                f"ApiPoint отклонил запрос: {data.get('message') or data.get('error') or data.get('status')}"
            )
        return data

    @staticmethod
    def _normalize_plate(value: str | None) -> str:
        """Normalize Russian plates typed with either Cyrillic or Latin keys."""
        return (value or "").replace(" ", "").replace("-", "").upper().translate(PLATE_TRANSLATION)

    @staticmethod
    def _source_result(data: dict[str, Any], source: str) -> dict[str, Any]:
        result = data.get("result")
        if not isinstance(result, dict) or not isinstance(result.get(source), dict):
            raise ProviderError(f"ApiPoint не вернул блок {source}")
        source_result = result[source]
        error_flag = source_result.get("error")
        if error_flag is True or error_flag == 1 or (isinstance(error_flag, str) and error_flag.strip().casefold() in {"true", "1", "yes"}):
            raise ProviderError(source_result.get("message") or f"ApiPoint вернул ошибку источника {source}")
        return source_result

    def get_precheck(self, *, vin: str | None = None, plate: str | None = None) -> dict[str, Any]:
        """Run ApiPoint's paid 2.10 RUB preliminary check by VIN or plate."""
        normalized_vin = (vin or "").strip().upper()
        normalized_plate = self._normalize_plate(plate)
        if normalized_vin and not VIN_PATTERN.fullmatch(normalized_vin):
            raise ValueError("Некорректный VIN")
        if not normalized_vin and not PLATE_PATTERN.fullmatch(normalized_plate):
            raise ValueError("Укажите корректный VIN или российский госномер")

        payload: dict[str, Any] = {"sources": "reportnewcheck"}
        if normalized_vin:
            payload["vin"] = normalized_vin
        if normalized_plate:
            payload["gosnumber"] = normalized_plate
        response = self._call(payload)
        source = self._source_result(response, "reportnewcheck")
        result = source.get("result")
        if not isinstance(result, (dict, list)):
            raise ProviderError("ApiPoint не вернул данные предварительной проверки")
        resolved_vin = result.get("vin") if isinstance(result, dict) else normalized_vin
        return {
            "provider": self.name,
            "vin": resolved_vin or normalized_vin or None,
            "plate": normalized_plate or None,
            "price": response.get("price"),
            "data": result,
        }

    def _resolve_vin(self, plate: str) -> str:
        data = self._call({"sources": "number2vin", "gosnomer": plate})
        source = self._source_result(data, "number2vin")
        result = source.get("result")
        resolved = result.get("vin") if isinstance(result, dict) else None
        if not isinstance(resolved, str) or not VIN_PATTERN.fullmatch(resolved):
            raise ProviderError("ApiPoint не смог определить VIN по госномеру")
        return resolved

    def _optional_source(self, source: str, vin: str) -> tuple[dict[str, Any] | None, float]:
        """Fetch an optional enrichment source without failing the core full report."""
        try:
            response = self._call({"sources": source, "vin": vin})
            source_result = self._source_result(response, source)
            return source_result, float(response.get("price") or 0)
        except (ProviderError, ValueError, TypeError):
            # Optional mileage/listing enrichment must not make a paid full report fail.
            return None, 0.0

    def _optional_fines(self, plate: str | None) -> tuple[dict[str, Any] | None, float]:
        """Try the plate -> STS -> Gosuslugi fines flow; never fail the report."""
        normalized_plate = self._normalize_plate(plate)
        if not normalized_plate or not PLATE_PATTERN.fullmatch(normalized_plate):
            return None, 0.0
        try:
            sts_response = self._call({
                "sources": "number2sts",
                "number": normalized_plate,
                "mode": "single",
            })
            sts_source = self._source_result(sts_response, "number2sts")
            sts_result = sts_source.get("result")
            sts_value = sts_result.get("sts") if isinstance(sts_result, dict) else None
            # ApiPoint examples may append an internal code in parentheses.
            sts_digits = re.sub(r"\([^)]*\)$", "", str(sts_value or "")).strip()
            if not re.fullmatch(r"\d{2}[А-ЯЁ]{2}\d{6}", sts_digits, re.IGNORECASE):
                return None, 0.0

            fines_response = self._call({
                "sources": "gosuslugifineinfo",
                "sts": sts_digits,
            })
            fines_source = self._source_result(fines_response, "gosuslugifineinfo")
            return fines_source, float(sts_response.get("price") or 0) + float(fines_response.get("price") or 0)
        except (ProviderError, ValueError, TypeError):
            # Fine lookup is optional; a provider-side mismatch must not break the report.
            return None, 0.0

    def get_reportjson(
        self,
        *,
        vin: str | None = None,
        plate: str | None = None,
    ) -> dict[str, Any]:
        """Run one paid reportjson task by VIN or Russian plate.

        When only a plate is supplied, resolve its VIN first. The paid reportjson
        create request is not sent unless VIN resolution succeeds. Never retry
        create automatically: if its response is lost, reconcile the ApiPoint
        account manually before attempting another paid request.
        """
        normalized_vin = (vin or "").strip().upper()
        normalized_plate = self._normalize_plate(plate)
        if normalized_vin and not VIN_PATTERN.fullmatch(normalized_vin):
            raise ValueError("Некорректный VIN")
        if not normalized_vin and not PLATE_PATTERN.fullmatch(normalized_plate):
            raise ValueError("Укажите корректный VIN или российский госномер")

        # This lookup happens before reportjson create. If it fails, no paid
        # reportjson task is started and the caller can safely return an error.
        report_vin = normalized_vin or self._resolve_vin(normalized_plate)

        created = self._call({
            "sources": "reportjson",
            "vin": normalized_vin,
            "mode": "create",
        })
        create_source = self._source_result(created, "reportjson")
        task = create_source.get("Task")
        task_id = task.get("ID") if isinstance(task, dict) else None
        if not isinstance(task_id, (int, str)) or not str(task_id).isdigit():
            raise ProviderError("ApiPoint не вернул ID задачи reportjson")

        deadline = time.monotonic() + 300
        last_status: Any = None
        while time.monotonic() < deadline:
            checked = self._call({
                "sources": "reportjson",
                "mode": "check",
                "id": int(task_id),
            })
            check_source = self._source_result(checked, "reportjson")
            checked_task = check_source.get("Task")
            if not isinstance(checked_task, dict):
                raise ProviderError("ApiPoint вернул некорректный статус задачи reportjson")
            last_status = checked_task.get("Status")
            if last_status in (1, "1"):
                result_response = self._call({
                    "sources": "reportjson",
                    "mode": "result",
                    "id": int(task_id),
                })
                result_source = self._source_result(result_response, "reportjson")
                result_data = result_source.get("result")
                if result_data is None:
                    # Some API responses return the report fields beside Task.
                    result_data = result_source
                if not isinstance(result_data, (dict, list)):
                    raise ProviderError("ApiPoint не вернул JSON-данные готового reportjson")
                return {
                    "provider": self.name,
                    "vin": report_vin,
                    "plate": normalized_plate or None,
                    "task_id": int(task_id),
                    "price": created.get("price"),
                    "report": result_data,
                    "task": checked_task,
                }
            if last_status in (2, "2", -1, "-1"):
                raise ProviderError("ApiPoint сообщил об ошибке генерации reportjson")
            time.sleep(10)

        raise ProviderError(
            f"ApiPoint не завершил reportjson за 5 минут (последний статус: {last_status})"
        )

    def get_report(self, *, vin: str | None = None, plate: str | None = None) -> dict[str, Any]:
        """Fetch ApiPoint's documented fullapi aggregate JSON report (25 RUB)."""
        normalized_vin = (vin or "").strip().upper()
        normalized_plate = self._normalize_plate(plate)
        if normalized_vin and not VIN_PATTERN.fullmatch(normalized_vin):
            raise ValueError("Некорректный VIN")
        if not normalized_vin and not PLATE_PATTERN.fullmatch(normalized_plate):
            raise ValueError("Укажите корректный VIN или российский госномер")

        report_vin = normalized_vin or self._resolve_vin(normalized_plate)
        response = self._call({"sources": "fullapi", "vin": report_vin})
        source = self._source_result(response, "fullapi")
        result = source.get("result")

        # ApiPoint's fullapi call may return an asynchronous task envelope.
        # Once the task is ready, its "url" points to the completed JSON payload.
        result_url = result.get("url") if isinstance(result, dict) else None
        if isinstance(result_url, str) and result_url.strip():
            parsed_url = urlparse(result_url.strip())
            if (
                parsed_url.scheme != "https"
                or parsed_url.hostname != "apipoint.ru"
                or parsed_url.path != "/trk/dt/api.ashx"
                or parsed_url.username
                or parsed_url.password
            ):
                raise ProviderError("ApiPoint вернул недопустимую ссылку на результат fullapi")
            result_request = Request(
                result_url.strip(),
                headers={"Accept": "application/json"},
                method="GET",
            )
            try:
                with urlopen(result_request, timeout=self.timeout) as result_response:
                    result_raw = result_response.read().decode("utf-8")
            except HTTPError as error:
                raise ProviderError(f"ApiPoint не смог отдать готовый fullapi отчёт (HTTP {error.code})") from error
            except (URLError, TimeoutError, OSError) as error:
                raise ProviderError("Не удалось получить готовый fullapi отчёт ApiPoint") from error
            try:
                completed = json.loads(result_raw)
            except json.JSONDecodeError as error:
                raise ProviderError("ApiPoint вернул некорректный JSON готового fullapi отчёта") from error
            if not isinstance(completed, dict):
                raise ProviderError("ApiPoint вернул неожиданный формат готового fullapi отчёта")
            completed_result = completed.get("result")
            if isinstance(completed_result, dict) and isinstance(completed_result.get("vininfo"), dict):
                source = {"error": False, "result": completed_result}
                result = completed_result

        if not isinstance(result, dict) or not isinstance(result.get("vininfo"), dict):
            raise ProviderError("ApiPoint не вернул содержательные данные fullapi")
        if result.get("status") in (0, 1, 2, "0", "1", "2"):
            raise ProviderError("ApiPoint ещё не завершил формирование fullapi отчёта")
        # Enrich the aggregate with dedicated mileage history and historical listings.
        # These are separately billed ApiPoint sources (probeg2: 2.10 RUB,
        # offerbyvin: 1.80 RUB). Failures are isolated from the core full report.
        mileage_source, mileage_price = self._optional_source("probeg2", report_vin)
        offers_source, offers_price = self._optional_source("offerbyvin", report_vin)
        fines_source, fines_price = self._optional_fines(normalized_plate)
        vininfo = result.get("vininfo") if isinstance(result, dict) else None
        if isinstance(vininfo, dict):
            if mileage_source is not None:
                vininfo["probeg2"] = mileage_source
            if offers_source is not None:
                vininfo["offerbyvin"] = offers_source
            if fines_source is not None:
                vininfo["fines"] = fines_source

        try:
            total_price = float(response.get("price") or 0) + mileage_price + offers_price + fines_price
            price_value: str | float = f"{total_price:.2f}"
        except (TypeError, ValueError):
            price_value = response.get("price")

        return {
            "provider": self.name,
            "vin": report_vin,
            "plate": normalized_plate or None,
            "price": price_value,
            "report": {"fullapi": source},
        }
