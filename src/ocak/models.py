from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from ocak.diagnostics import Diagnostic
from ocak.language_registry import LanguagePack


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
    max_file_size: int = 1_000_000
    max_file_count: int = 50_000
    grammar_cache_dir: Path | None = None
    doc_type: str = "classic"
    preserve_nesting: bool = False
    max_expansion_ratio: float | None = None

    @property
    def effective_ignored_directories(self) -> set[str]:
        if self.ignored_directories is None:
            return set(DEFAULT_IGNORED_DIRECTORIES)
        return set(self.ignored_directories)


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
