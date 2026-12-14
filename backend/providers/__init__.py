"""Vehicle-data provider adapters for AutoCheck.

Provider credentials and external API calls must remain on the backend.
"""
from .base import ProviderError, ProviderNotConfigured, VehicleReportProvider
from .registry import get_provider, get_full_report_provider, get_provider_status

__all__ = [
    "ProviderError",
    "ProviderNotConfigured",
    "VehicleReportProvider",
    "get_provider",
    "get_full_report_provider",
    "get_provider_status",
]
