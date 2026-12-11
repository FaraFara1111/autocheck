"""Shared contract for vehicle-history providers."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import Any


class ProviderError(Exception):
    """Base exception for an upstream vehicle-data provider."""


class ProviderNotConfigured(ProviderError):
    """Raised when provider credentials or required settings are absent."""


class VehicleReportProvider(ABC):
    """Adapter contract implemented by each external data provider."""

    name: str

    @abstractmethod
    def get_report(
        self,
        *,
        vin: str | None = None,
        plate: str | None = None,
    ) -> dict[str, Any]:
        """Return provider data in its native format.

        Adapters must not invent missing values. The report normalizer will
        translate the provider response into AutoCheck's stable report schema.
        """
        raise NotImplementedError

    @abstractmethod
    def status(self) -> dict[str, Any]:
        """Return a safe status payload; never expose credentials."""
        raise NotImplementedError
