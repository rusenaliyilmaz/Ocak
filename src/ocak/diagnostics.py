from __future__ import annotations

from dataclasses import dataclass
from typing import Literal


DiagnosticCode = Literal[
    "unsupported_extension",
    "excluded_by_glob",
    "file_too_large",
    "file_count_limit",
    "cannot_stat_file",
    "cannot_read_file",
    "binary_file",
    "symlink_escape",
    "parser_unavailable",
    "parse_error",
]
DiagnosticSeverity = Literal["info", "warning", "error"]


@dataclass(slots=True)
class Diagnostic:
    code: DiagnosticCode
    severity: DiagnosticSeverity
    message: str
    relative_path: str
    line: int | None = None
    column: int | None = None
