from __future__ import annotations

from pathlib import Path

from ocak.diagnostics import Diagnostic
from ocak.language_registry import LanguageRegistry
from ocak.models import ExportConfig, ScanResult, SkippedFile, SourceFile


class SourceScanner:
    def __init__(self, registry: LanguageRegistry) -> None:
        self.registry = registry

    def scan(self, repository_path: Path, config: ExportConfig) -> ScanResult:
        files: list[SourceFile] = []
        skipped: list[SkippedFile] = []
        diagnostics: list[Diagnostic] = []
        ignored = config.effective_ignored_directories

        for path in sorted(repository_path.rglob("*")):
            if len(files) >= config.max_file_count:
                diagnostics.append(Diagnostic(".", "error", f"File count limit {config.max_file_count} reached"))
                break
            if any(part in ignored for part in path.relative_to(repository_path).parts):
                continue
            if path.is_dir():
                continue
            relative_path = path.relative_to(repository_path).as_posix()
            if path.is_symlink() and not self._is_safe_symlink(repository_path, path):
                skipped.append(SkippedFile(relative_path, "symlink escapes repository"))
                continue
            language = self.registry.detect(path)
            if language is None:
                skipped.append(SkippedFile(relative_path, "unsupported extension"))
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                skipped.append(SkippedFile(relative_path, f"cannot stat file: {exc}"))
                continue
            if size > config.max_file_size:
                skipped.append(SkippedFile(relative_path, f"file exceeds {config.max_file_size} bytes"))
                continue
            try:
                sample = path.read_bytes()[:4096]
            except OSError as exc:
                skipped.append(SkippedFile(relative_path, f"cannot read file: {exc}"))
                continue
            if b"\0" in sample:
                skipped.append(SkippedFile(relative_path, "binary file"))
                continue
            files.append(SourceFile(path=path, relative_path=relative_path, language=language.language))

        return ScanResult(files=files, skipped_files=skipped, diagnostics=diagnostics)

    def _is_safe_symlink(self, repository_path: Path, path: Path) -> bool:
        try:
            path.resolve().relative_to(repository_path)
            return True
        except ValueError:
            return False
