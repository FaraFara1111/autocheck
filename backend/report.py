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
    "wanted": ("wanted", "search"),
    "pledge": ("pledge", "pledges", "zalog", "zalogvin", "zalogreestr", "fnp"),
    "leasing": ("leasing",),
    "mileage": ("mileage", "probeg", "probeg2"),
    "technical_inspections": ("technical_inspections", "servicemaintenance", "eaisto", "eaistobyvinorgosnum", "inspection", "inspections"),
    "insurance": ("insurance", "osago"),
    "taxi": ("taxi", "taxiusage"),
    "ads": ("ads", "avito", "autoru", "saleads", "announcements", "autonumber", "offerbyvin"),
    "customs": ("customs",),
    "utilization": ("utilization",),
    "fines": ("fines", "shtraf"),
    "gibdd_status": ("gai", "gibdd"),
    "vin_decode": ("decoding",),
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


_APIPOINT_META_KEYS = {
    "error", "status", "message", "task", "msg", "startrequest",
    "completerequest", "requestparams", "issrvavail", "needupdate",
    "credate", "creadate", "createdate", "previous", "previos",
}
_EMPTY_SENTINEL_VALUES = {
    "0001-01-01",
    "0001-01-01t00:00:00",
    "0001-01-01t00:00:00z",
}


def _meaningful(value: Any) -> bool:
    """Ignore provider envelopes and transport metadata when checking report data."""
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


def _clean_apipoint_data(value: Any, section_name: str) -> Any:
    """Recursively remove provider transport metadata before exposing section data."""
    if isinstance(value, dict):
        cleaned: dict[str, Any] = {}
        for key, item in value.items():
            token = _key_token(key)
            if token in _APIPOINT_META_KEYS:
                # ApiPoint's utilization status (for example, "paid") is domain data.
                if not (section_name == "utilization" and token == "status"):
                    continue
            cleaned[key] = _clean_apipoint_data(item, section_name)
        return cleaned
    if isinstance(value, list):
        return [_clean_apipoint_data(item, section_name) for item in value]
    return value


def _section_data(section_name: str, raw: Any) -> dict[str, Any] | list[Any] | None:
    """Remove ApiPoint transport wrappers and keep user-facing section data."""
    if isinstance(raw, dict):
        result = raw.get("result")
        if section_name == "owners" and isinstance(result, dict):
            request_result = result.get("RequestResult")
            if isinstance(request_result, dict) and isinstance(request_result.get("periods"), list):
                return {"periods": _clean_apipoint_data(request_result["periods"], section_name)}
        if result is not None and isinstance(result, (dict, list)):
            cleaned_result = _clean_apipoint_data(result, section_name)
            return cleaned_result or None
        if section_name == "accidents" and isinstance(raw.get("dtpData"), dict):
            cleaned_dtp = _clean_apipoint_data(raw["dtpData"], section_name)
            return cleaned_dtp or None
        if section_name == "owners" and isinstance(raw.get("RequestResult"), dict):
            periods = raw["RequestResult"].get("periods")
            if isinstance(periods, list):
                return {"periods": _clean_apipoint_data(periods, section_name)}
        cleaned = _clean_apipoint_data(raw, section_name)
        return cleaned or None
    if isinstance(raw, list):
        cleaned_list = _clean_apipoint_data(raw, section_name)
        return cleaned_list or None
    return {"value": raw} if raw not in (None, "") else None

def _utilization_status(raw: Any) -> str | None:
    """Return ApiPoint's utilization result status, which is domain data."""
    if not isinstance(raw, dict):
        return None
    result = raw.get("result")
    if not isinstance(result, dict):
        return None
    value = result.get("status")
    return value.strip().casefold() if isinstance(value, str) and value.strip() else None


