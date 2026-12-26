"""Provider selection and safe integration status."""
from __future__ import annotations

import os
from typing import Any

from .apipoint import ApiPointProvider
from .antiperekup import AntiperekupProvider
from .base import VehicleReportProvider


def get_provider() -> VehicleReportProvider | None:
    """Provider for the inexpensive preliminary check (ApiPoint for now)."""
    selected = os.getenv("AUTOCHECK_VEHICLE_PROVIDER", "apipoint").strip().lower()
    if selected in ("", "none", "disabled"):
        return None
    if selected == "apipoint":
        return ApiPointProvider()
    raise ValueError(f"Unknown AutoCheck preliminary-check provider: {selected}")


def get_full_report_provider() -> VehicleReportProvider | None:
    """Provider for the paid full report; deliberately independent of precheck."""
    selected = os.getenv("AUTOCHECK_FULL_REPORT_PROVIDER", "antiperekup").strip().lower()
    if selected in ("", "none", "disabled"):
        return None
    if selected == "antiperekup":
        return AntiperekupProvider()
    if selected == "apipoint":
        return ApiPointProvider()
    raise ValueError(f"Unknown AutoCheck full-report provider: {selected}")


def get_provider_status() -> dict[str, Any]:
    try:
        short_provider = get_provider()
        full_provider = get_full_report_provider()
    except ValueError as error:
        return {
            "provider": "unknown",
            "configured": False,
            "ready": False,
            "message": str(error),
        }

    short_status = short_provider.status() if short_provider else {
        "provider": "none", "configured": False, "ready": False,
        "message": "Источник предварительной проверки отключён",
    }
    full_status = full_provider.status() if full_provider else {
        "provider": "none", "configured": False, "ready": False,
        "message": "Источник полного отчёта отключён",
    }
    return {
        "preliminary_check": short_status,
        "full_report": full_status,
        "configured": bool(short_status.get("configured") or full_status.get("configured")),
        "ready": bool(short_status.get("ready") or full_status.get("ready")),
    }
