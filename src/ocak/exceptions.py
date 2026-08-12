from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from ocak.models import ExportResult


class OcakError(Exception):
    """Base exception for public Ocak library errors."""


class OcakConfigError(OcakError, ValueError):
    """Raised when an ExportConfig value is invalid."""


class OcakStrictModeError(OcakError):
    """Raised when strict mode is requested and export diagnostics are not clean."""

    def __init__(self, message: str, result: ExportResult | None = None) -> None:
        super().__init__(message)
        self.result = result