def _section_has_records(section_name: str, raw: Any) -> bool:
    """Interpret positive and negative provider results before rendering status."""
    if isinstance(raw, bool) and section_name in {"accidents", "restrictions", "pledge"}:
        return raw
    if isinstance(raw, dict) and raw.get("error") is True:
        return False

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
        is_search = _find_named_value(raw, ("isSearch",))
        if isinstance(is_search, bool):
            return is_search
        count = _find_named_value(raw, ("count",))
        if isinstance(count, (int, float)):
            return count > 0

    if section_name == "pledge" and isinstance(raw, str):
        text = raw.casefold()
        if any(phrase in text for phrase in ("не найдена", "не найдено", "запись отсутствует", "записей нет")):
            return False

    if section_name == "gibdd_status":
        provider_status = _find_named_value(raw, ("status",))
        if isinstance(provider_status, str) and provider_status.casefold() in {"ok", "success", "found"}:
            return True

    if section_name == "utilization":
        status_value = _utilization_status(raw)
        if status_value is not None:
            return status_value not in {"error", "failed", "failure", "unknown", "not_found"}

    return _meaningful(_section_data(section_name, raw))


def _section_has_report_data(section_name: str, raw: Any) -> bool:
    """Whether a recognized section contains a real result, including confirmed negatives."""
    if raw is None or (isinstance(raw, dict) and raw.get("error") is True):
        return False
    if isinstance(raw, bool) and section_name in {"accidents", "restrictions", "pledge"}:
        return True

    # A boolean negative is still a valid provider answer, not an empty response.
    explicit_flags = {
        "accidents": ("hasDtp",),
        "restrictions": ("hasRestrict",),
        "pledge": ("zalog",),
    }
    for flag_name in explicit_flags.get(section_name, ()):
        if isinstance(_find_named_value(raw, (flag_name,)), bool):
            return True

    if section_name == "wanted":
        is_search = _find_named_value(raw, ("isSearch",))
        if isinstance(is_search, bool):
            return True
        count = _find_named_value(raw, ("count",))
        if isinstance(count, (int, float)):
            return True

    if section_name == "pledge" and isinstance(raw, str):
        return bool(raw.strip())

    if section_name == "gibdd_status":
        status_value = _find_named_value(raw, ("status",))
        if isinstance(status_value, str) and status_value.casefold() in {"ok", "success", "found"}:
            return True

    if section_name == "utilization":
        status_value = _utilization_status(raw)
        if status_value is not None and status_value not in {"error", "failed", "failure", "unknown", "not_found"}:
            return True

    return _meaningful(_section_data(section_name, raw))


def apipoint_report_has_data(payload: Any) -> bool:
    """Return True only when a recognized ApiPoint section has a substantive result."""
    if not isinstance(payload, dict):
        return False
    payload = _decode_json_values(payload)
    for section_name, aliases in APIPOINT_SECTION_KEYS.items():
        raw = _find_named_value(payload, aliases)
        if _section_has_report_data(section_name, raw):
            return True
    return False

def _extract_eaisto_mileage(raw: Any) -> list[dict[str, Any]]:
    """Extract only explicit odometer readings present in EAISTO records."""
    mileage_tokens = {
        "mileage", "probeg", "probegkm", "odometer", "odometerreading",
        "mileagevalue", "Пробег".casefold(), "ПоказанияОдометра".casefold(),
    }
    records = raw if isinstance(raw, list) else [raw]
    extracted: list[dict[str, Any]] = []

    def walk(value: Any, found: list[tuple[str, Any]]) -> None:
        if isinstance(value, dict):
            for key, item in value.items():
                if _key_token(key) in {_key_token(token) for token in mileage_tokens} and item not in (None, ""):
                    found.append((str(key), item))
                else:
                    walk(item, found)
        elif isinstance(value, list):
            for item in value:
                walk(item, found)

    for record in records:
        found: list[tuple[str, Any]] = []
        walk(record, found)
        if found:
            item: dict[str, Any] = {}
            if isinstance(record, dict):
                for date_key in ("date", "dateexpire", "inspectionDate"):
                    if record.get(date_key) not in (None, ""):
                        item["date"] = record[date_key]
                        break
            item["readings"] = [{"field": key, "value": value} for key, value in found]
            extracted.append(item)
    return extracted


