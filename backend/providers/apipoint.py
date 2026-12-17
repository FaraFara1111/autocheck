"""ApiPoint adapter using the documented reportjson workflow.

The API token is read only from APIPOINT_API_KEY. Never commit credentials.
"""
from __future__ import annotations

import json
import os
import re
import time
from typing import Any
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from .base import ProviderNotConfigured, ProviderError, VehicleReportProvider

API_URL = "https://apipoint.ru/api/call"
VIN_PATTERN = re.compile(r"^[A-HJ-NPR-Z0-9]{17}$")
PLATE_PATTERN = re.compile(r"^[АВЕКМНОРСТУХ]\d{3}[АВЕКМНОРСТУХ]{2}\d{2,3}$")


def _bounded_env_int(name: str, *, default: int, minimum: int, maximum: int) -> int:
    """Read a bounded integer setting without letting bad env values break startup."""
    try:
        configured = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(maximum, configured))


class ApiPointProvider(VehicleReportProvider):
    name = "apipoint"

    def __init__(self) -> None:
        self.api_key = os.getenv("APIPOINT_API_KEY", "").strip()
        # Keep every HTTP call bounded so the complete provider operation
        # remains below the 15-minute idempotency lease.
        self.timeout = _bounded_env_int(
            "APIPOINT_TIMEOUT_SECONDS", default=30, minimum=5, maximum=30
        )
        self.max_wait_seconds = _bounded_env_int(
            "APIPOINT_REPORT_MAX_WAIT_SECONDS", default=300, minimum=30, maximum=600
        )
        self.poll_interval_seconds = _bounded_env_int(
            "APIPOINT_POLL_INTERVAL_SECONDS", default=10, minimum=5, maximum=30
        )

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

    def _call(
        self,
        payload: dict[str, Any],
        *,
        deadline: float | None = None,
    ) -> dict[str, Any]:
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
        request_deadline = deadline if deadline is not None else time.monotonic() + self.timeout
        try:
            remaining = request_deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError("ApiPoint operation deadline exceeded")
            with urlopen(request, timeout=min(self.timeout, remaining)) as response:
                chunks: list[bytes] = []
                while True:
                    remaining = request_deadline - time.monotonic()
                    if remaining <= 0:
                        raise TimeoutError("ApiPoint operation deadline exceeded")
                    socket = getattr(
                        getattr(getattr(response, "fp", None), "raw", None),
                        "_sock",
                        None,
                    )
                    if socket is not None:
                        socket.settimeout(min(self.timeout, remaining))
                    reader = getattr(response, "read1", None) or response.read
                    chunk = reader(64 * 1024)
                    if not chunk:
                        break
                    chunks.append(chunk)
                    if time.monotonic() >= request_deadline:
                        raise TimeoutError("ApiPoint operation deadline exceeded")
                raw = b"".join(chunks).decode("utf-8")
        except HTTPError as error:
            raise ProviderError(f"ApiPoint вернул HTTP {error.code}") from error
        except UnicodeDecodeError as error:
            raise ProviderError("ApiPoint вернул ответ в некорректной кодировке") from error
        except (URLError, TimeoutError, OSError) as error:
            raise ProviderError("Превышено время ожидания ответа ApiPoint") from error
        try:
            data = json.loads(raw)
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise ProviderError("ApiPoint вернул некорректный JSON или кодировку") from error
        if not isinstance(data, dict):
            raise ProviderError("ApiPoint вернул неожиданный формат ответа")
        if data.get("status") not in (None, 200, "200"):
            raise ProviderError(f"ApiPoint отклонил запрос: {data.get('message') or data.get('error') or data.get('status')}")
        return data

    @staticmethod
    def _source_result(data: dict[str, Any], source: str = "reportjson") -> dict[str, Any]:
        result = data.get("result")
        if not isinstance(result, dict) or not isinstance(result.get(source), dict):
            raise ProviderError(f"ApiPoint не вернул блок {source}")
        source_result = result[source]
        if source_result.get("error") is True:
            raise ProviderError(source_result.get("message") or f"ApiPoint вернул ошибку источника {source}")
        return source_result

    @staticmethod
    def validate_precheck_input(*, vin: str | None = None, plate: str | None = None) -> tuple[str, str]:
        """Validate and normalize input without making a billable provider call."""
        normalized_vin = (vin or "").strip().upper()
        normalized_plate = re.sub(r"\s+", "", (plate or "")).replace("-", "").upper()
        if normalized_vin and not VIN_PATTERN.fullmatch(normalized_vin):
            raise ValueError("Некорректный VIN")
        if not normalized_vin and not PLATE_PATTERN.fullmatch(normalized_plate):
            raise ValueError("Укажите корректный VIN или российский госномер")
        return normalized_vin, normalized_plate

    def get_precheck(self, *, vin: str | None = None, plate: str | None = None) -> dict[str, Any]:
        """Run ApiPoint's paid 2.10 RUB preliminary check by VIN or plate."""
        normalized_vin, normalized_plate = self.validate_precheck_input(vin=vin, plate=plate)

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

    def _resolve_vin(self, plate: str, *, deadline: float | None = None) -> str:
        data = self._call({"sources": "number2vin", "gosnomer": plate}, deadline=deadline)
        source = data.get("result", {}).get("number2vin", {})
        resolved = source.get("result", {}).get("vin")
        if source.get("error") is not False or not isinstance(resolved, str) or not VIN_PATTERN.fullmatch(resolved):
            raise ProviderError("ApiPoint не смог определить VIN по госномеру")
        return resolved

    def get_report(self, *, vin: str | None = None, plate: str | None = None) -> dict[str, Any]:
        normalized_vin = (vin or "").strip().upper()
        normalized_plate = (plate or "").replace(" ", "").replace("-", "").upper()
        if normalized_vin and not VIN_PATTERN.fullmatch(normalized_vin):
            raise ValueError("Некорректный VIN")
        if not normalized_vin and not PLATE_PATTERN.fullmatch(normalized_plate):
            raise ValueError("Укажите корректный VIN или российский госномер")

        # Keep the entire provider operation below the 15-minute idempotency
        # lease, with time left for the backend to persist its final state.
        operation_budget = min(
            self.max_wait_seconds + 3 * self.timeout + self.poll_interval_seconds,
            840,
        )
        deadline = time.monotonic() + operation_budget
        report_vin = normalized_vin or self._resolve_vin(normalized_plate, deadline=deadline)
        created = self._call(
            {"sources": "reportjson", "mode": "create", "vin": report_vin},
            deadline=deadline,
        )
        task = self._source_result(created).get("Task")
        if not isinstance(task, dict) or not task.get("ID"):
            raise ProviderError("ApiPoint не вернул идентификатор задачи отчёта")
        task_id = task["ID"]

        poll_deadline = min(deadline, time.monotonic() + self.max_wait_seconds)
        while time.monotonic() < poll_deadline:
            checked = self._call(
                {"sources": "reportjson", "mode": "check", "id": task_id},
                deadline=deadline,
            )
            task_state = self._source_result(checked).get("Task")
            if not isinstance(task_state, dict):
                raise ProviderError("ApiPoint вернул некорректный статус задачи")
            if task_state.get("Error") or task_state.get("Status") in (2, 3, 4, "Failed", "Error", "failed", "error"):
                raise ProviderError("ApiPoint не смог сформировать автомобильный отчёт")
            if task_state.get("Status") in (1, "1", "Completed", "completed"):
                result = self._call(
                    {"sources": "reportjson", "mode": "result", "id": task_id},
                    deadline=deadline,
                )
                report_data = self._source_result(result)
                if report_data.get("Error"):
                    raise ProviderError("ApiPoint вернул ошибку при получении отчёта")
                if isinstance(report_data.get("Task"), dict) and report_data["Task"]["Status"] not in (1, "1", "Completed", "completed"):
                    raise ProviderError("ApiPoint ещё не завершил формирование отчёта")
                return {
                    "provider": self.name,
                    "task_id": task_id,
                    "vin": report_vin,
                    "plate": normalized_plate or None,
                    "price": result.get("price"),
                    "report": report_data,
                }
            remaining = poll_deadline - time.monotonic()
            if remaining > 0:
                time.sleep(min(self.poll_interval_seconds, remaining))
        raise ProviderError("ApiPoint ещё формирует отчёт. Попробуйте запросить результат позже.")
