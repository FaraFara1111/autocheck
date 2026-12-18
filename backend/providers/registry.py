"""Provider selection for the single full-report product."""
from __future__ import annotations

import os
from typing import Any

from .antiperekup import AntiperekupProvider
from .base import VehicleReportProvider


def get_provider() -> None:
    """Legacy preliminary-check hook: short checks are intentionally disabled."""
    return None


def get_full_report_provider() -> VehicleReportProvider | None:
    """The only production report provider is Antiperekup."""
    selected = os.getenv("AUTOCHECK_FULL_REPORT_PROVIDER", "antiperekup").strip().lower()
    if selected in ("", "none", "disabled"):
        return None
    if selected == "antiperekup":
        return AntiperekupProvider()
    raise ValueError("AutoCheck supports only Antiperekup for full reports")


def get_provider_status() -> dict[str, Any]:
    try:
        provider = get_full_report_provider()
    except ValueError as error:
        return {
            "preliminary_check": {
                "provider": "disabled",
                "configured": False,
                "ready": False,
                "message": "Краткие проверки отключены",
            },
            "full_report": {
                "provider": "unknown",
                "configured": False,
                "ready": False,
                "message": str(error),
            },
            "configured": False,
            "ready": False,
        }

    full_status = provider.status() if provider else {
        "provider": "none",
        "configured": False,
        "ready": False,
        "message": "Источник полного отчёта отключён",
    }
    return {
        "preliminary_check": {
            "provider": "disabled",
            "configured": False,
            "ready": False,
            "message": "Краткие проверки отключены; доступен только полный отчёт",
        },
        "full_report": full_status,
        "configured": bool(full_status.get("configured")),
        "ready": bool(full_status.get("ready")),
    }
