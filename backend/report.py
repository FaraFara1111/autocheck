import json
from datetime import datetime, timezone
from typing import Any, Literal

from pydantic import BaseModel


SectionStatus = Literal["not_connected", "found", "not_found", "error"]


class ReportSection(BaseModel):
    status: SectionStatus = "not_connected"
    message: str
    source: str | None = None
    checked_at: datetime | None = None
    data: dict[str, Any] | list[Any] | None = None


def pending_section() -> dict[str, Any]:
    return ReportSection(
        status="not_connected",
        message="Источник данных пока не подключён",
    ).model_dump(mode="json")


def build_empty_report(
    vehicle: dict[str, Any] | None = None,
    vin_decode: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build the stable report structure and include available VIN data."""
    decoded_vehicle = vehicle or {
        "make": None,
        "model": None,
        "year": None,
        "category": None,
    }

    sections = {
        "owners": pending_section(),
        "accidents": pending_section(),
        "restrictions": pending_section(),
        "pledge": pending_section(),
        "leasing": pending_section(),
        "wanted": pending_section(),
        "customs": pending_section(),
        "utilization": pending_section(),
        "fines": pending_section(),
        "gibdd_status": pending_section(),
        "mileage": pending_section(),
        "technical_inspections": pending_section(),
        "insurance": pending_section(),
        "taxi": pending_section(),
        "ads": pending_section(),
    }

    if vin_decode is not None:
        sections["vin_decode"] = ReportSection(
            status=vin_decode["status"],
            message=vin_decode["message"],
            source=vin_decode.get("source"),
            checked_at=datetime.now(timezone.utc),
            data=vin_decode.get("data"),
        ).model_dump(mode="json")

    return {
        "vehicle": decoded_vehicle,
        "sections": sections,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }



# Keys observed in ApiPoint's published individual-source schemas. The full
# report endpoint's complete result schema is not published in the docs, so
# unknown sections are preserved as raw data rather than guessed.
APIPOINT_SECTION_KEYS = {
    "owners": ("owners", "ownership", "gibddhistory", "regperiods", "ownerShipPeriod", "periods"),
    "accidents": ("accidents", "dtp"),
    "restrictions": ("restrictions", "restrict"),
    "wanted": ("wanted",),
    "pledge": ("pledge", "pledges", "zalog", "zalogvin", "fnp"),
    "leasing": ("leasing",),
    "mileage": ("mileage", "probeg", "probeg2"),
    "technical_inspections": ("technical_inspections", "servicemaintenance", "eaisto", "eaistobyvinorgosnum", "inspection", "inspections"),
    "insurance": ("insurance", "osago"),
    "taxi": ("taxi", "taxiusage"),
    "ads": ("ads", "avito", "autoru", "saleads", "announcements"),
    "customs": ("customs",),
    "utilization": ("utilization",),
    "fines": ("fines", "shtraf"),
    "gibdd_status": ("gai",),
}


def _decode_json_values(value: Any) -> Any:
    """Decode JSON-encoded strings nested in ApiPoint report sections."""
    if isinstance(value, dict):
        return {key: _decode_json_values(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_decode_json_values(item) for item in value]
    if isinstance(value, str):
        candidate = value.strip()
        if candidate.startswith("{") or candidate.startswith("["):
            try:
                decoded = json.loads(candidate)
            except (json.JSONDecodeError, TypeError):
                return value
            if isinstance(decoded, (dict, list)):
                return _decode_json_values(decoded)
    return value

def _key_token(value: Any) -> str:
    return "".join(char for char in str(value).casefold() if char.isalnum())


def _meaningful(value: Any) -> bool:
    if value is None or value == "" or value == [] or value == {}:
        return False
    if isinstance(value, dict):
        if value.get("error") is True:
            return False
        return any(_meaningful(item) for key, item in value.items() if key not in {"error"})
    if isinstance(value, list):
        return any(_meaningful(item) for item in value)
    return True


def _find_named_value(payload: Any, accepted: tuple[str, ...]) -> Any:
    accepted_tokens = {_key_token(item) for item in accepted}
    if isinstance(payload, dict):
        for key, value in payload.items():
            if _key_token(key) in accepted_tokens:
                return value
        for value in payload.values():
            found = _find_named_value(value, accepted)
            if found is not None:
                return found
    elif isinstance(payload, list):
        for value in payload:
            found = _find_named_value(value, accepted)
            if found is not None:
                return found
    return None


def _section_data(section_name: str, raw: Any) -> dict[str, Any] | list[Any] | None:
    """Remove ApiPoint transport wrappers and keep user-facing section data."""
    if isinstance(raw, dict):
        result = raw.get("result")
        if section_name == "owners" and isinstance(result, dict):
            request_result = result.get("RequestResult")
            if isinstance(request_result, dict) and isinstance(request_result.get("periods"), list):
                return {"periods": request_result["periods"]}
        if result is not None and isinstance(result, (dict, list)):
            return result
        if section_name == "accidents" and isinstance(raw.get("dtpData"), dict):
            return raw["dtpData"]
        if section_name == "owners" and isinstance(raw.get("RequestResult"), dict):
            periods = raw["RequestResult"].get("periods")
            if isinstance(periods, list):
                return {"periods": periods}
        metadata = {"start", "end", "requestTime", "requestDate", "vin", "frame", "error", "hostname", "registerToken"}
        cleaned = {key: value for key, value in raw.items() if key not in metadata and value not in (None, "", [], {})}
        return cleaned or None
    if isinstance(raw, list):
        return raw
    return {"value": raw} if raw not in (None, "") else None

def _section_has_records(section_name: str, raw: Any) -> bool:
    """Interpret documented negative-result flags before rendering section status."""
    flag_names = {
        "accidents": ("hasDtp",),
        "restrictions": ("hasRestrict",),
        "pledge": ("zalog",),
    }
    for flag_name in flag_names.get(section_name, ()):
        flag = _find_named_value(raw, (flag_name,))
        if isinstance(flag, bool):
            return flag
    if section_name == "wanted":
        count = _find_named_value(raw, ("count",))
        if isinstance(count, (int, float)):
            return count > 0
    if section_name == "gibdd_status":
        provider_status = _find_named_value(raw, ("status",))
        if isinstance(provider_status, str) and provider_status.casefold() in {"ok", "success", "found"}:
            return True
    return _meaningful(_section_data(section_name, raw))

def normalize_apipoint_report(
    payload: dict[str, Any],
    *,
    vin: str | None = None,
    plate: str | None = None,
) -> dict[str, Any]:
    """Translate recognized ApiPoint keys to AutoCheck sections without inventing data.

    ApiPoint's public docs show the async task envelope but not a complete
    report-result example. Unknown or differently named sections therefore
    remain available in provider_raw and are not marked as clean.
    """
    payload = _decode_json_values(payload)

    vehicle: dict[str, Any] = {
        "make": None,
        "model": None,
        "year": None,
        "category": None,
        "vin": vin,
        "plate": plate,
    }
    candidate = _find_named_value(payload, ("vehicle", "RequestResult", "reghistory"))
    if isinstance(candidate, dict):
        make = candidate.get("make") or candidate.get("brand") or candidate.get("vehicle_brand") or candidate.get("marka")
        model = candidate.get("model") or candidate.get("vehicle_model")
        brand_model = candidate.get("vehicle_brandmodel") or candidate.get("markaModel")
        if (not make or not model) and isinstance(brand_model, str):
            parts = brand_model.strip().split(maxsplit=1)
            make = make or (parts[0] if parts else None)
            model = model or (parts[1] if len(parts) > 1 else None)
        vehicle.update({
            "make": make,
            "model": model,
            "year": candidate.get("year") or candidate.get("vehicle_releaseyear"),
            "category": candidate.get("category") or candidate.get("vehicle_type_name") or candidate.get("type"),
            "vin": candidate.get("vin") or candidate.get("vehicle_vin") or vin,
            "color": candidate.get("color") or candidate.get("vehicle_bodycolor"),
            "engine_volume": candidate.get("engine_volume") or candidate.get("vehicle_enclosedvolume") or candidate.get("engineVolume"),
            "engine_power": candidate.get("engine_power") or candidate.get("vehicle_enginepower") or candidate.get("enginePower"),
            "body_number": candidate.get("body_number") or candidate.get("vehicle_body_number") or candidate.get("bodyNumber"),
        })

    sections: dict[str, Any] = {}
    for section_name, aliases in APIPOINT_SECTION_KEYS.items():
        raw = _find_named_value(payload, aliases)
        if raw is None:
            sections[section_name] = pending_section()
            continue
        error_flag = isinstance(raw, dict) and raw.get("error") is True
        if error_flag:
            sections[section_name] = ReportSection(
                status="error",
                message="Поставщик сообщил об ошибке для этого раздела",
                source="ApiPoint",
                checked_at=datetime.now(timezone.utc),
            ).model_dump(mode="json")
        elif _section_has_records(section_name, raw):
            sections[section_name] = ReportSection(
                status="found",
                message="Получены сведения из ApiPoint; проверьте детали",
                source="ApiPoint",
                checked_at=datetime.now(timezone.utc),
                data=_section_data(section_name, raw),
            ).model_dump(mode="json")
        else:
            sections[section_name] = ReportSection(
                status="not_found",
                message="В ответе источника нет записей",
                source="ApiPoint",
                checked_at=datetime.now(timezone.utc),
                data=_section_data(section_name, raw),
            ).model_dump(mode="json")

    return {
        "vehicle": vehicle,
        "sections": sections,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
