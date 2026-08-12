from __future__ import annotations

from fnmatch import fnmatchcase
from pathlib import Path
from typing import Iterable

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
                diagnostics.append(
                    Diagnostic(
                        code="file_count_limit",
                        severity="error",
                        message=f"File count limit {config.max_file_count} reached",
                        relative_path=".",
                    )
                )
                break
            if any(part in ignored for part in path.relative_to(repository_path).parts):
                continue
            if path.is_dir():
                continue
            relative_path = path.relative_to(repository_path).as_posix()
            if not self._is_included(relative_path, config):
                skipped.append(SkippedFile(relative_path, "excluded by glob", "excluded_by_glob"))
                diagnostics.append(
                    Diagnostic(
                        code="excluded_by_glob",
                        severity="info",
                        message="excluded by glob",
                        relative_path=relative_path,
                    )
                )
                continue
            if path.is_symlink() and not self._is_safe_symlink(repository_path, path):
                skipped.append(SkippedFile(relative_path, "symlink escapes repository", "symlink_escape"))
                diagnostics.append(
                    Diagnostic(
                        code="symlink_escape",
                        severity="warning",
                        message="symlink escapes repository",
                        relative_path=relative_path,
                    )
                )
                continue
            language = self.registry.detect(path)
            if language is None:
                skipped.append(SkippedFile(relative_path, "unsupported extension", "unsupported_extension"))
                diagnostics.append(
                    Diagnostic(
                        code="unsupported_extension",
                        severity="info",
                        message="unsupported file extension",
                        relative_path=relative_path,
                    )
                )
                continue
            try:
                size = path.stat().st_size
            except OSError as exc:
                skipped.append(SkippedFile(relative_path, f"cannot stat file: {exc}", "cannot_stat_file"))
                diagnostics.append(
                    Diagnostic(
                        code="cannot_stat_file",
                        severity="warning",
                        message=f"cannot stat file: {exc}",
                        relative_path=relative_path,
                    )
                )
                continue
            if size > config.max_file_size:
                skipped.append(SkippedFile(relative_path, f"file exceeds {config.max_file_size} bytes", "file_too_large"))
                diagnostics.append(
                    Diagnostic(
                        code="file_too_large",
                        severity="warning",
                        message=f"file exceeds {config.max_file_size} bytes",
                        relative_path=relative_path,
                    )
                )
                continue
            try:
                sample = path.read_bytes()[:4096]
            except OSError as exc:
                skipped.append(SkippedFile(relative_path, f"cannot read file: {exc}", "cannot_read_file"))
                diagnostics.append(
                    Diagnostic(
                        code="cannot_read_file",
                        severity="warning",
                        message=f"cannot read file: {exc}",
                        relative_path=relative_path,
                    )
                )
                continue
            if b"\0" in sample:
                skipped.append(SkippedFile(relative_path, "binary file", "binary_file"))
                diagnostics.append(
                    Diagnostic(
                        code="binary_file",
                        severity="warning",
                        message="binary file",
                        relative_path=relative_path,
                    )
                )
                continue
            files.append(SourceFile(path=path, relative_path=relative_path, language=language.language))

        return ScanResult(files=files, skipped_files=skipped, diagnostics=diagnostics)

    def _is_safe_symlink(self, repository_path: Path, path: Path) -> bool:
        try:
            path.resolve().relative_to(repository_path)
            return True
        except ValueError:
            return False

    def _is_included(self, relative_path: str, config: ExportConfig) -> bool:
        if config.include_globs and not any(self._matches_glob(relative_path, glob) for glob in config.include_globs):
            return False
        return not any(self._matches_glob(relative_path, glob) for glob in config.exclude_globs)

    def _matches_glob(self, relative_path: str, glob: str) -> bool:
        if fnmatchcase(relative_path, glob):
            return True
        if any(fnmatchcase(relative_path, variant) for variant in self._zero_segment_glob_variants(glob)):
            return True
        return "/" not in glob and any(fnmatchcase(part, glob) for part in relative_path.split("/"))

    def _zero_segment_glob_variants(self, glob: str) -> Iterable[str]:
        marker = "/**/"
        if marker not in glob:
            return ()
        variants: list[str] = []
        start = 0
        while True:
            index = glob.find(marker, start)
            if index < 0:
                break
            variants.append(glob[: index + 1] + glob[index + len(marker) :])
            start = index + 1
        return variants
