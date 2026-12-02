import json
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen


NHTSA_BASE_URL = "https://vpic.nhtsa.dot.gov/api/vehicles/DecodeVinValues"


def decode_vin_with_nhtsa(vin: str) -> dict:
    """Decode a VIN through the public NHTSA vPIC API.

    This source is strongest for vehicles intended for the US market.
    A missing result is not proof that a VIN is invalid.
    """
    url = f"{NHTSA_BASE_URL}/{quote(vin, safe='')}?format=json"
    request = Request(
        url,
        headers={"Accept": "application/json", "User-Agent": "AutoCheck/1.0"},
    )

    try:
        with urlopen(request, timeout=12) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except (HTTPError, URLError, TimeoutError, json.JSONDecodeError) as exc:
        return {
            "status": "error",
            "message": f"Сервис декодирования VIN временно недоступен: {exc.__class__.__name__}",
            "source": "NHTSA vPIC",
            "data": None,
        }

    results = payload.get("Results") or []
    if not results or not isinstance(results[0], dict):
        return {
            "status": "not_found",
            "message": "Сервис не вернул данные по этому VIN",
            "source": "NHTSA vPIC",
            "data": None,
        }

    raw = results[0]
    make = raw.get("Make") or None
    model = raw.get("Model") or None
    year_value = raw.get("ModelYear") or None

    try:
        year = int(year_value) if year_value else None
    except (TypeError, ValueError):
        year = None

    vehicle = {
        "make": make,
        "model": model,
        "year": year,
        "category": raw.get("VehicleType") or raw.get("BodyClass") or None,
    }

    if not any((make, model, year)):
        return {
            "status": "not_found",
            "message": raw.get("ErrorText") or "Не удалось определить марку, модель и год",
            "source": "NHTSA vPIC",
            "data": vehicle,
        }

    return {
        "status": "found",
        "message": "Данные получены из NHTSA vPIC. Сверьте их с документами автомобиля.",
        "source": "NHTSA vPIC",
        "data": vehicle,
    }
