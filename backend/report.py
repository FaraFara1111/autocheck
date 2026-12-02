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


def build_empty_report() -> dict[str, Any]:
    """Return a consistent report structure until data providers are connected."""
    return {
        "vehicle": {
            "make": None,
            "model": None,
            "year": None,
            "category": None,
        },
        "sections": {
            "owners": pending_section(),
            "accidents": pending_section(),
            "restrictions": pending_section(),
            "pledge": pending_section(),
            "mileage": pending_section(),
            "technical_inspections": pending_section(),
            "insurance": pending_section(),
            "taxi": pending_section(),
            "ads": pending_section(),
        },
        "generated_at": datetime.now(timezone.utc).isoformat(),
    }
