from __future__ import annotations

from dataclasses import dataclass


@dataclass(slots=True)
class Diagnostic:
    relative_path: str
    severity: str
    message: str
