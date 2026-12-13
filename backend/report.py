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
    "owners": ("owners", "ownership", "gibddhistory", "regperiods"),
    "accidents": ("accidents", "dtp"),
    "restrictions": ("restrictions", "restrict"),
    "pledge": ("pledge", "pledges", "zalog", "fnp"),
    "mileage": ("mileage", "probeg", "probeg2"),
    "technical_inspections": ("technical_inspections", "servicemaintenance", "eaistobyvinorgosnum"),
    "insurance": ("insurance", "osago"),
    "taxi": ("taxi", "taxiusage"),
    "ads": ("ads", "avito", "autoru", "saleads"),
}


def _key_token(value: Any) -> str:
    return "".join(char for char in str(value).casefold() if char.isalnum())


_APIPOINT_META_KEYS = {
    "error", "status", "message", "task", "msg", "startrequest",
    "completerequest", "requestparams", "issrvavail", "needupdate",
    "creadate", "createdate", "previous", "previos",
}
_EMPTY_SENTINEL_VALUES = {"0001-01-01", "0001-01-01t00:00:00", "0001-01-01t00:00:00z"}


def _meaningful(value: Any) -> bool:
    """Return True only for actual report values, not ApiPoint status envelopes."""
    if value is None or value == "" or value == [] or value == {}:
        return False
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return value != 0
    if isinstance(value, str):
        return value.strip().casefold() not in _EMPTY_SENTINEL_VALUES
    if isinstance(value, dict):
        if value.get("error") is True:
            return False
        return any(
            _meaningful(item)
            for key, item in value.items()
            if _key_token(key) not in _APIPOINT_META_KEYS
        )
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


def apipoint_report_has_data(payload: Any) -> bool:
    """Whether at least one recognized report section contains substantive data."""
    if not isinstance(payload, dict):
        return False
    for aliases in APIPOINT_SECTION_KEYS.values():
        raw = _find_named_value(payload, aliases)
        if _meaningful(raw):
            return True
    return False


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
    vehicle: dict[str, Any] = {
        "make": None,
        "model": None,
        "year": None,
        "category": None,
        "vin": vin,
        "plate": plate,
    }
    candidate = _find_named_value(payload, ("vehicle", "RequestResult"))
    if isinstance(candidate, dict):
        make = candidate.get("make") or candidate.get("brand") or candidate.get("vehicle_brand")
        model = candidate.get("model") or candidate.get("vehicle_model")
        brand_model = candidate.get("vehicle_brandmodel")
        if (not make or not model) and isinstance(brand_model, str):
            parts = brand_model.strip().split(maxsplit=1)
            make = make or (parts[0] if parts else None)
            model = model or (parts[1] if len(parts) > 1 else None)
        vehicle.update({
            "make": make,
            "model": model,
            "year": candidate.get("year") or candidate.get("vehicle_releaseyear"),
            "category": candidate.get("category") or candidate.get("vehicle_type_name"),
            "vin": candidate.get("vin") or candidate.get("vehicle_vin") or vin,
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
        elif _meaningful(raw):
            sections[section_name] = ReportSection(
                status="found",
                message="Получены сведения из ApiPoint; проверьте детали",
                source="ApiPoint",
                checked_at=datetime.now(timezone.utc),
                data=raw if isinstance(raw, (dict, list)) else {"value": raw},
            ).model_dump(mode="json")
        else:
            sections[section_name] = ReportSection(
                status="not_found",
                message="В ответе источника нет записей",
                source="ApiPoint",
                checked_at=datetime.now(timezone.utc),
                data=raw if isinstance(raw, (dict, list)) else {"value": raw},
            ).model_dump(mode="json")

    return {
        "vehicle": vehicle,
        "sections": sections,
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
