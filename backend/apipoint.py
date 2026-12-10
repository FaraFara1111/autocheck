"""Minimal apiPoint client.

Credentials are read only from environment variables and are never returned
by the API. See https://apipoint.ru/documentation.
"""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen


API_URL = os.getenv("APIPOINT_API_URL", "https://apipoint.ru/api/call").rstrip("/")
BALANCE_URL = os.getenv("APIPOINT_BALANCE_URL", "https://apipoint.ru/api/balance").rstrip("/")
TIMEOUT_SECONDS = float(os.getenv("APIPOINT_TIMEOUT_SECONDS", "20"))


class ApiPointError(Exception):
    """Raised when apiPoint cannot complete a request."""


def is_configured() -> bool:
    return bool(os.getenv("APIPOINT_TOKEN", "").strip())


def _post(url: str, payload: dict | None = None) -> dict:
    token = os.getenv("APIPOINT_TOKEN", "").strip()
    if not token:
        raise ApiPointError("APIpoint не настроен: отсутствует APIPOINT_TOKEN")

    body = json.dumps(payload or {}).encode("utf-8")
    request = Request(
        url,
        data=body,
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "Accept": "application/json",
            "User-Agent": "AutoCheck/1.0",
        },
        method="POST",
    )
    try:
        with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
            data = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        # Do not expose response bodies: they may contain provider/account data.
        raise ApiPointError(f"APIpoint вернул HTTP {exc.code}") from exc
    except (URLError, TimeoutError) as exc:
        raise ApiPointError("APIpoint временно недоступен") from exc
    except json.JSONDecodeError as exc:
        raise ApiPointError("APIpoint вернул некорректный JSON") from exc

    if not isinstance(data, dict):
        raise ApiPointError("APIpoint вернул ответ неизвестного формата")
    return data


def get_account_info() -> dict:
    """Return provider account balance and available source names."""
    return _post(BALANCE_URL)


def check_vehicle(*, vin: str | None = None, plate: str | None = None) -> dict:
    """Run apiPoint's documented preliminary vehicle check (source='check')."""
    payload = {"sources": "check"}
    if vin:
        payload["vin"] = vin
    if plate:
        # apiPoint names the registration number parameter 'gosnumber'.
        payload["gosnumber"] = plate

    response = _post(API_URL, payload)
    if response.get("status") != 200:
        raise ApiPointError("APIpoint не подтвердил выполнение проверки")

    result = response.get("result")
    source_result = result.get("check") if isinstance(result, dict) else None
    if not isinstance(source_result, dict):
        raise ApiPointError("В ответе APIpoint отсутствует результат check")
    if source_result.get("error"):
        raise ApiPointError("APIpoint сообщил об ошибке проверки")

    vehicle = source_result.get("result")
    if not isinstance(vehicle, dict):
        raise ApiPointError("APIpoint не вернул характеристики автомобиля")

    return {
        "vehicle": {
            "make": vehicle.get("Marka"),
            "model": vehicle.get("Model"),
            "year": vehicle.get("Year"),
            "category": vehicle.get("VehicleType") or vehicle.get("BodyClass"),
            "vin": vehicle.get("Vin") or source_result.get("vin"),
            "plate": vehicle.get("Number") or source_result.get("gosnomer") or plate,
            "color": vehicle.get("Color"),
            "engine_volume": vehicle.get("Volume"),
            "horse_power": vehicle.get("HorsePower"),
        },
        "provider_response": response,
    }
