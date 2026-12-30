"""Provider selection for AutoCheck vehicle reports."""
from __future__ import annotations

import os
from typing import Any

from .apipoint import ApiPointProvider
from .base import VehicleReportProvider


def get_provider() -> ApiPointProvider | None:
    """Return ApiPoint for preliminary vehicle checks when enabled."""
    selected = os.getenv("AUTOCHECK_VEHICLE_PROVIDER", "apipoint").strip().lower()
    if selected in ("", "none", "disabled"):
        return None
    if selected == "apipoint":
        return ApiPointProvider()
    raise ValueError("AutoCheck supports only ApiPoint for vehicle checks")


def get_full_report_provider() -> VehicleReportProvider | None:
    """Return the configured full-report provider; ApiPoint supports fullapi."""
    selected = os.getenv("AUTOCHECK_FULL_REPORT_PROVIDER", "apipoint").strip().lower()
    if selected in ("", "none", "disabled"):
        return None
    if selected == "apipoint":
        return ApiPointProvider()
    raise ValueError("AutoCheck supports only ApiPoint for full reports")


def get_provider_status() -> dict[str, Any]:
    try:
        preliminary = get_provider()
        full = get_full_report_provider()
    except ValueError as error:
        failed = {"provider": "unknown", "configured": False, "ready": False, "message": str(error)}
        return {"preliminary_check": failed, "full_report": failed, "configured": False, "ready": False}

    preliminary_status = preliminary.status() if preliminary else {
        "provider": "none", "configured": False, "ready": False,
        "message": "Источник краткой проверки отключён",
    }
    full_status = full.status() if full else {
        "provider": "none", "configured": False, "ready": False,
        "message": "Источник полного отчёта отключён",
    }
    return {
        "preliminary_check": preliminary_status,
        "full_report": full_status,
        "configured": bool(preliminary_status.get("configured") or full_status.get("configured")),
        "ready": bool(preliminary_status.get("ready") or full_status.get("ready")),
    }
