from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Literal

from ocak.diagnostics import Diagnostic, DiagnosticCode
from ocak.exceptions import OcakConfigError
from ocak.language_registry import LanguagePack


OutputFormat = Literal["classic", "json", "compact"]


DEFAULT_IGNORED_DIRECTORIES = {
    ".git",
    ".idea",
    ".vscode",
    "node_modules",
    "target",
    "build",
    "dist",
    "coverage",
    ".gradle",
    ".dart_tool",
    "__pycache__",
}


@dataclass(slots=True)
class ExportConfig:
    ignored_directories: set[str] | None = None
    use_default_ignores: bool = True
    include_globs: tuple[str, ...] = ()
    exclude_globs: tuple[str, ...] = ()
    max_file_size: int = 1_000_000
    max_file_count: int = 50_000
    grammar_cache_dir: Path | None = None
    doc_type: OutputFormat = "classic"
    preserve_nesting: bool = False
    max_expansion_ratio: float | None = None
    strict: bool = False

    def __post_init__(self) -> None:
        if self.max_file_size <= 0:
            raise OcakConfigError("max_file_size must be greater than 0")
        if self.max_file_count <= 0:
            raise OcakConfigError("max_file_count must be greater than 0")
        if self.doc_type not in {"classic", "json", "compact"}:
            raise OcakConfigError("doc_type must be one of: classic, json, compact")
        if self.preserve_nesting and self.doc_type != "json":
            raise OcakConfigError("preserve_nesting is only valid when doc_type is 'json'")
        for glob in (*self.include_globs, *self.exclude_globs):
            if not glob:
                raise OcakConfigError("glob filters must not be empty")
            if Path(glob).is_absolute():
                raise OcakConfigError("glob filters must be relative paths")

    @property
    def effective_ignored_directories(self) -> set[str]:
        ignored = set(DEFAULT_IGNORED_DIRECTORIES) if self.use_default_ignores else set()
        if self.ignored_directories is not None:
            ignored.update(self.ignored_directories)
        return ignored


@dataclass(slots=True)
class ParameterDoc:
    name: str
    type: str | None = None
    default: str | None = None


@dataclass(slots=True)
class SymbolDoc:
    id: str
    name: str
    qualified_name: str
    kind: str
    language: str
    relative_path: str
    start_line: int
    end_line: int
    signature: str | None
    documentation: str | None
    visibility: str | None
    modifiers: list[str] = field(default_factory=list)
    annotations: list[str] = field(default_factory=list)
    parameters: list[ParameterDoc] = field(default_factory=list)
    return_type: str | None = None
    parent_id: str | None = None
    children: list["SymbolDoc"] = field(default_factory=list)
    parse_warnings: list[str] = field(default_factory=list)
    start_byte: int = 0
    end_byte: int = 0


@dataclass(slots=True)
class FileDoc:
    relative_path: str
    language: str
    imports: list[str]
    exports: list[str]
    symbols: list[SymbolDoc]
    parse_error_count: int
    source_line_count: int
    source_text: str
    source_byte_count: int
    diagnostics: list[Diagnostic] = field(default_factory=list)

    def all_symbols(self) -> list[SymbolDoc]:
        result: list[SymbolDoc] = []

        def visit(symbol: SymbolDoc) -> None:
            result.append(symbol)
            for child in symbol.children:
                visit(child)

        for symbol in self.symbols:
            visit(symbol)
        return result


@dataclass(slots=True)
class SkippedFile:
    relative_path: str
    reason: str
    reason_code: DiagnosticCode


@dataclass(slots=True)
class SourceFile:
    path: Path
    relative_path: str
    language: str


@dataclass(slots=True)
class ScanResult:
    files: list[SourceFile]
    skipped_files: list[SkippedFile]
    diagnostics: list[Diagnostic]


@dataclass(slots=True)
class ExportResult:
    repository_path: Path
    output_path: Path
    files: list[FileDoc]
    skipped_files: list[SkippedFile]
    diagnostics: list[Diagnostic]
    language_packs: list[LanguagePack]
    exported_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))

    @property
    def parsed_file_count(self) -> int:
        return sum(1 for file in self.files if file.parse_error_count == 0)

    @property
    def partially_parsed_file_count(self) -> int:
        return sum(1 for file in self.files if file.parse_error_count > 0)

    @property
    def skipped_file_count(self) -> int:
        return len(self.skipped_files)

    @property
    def has_strict_failures(self) -> bool:
        return bool(
            self.skipped_files
            or self.partially_parsed_file_count > 0
            or any(diagnostic.severity == "error" for diagnostic in self.diagnostics)
        )

    @property
    def strict_failure_message(self) -> str:
        codes = sorted({item.reason_code for item in self.skipped_files} | {diag.code for diag in self.diagnostics})
        detail = ", ".join(codes) if codes else "unknown"
        return (
            "strict mode failed: "
            f"{self.skipped_file_count} skipped file(s), "
            f"{self.partially_parsed_file_count} partial file(s), "
            f"{sum(1 for diagnostic in self.diagnostics if diagnostic.severity == 'error')} error diagnostic(s); "
            f"codes: {detail}"
        )
