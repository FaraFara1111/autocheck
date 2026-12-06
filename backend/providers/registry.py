"""Provider selection and safe integration status."""
from __future__ import annotations

import os
from typing import Any

from .apipoint import ApiPointProvider
from .base import VehicleReportProvider


def get_provider() -> VehicleReportProvider | None:
    selected = os.getenv("AUTOCHECK_VEHICLE_PROVIDER", "none").strip().lower()
    if selected in ("", "none", "disabled"):
        return None
    if selected == "apipoint":
        return ApiPointProvider()
    raise ValueError(f"Unknown AutoCheck vehicle provider: {selected}")


def get_provider_status() -> dict[str, Any]:
    try:
        provider = get_provider()
    except ValueError as error:
        return {
            "provider": "unknown",
            "configured": False,
            "ready": False,
            "message": str(error),
        }

    if provider is None:
        return {
            "provider": "none",
            "configured": False,
            "ready": False,
            "message": "Источник автомобильных данных пока не выбран",
        }

    return provider.status()