def _extract_listing_mileage(raw: Any) -> list[dict[str, Any]]:
    """Convert explicit mileage values from VIN-matched sale listings into timeline entries."""
    offer_list = _find_named_value(raw, ("offerList",))
    if not isinstance(offer_list, list):
        return []
    readings: list[dict[str, Any]] = []
    for offer in offer_list:
        if not isinstance(offer, dict):
            continue
        distance = next((offer.get(key) for key in ("Distance", "distance", "mileage", "Mileage") if offer.get(key) not in (None, "")), None)
        if distance is None:
            continue
        item: dict[str, Any] = {"mileage": distance, "source": "Историческое объявление"}
        for date_key in ("Credate", "CreateDate", "Date", "date"):
            if offer.get(date_key) not in (None, ""):
                item["date"] = offer[date_key]
                break
        for url_key in ("Url", "url"):
            if offer.get(url_key):
                item["url"] = offer[url_key]
                break
        for source_key in ("SourceName", "Source", "source"):
            if offer.get(source_key):
                item["listing_source"] = offer[source_key]
                break
        readings.append(item)
    return readings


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
            "engine_number": candidate.get("engine_number") or candidate.get("engineNumber"),
            "engine_type": candidate.get("engine_type") or candidate.get("engineType"),
            "gear_type": candidate.get("gear_type") or candidate.get("gearType"),
            "transmission": candidate.get("transmission"),
            "pts": candidate.get("pts"),
        })

    sections: dict[str, Any] = {}
    for section_name, aliases in APIPOINT_SECTION_KEYS.items():
        raw = _find_named_value(payload, aliases)
        if section_name == "mileage":
            # EAISTO is a distinct source nested under technical_inspections.
            # Check it before generic mileage aliases, because recursive lookup
            # for "probeg" can otherwise mislabel an EAISTO field.
            eaisto_raw = _find_named_value(payload, APIPOINT_SECTION_KEYS["technical_inspections"])
            eaisto_readings = _extract_eaisto_mileage(eaisto_raw)
            if eaisto_readings:
                sections[section_name] = ReportSection(
                    status="found",
                    message="Показания одометра найдены в данных техосмотра ЕАИСТО",
                    source="ApiPoint / ЕАИСТО",
                    checked_at=datetime.now(timezone.utc),
                    data=eaisto_readings,
                ).model_dump(mode="json")
                continue
            offers_for_mileage = _find_named_value(payload, ("offerbyvin",))
            listing_readings = _extract_listing_mileage(offers_for_mileage)
            if listing_readings:
                mileage_data = _section_data("mileage", raw) if raw is not None else None
                if isinstance(mileage_data, list):
                    mileage_data = mileage_data + listing_readings
                elif mileage_data is None:
                    mileage_data = listing_readings
                else:
                    mileage_data = [mileage_data] + listing_readings
                sections[section_name] = ReportSection(
                    status="found",
                    message="История пробега собрана из записей и исторических объявлений",
                    source="ApiPoint",
                    checked_at=datetime.now(timezone.utc),
                    data=mileage_data,
                ).model_dump(mode="json")
                continue
        if section_name == "ads":
            autonumber_raw = _find_named_value(payload, ("autonumber",))
            offers_raw = _find_named_value(payload, ("offerbyvin",))
            combined_ads: list[Any] = []
            if isinstance(autonumber_raw, list):
                combined_ads.extend(autonumber_raw)
            elif autonumber_raw is not None:
                autonumber_data = _section_data("ads", autonumber_raw)
                if isinstance(autonumber_data, list):
                    combined_ads.extend(autonumber_data)
            if offers_raw is not None:
                offer_list = _find_named_value(offers_raw, ("offerList",))
                if isinstance(offer_list, list):
                    combined_ads.extend(offer_list)
                else:
                    offers_data = _section_data("ads", offers_raw)
                    if isinstance(offers_data, list):
                        combined_ads.extend(offers_data)
            if combined_ads:
                sections[section_name] = ReportSection(
                    status="found",
                    message="Найдены объявления из истории источников по VIN",
                    source="ApiPoint",
                    checked_at=datetime.now(timezone.utc),
                    data=combined_ads,
                ).model_dump(mode="json")
                continue
        if raw is None and section_name == "mileage":
            eaisto_raw = _find_named_value(payload, APIPOINT_SECTION_KEYS["technical_inspections"])
            eaisto_readings = _extract_eaisto_mileage(eaisto_raw)
            if eaisto_readings:
                sections[section_name] = ReportSection(
                    status="found",
                    message="Показания одометра найдены в данных техосмотра ЕАИСТО",
                    source="ApiPoint / ЕАИСТО",
                    checked_at=datetime.now(timezone.utc),
                    data=eaisto_readings,
                ).model_dump(mode="json")
                continue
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
