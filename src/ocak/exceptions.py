from __future__ import annotations


class OcakError(Exception):
    """Base exception for public Ocak library errors."""


class OcakConfigError(OcakError, ValueError):
    """Raised when an ExportConfig value is invalid."""


class OcakStrictModeError(OcakError):
    """Raised when strict mode is requested and export diagnostics are not clean."""
